from __future__ import annotations

import asyncio
import json
import re
import subprocess
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from google.adk.agents.llm_agent import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from . import artifacts
from .agents import (
    coder_agent,
    evidence_agent,
    intake_agent,
    planner_agent,
    reviewer_agent,
    security_agent,
    test_analyst_agent,
)
from .tools_coder import _branch_name, _current_branch, git_create_branch_impl

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "campusflow_factory"
USER_ID = "factory_orchestrator"
TRANSIENT_MARKERS = ("429", "503", "UNAVAILABLE", "RESOURCE_EXHAUSTED")
MAX_CODING_ITERATIONS = 3
MAX_FIX_ITERATIONS = 3
MAX_AGENT_ARTIFACT_ATTEMPTS = 2

TERMINAL_STATES = {
    "REJECTED",
    "READY_FOR_HUMAN_MERGE",
    "HUMAN_ESCALATION_REQUIRED",
}
GATE_BY_AWAITING_STATE = {
    "AWAITING_REQUIREMENTS_CLARIFICATION": "requirements",
    "AWAITING_PLAN_APPROVAL": "plan",
    "AWAITING_REVIEW_DECISIONS": "review",
    "AWAITING_RELEASE_DECISION": "release",
}
MANDATORY_BASE_ARTIFACTS = (
    artifacts.CHANGE_REQUEST,
    artifacts.INTAKE_REPORT,
    artifacts.IMPLEMENTATION_PLAN,
    artifacts.CODER_REPORT,
    artifacts.TEST_ANALYSIS,
    artifacts.VERIFICATION,
    artifacts.REVIEW_REPORT,
    artifacts.SECURITY_REPORT,
)
MANDATORY_FIX_ARTIFACTS = (
    artifacts.HUMAN_REVIEW_DECISIONS,
    artifacts.FIX_REPORT,
    artifacts.RE_VERIFICATION,
    artifacts.RE_REVIEW_REPORT,
)


def _utc_now() -> str:
    return datetime.now(timezone.utc).isoformat()


def _run_dir(change_id: str) -> Path:
    return REPO_ROOT / "runs" / change_id


def _load_state(change_id: str) -> dict:
    state_path = _run_dir(change_id) / artifacts.FACTORY_STATE
    if not state_path.is_file():
        raise FileNotFoundError(
            f"Run state not found at {state_path}. "
            f"Run: uv run python scripts/start_run.py {change_id}"
        )
    return json.loads(state_path.read_text(encoding="utf-8"))


def _save_state(change_id: str, state: dict, new_status: str, note: str) -> dict:
    previous = state.get("status")
    state["status"] = new_status
    state["updated_at"] = _utc_now()
    if new_status in GATE_BY_AWAITING_STATE:
        gate = GATE_BY_AWAITING_STATE[new_status]
        state.setdefault("human_gates", {})[gate] = "PENDING"
    history = state.setdefault("history", [])
    history.append({
        "at": state["updated_at"],
        "from": previous,
        "to": new_status,
        "note": note,
    })
    state_path = _run_dir(change_id) / artifacts.FACTORY_STATE
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")
    return state


def parse_status(report: str, allowed_statuses: set[str]) -> str | None:
    checked = 0
    for raw_line in report.splitlines():
        line = raw_line.strip().strip("*#` ")
        if not line:
            continue
        checked += 1
        if line.upper().startswith("STATUS:"):
            value = line.split(":", 1)[1].strip().strip("*` ").upper()
            if value in allowed_statuses:
                return value
            return None
        if checked >= 5:
            break
    return None


def _verification_file_passed(change_id: str, filename: str) -> bool:
    path = _run_dir(change_id) / filename
    if not path.is_file():
        return False
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return bool(lines) and lines[-1] == "VERIFY_REPO: PASS"


def _resolve_gate_transition(gate: str, decision: str) -> str | None:
    """Map a recorded human gate decision to the next workflow state."""
    if decision in {"PENDING", "DEFERRED"}:
        return None
    if decision == "REJECTED":
        return "REJECTED"
    if gate == "requirements" and decision in {"APPROVED", "MODIFIED"}:
        return "PLANNING_PENDING"
    if gate == "plan" and decision in {"APPROVED", "MODIFIED"}:
        return "CODING_PENDING"
    if gate == "review":
        if decision == "APPROVED":
            return "EVIDENCE_PENDING"
        if decision == "MODIFIED":
            return "FIX_CYCLE_PENDING"
    if gate == "release":
        if decision == "APPROVED":
            return "READY_FOR_HUMAN_MERGE"
        if decision == "MODIFIED":
            return "FIX_CYCLE_PENDING"
    return None


def _ensure_factory_branch(change_id: str, state: dict) -> dict:
    """Ensure the repository is on factory/<CR-ID>, creating it once from HEAD."""
    target = _branch_name(change_id)
    if _current_branch(REPO_ROOT) == target:
        return state

    exists = subprocess.run(
        ["git", "rev-parse", "--verify", target],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    if exists.returncode == 0:
        status = subprocess.run(
            ["git", "status", "--porcelain"],
            cwd=REPO_ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        dirty = [
            line
            for line in status.stdout.splitlines()
            if line.strip()
            and not line[3:].strip().strip('"').replace("\\", "/").startswith("runs/")
        ]
        if dirty:
            raise RuntimeError(
                f"Cannot switch to {target}: working tree has uncommitted changes outside runs/."
            )
        switched = subprocess.run(
            ["git", "checkout", target],
            cwd=REPO_ROOT,
            text=True,
            capture_output=True,
            check=False,
        )
        if switched.returncode != 0:
            raise RuntimeError(switched.stderr.strip() or f"Failed to checkout {target}")
        return _load_state(change_id)

    result = git_create_branch_impl(change_id=change_id, repo=REPO_ROOT, agent="orchestrator")
    if not result.get("ok"):
        raise RuntimeError(f"Failed to create branch {target}: {result.get('error')}")
    return _load_state(change_id)


def _run_verification(
    change_id: str,
    filename: str = artifacts.VERIFICATION,
) -> tuple[bool, str]:
    """Run deterministic repository verification and persist its raw output."""
    completed = subprocess.run(
        [sys.executable, str(REPO_ROOT / "scripts" / "verify_repo.py")],
        cwd=REPO_ROOT,
        text=True,
        capture_output=True,
        check=False,
    )
    combined = (completed.stdout + "\n" + completed.stderr).strip()
    out_path = _run_dir(change_id) / filename
    out_path.write_text(combined + "\n", encoding="utf-8")
    return completed.returncode == 0, combined


async def _run_single_agent(
    agent: LlmAgent,
    prompt: str,
    initial_state: dict[str, object] | None = None,
) -> str:
    session_service = InMemorySessionService()
    session_id = f"{agent.name.lower()}-{int(time.time() * 1000)}"
    await session_service.create_session(
        app_name=APP_NAME,
        user_id=USER_ID,
        session_id=session_id,
        state=initial_state or {},
    )
    runner = Runner(
        agent=agent,
        app_name=APP_NAME,
        session_service=session_service,
    )
    message = types.Content(role="user", parts=[types.Part(text=prompt)])
    final_chunks: list[str] = []
    async for event in runner.run_async(
        user_id=USER_ID,
        session_id=session_id,
        new_message=message,
    ):
        if event.is_final_response() and event.content and event.content.parts:
            for part in event.content.parts:
                if getattr(part, "text", None):
                    final_chunks.append(part.text)

    session = await session_service.get_session(
        app_name=APP_NAME,
        user_id=USER_ID,
        session_id=session_id,
    )
    if session and agent.output_key and session.state.get(agent.output_key):
        return str(session.state[agent.output_key]).strip()
    return "\n".join(final_chunks).strip()


_RETRY_IN_RE = re.compile(r"retry in (\d+(?:\.\d+)?)s", re.IGNORECASE)
_RETRY_DELAY_RE = re.compile(
    r"retryDelay['\"]?\s*[:=]\s*['\"]?(\d+(?:\.\d+)?)s",
    re.IGNORECASE,
)


def _extract_retry_delay_seconds(exc: Exception) -> float | None:
    text = str(exc)
    delays: list[float] = []
    for pattern in (_RETRY_IN_RE, _RETRY_DELAY_RE):
        for match in pattern.finditer(text):
            delays.append(float(match.group(1)))
    return max(delays) if delays else None


RPM_COOLDOWN_FLOOR_S = 62.0


def run_agent_with_retry(
    agent: LlmAgent,
    prompt: str,
    initial_state: dict[str, object] | None = None,
    max_attempts: int = 5,
    base_delay: float = 5.0,
) -> str:
    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return asyncio.run(_run_single_agent(agent, prompt, initial_state))
        except Exception as exc:
            last_error = exc
            msg = str(exc).upper()
            is_daily_quota = "PERDAY" in msg or "REQUESTSPERDAY" in msg
            is_transient = any(marker in msg for marker in TRANSIENT_MARKERS)
            if is_daily_quota or not is_transient or attempt == max_attempts:
                raise
            backoff_s = base_delay * (2 ** (attempt - 1))
            api_delay_s = _extract_retry_delay_seconds(exc)
            api_wait_s = (api_delay_s + 2.0) if api_delay_s is not None else 0.0
            is_rate_limit = "429" in msg or "RESOURCE_EXHAUSTED" in msg
            floor_s = RPM_COOLDOWN_FLOOR_S if is_rate_limit else 0.0
            wait_s = min(max(backoff_s, api_wait_s, floor_s), 90.0)
            print(
                f"[{agent.name}] Transient API error ({attempt}/{max_attempts}); "
                f"retrying in {wait_s:.0f}s..."
            )
            time.sleep(wait_s)
    raise RuntimeError(f"{agent.name} failed") from last_error



_AMBIGUITY_HEADER_RE = re.compile(
    r"^#{1,6}\s+.*ambiguit.*$",
    re.IGNORECASE | re.MULTILINE,
)
_NO_AMBIGUITY_LINE_RE = re.compile(
    r"^(?:none(?:\s+(?:identified|found|at\s+this\s+time|applicable))?"
    r"|n/?a"
    r"|no\s+(?:ambiguities|open\s+questions|questions|clarifications?)(?:\s+.*)?)"
    r"\.?$",
    re.IGNORECASE,
)


def _intake_has_open_ambiguities(report: str) -> bool:
    """Return True if 01-intake-report.md lists unresolved ambiguities/questions."""
    match = _AMBIGUITY_HEADER_RE.search(report)
    if not match:
        return False
    rest = report[match.end() :]
    next_heading = re.search(r"^#{1,6}\s+", rest, re.MULTILINE)
    section = rest[: next_heading.start()] if next_heading else rest

    for raw_line in section.splitlines():
        cleaned = re.sub(r"^\s*(?:[-*]|\d+\.)\s*", "", raw_line).strip()
        cleaned = cleaned.strip("*_` ").strip()
        if not cleaned or _NO_AMBIGUITY_LINE_RE.match(cleaned):
            continue
        return True
    return False

def _run_intake(change_id: str) -> str:
    run_dir = _run_dir(change_id)
    cr_text = (run_dir / artifacts.CHANGE_REQUEST).read_text(encoding="utf-8")
    prompt = (
        f"Analyze Change Request {change_id}.\n"
        "Before deciding STATUS, you MUST call read_repo_file on:\n"
        "1. docs/REPO_MAP.md\n"
        "2. docs/REQUIREMENTS.md\n"
        "3. docs/SPEC.md\n"
        "Even if the request looks ambiguous, read all three files first so you can "
        "verify existing rules and cite exact requirement/spec IDs.\n\n"
        f"Change Request content:\n{cr_text}"
    )
    print(f"[{change_id}] Running IntakeAgent...")
    report = run_agent_with_retry(intake_agent, prompt)
    (run_dir / artifacts.INTAKE_REPORT).write_text(report + "\n", encoding="utf-8")

    status = parse_status(report, {"PROCEED", "HUMAN_CLARIFICATION_REQUIRED"})
    if status == "PROCEED":
        if _intake_has_open_ambiguities(report):
            print(
                f"[{change_id}] GUARD: IntakeAgent emitted PROCEED with open "
                "ambiguities; forcing AWAITING_REQUIREMENTS_CLARIFICATION."
            )
            return "AWAITING_REQUIREMENTS_CLARIFICATION"
        return "PLANNING_PENDING"
    if status == "HUMAN_CLARIFICATION_REQUIRED":
        return "AWAITING_REQUIREMENTS_CLARIFICATION"
    raise ValueError(
        "IntakeAgent output missing valid STATUS header "
        "(expected PROCEED or HUMAN_CLARIFICATION_REQUIRED). Stopped fail-closed."
    )


def _run_planner(change_id: str) -> str:
    run_dir = _run_dir(change_id)
    intake_path = run_dir / artifacts.INTAKE_REPORT
    if not intake_path.is_file():
        raise FileNotFoundError(f"Missing {intake_path}; cannot run PlannerAgent.")
    intake_text = intake_path.read_text(encoding="utf-8")

    clarification_parts: list[str] = []
    req_decision_path = run_dir / artifacts.human_gate_decision_filename("requirements")
    if req_decision_path.is_file():
        req_data = json.loads(req_decision_path.read_text(encoding="utf-8"))
        if req_data.get("reason"):
            clarification_parts.append(
                f"Decision: {req_data.get('decision')} "
                f"by {req_data.get('recorded_by')}\n"
                f"Clarified policy: {req_data['reason']}"
            )
    clarification_path = run_dir / "02-human-clarification.md"
    if clarification_path.is_file():
        clarification_parts.append(clarification_path.read_text(encoding="utf-8").strip())

    extra_context = ""
    if clarification_parts:
        joined = "\n\n".join(clarification_parts)
        extra_context = f"\n\nHuman PO clarification (authoritative):\n{joined}"

    prompt = (
        f"Create a minimal implementation plan for {change_id}.\n"
        "Before producing the plan, you MUST:\n"
        "1. Call read_repo_file on docs/ARCHITECTURE.md and docs/SPEC.md.\n"
        "2. Use list_repo_files or search_repo, then read_repo_file on ALL affected "
        "campusflow/ files (including domain, repository, service, and any CLI/API "
        "entrypoints) to verify exact symbol names.\n"
        "3. List and read the relevant existing files in tests/ to identify existing "
        "coverage, xfailed tests, and regression points.\n"
        "4. Include exact repository verification commands (including "
        "`uv run python scripts/verify_repo.py`).\n"
        "If an authoritative Human PO clarification is provided below, treat it as "
        "resolving prior Intake ambiguities unless new contradictions remain."
        f"{extra_context}"
    )
    print(f"[{change_id}] Running PlannerAgent...")
    plan = run_agent_with_retry(
        planner_agent,
        prompt,
        initial_state={"intake_report": intake_text},
    )
    (run_dir / artifacts.IMPLEMENTATION_PLAN).write_text(plan + "\n", encoding="utf-8")

    status = parse_status(
        plan,
        {"READY_FOR_HUMAN_APPROVAL", "HUMAN_CLARIFICATION_REQUIRED"},
    )
    if status == "READY_FOR_HUMAN_APPROVAL":
        return "AWAITING_PLAN_APPROVAL"
    if status == "HUMAN_CLARIFICATION_REQUIRED":
        return "AWAITING_REQUIREMENTS_CLARIFICATION"
    raise ValueError(
        "PlannerAgent output missing valid STATUS header "
        "(expected READY_FOR_HUMAN_APPROVAL or HUMAN_CLARIFICATION_REQUIRED). "
        "Stopped fail-closed."
    )


def _run_coder(change_id: str, mode: str) -> str:
    run_dir = _run_dir(change_id)
    plan_path = run_dir / artifacts.IMPLEMENTATION_PLAN
    if not plan_path.is_file():
        raise FileNotFoundError(f"Missing {plan_path}; cannot run CoderAgent.")

    branch = _branch_name(change_id)
    if mode == "implement":
        task_note = (
            f"Read runs/{change_id}/{artifacts.CHANGE_REQUEST}, "
            f"runs/{change_id}/{artifacts.IMPLEMENTATION_PLAN}, "
            f"runs/{change_id}/{artifacts.human_gate_decision_filename('plan')}, "
            "and docs/REPO_MAP.md. Implement the approved plan strictly inside "
            "campusflow/ and tests/product/, run run_baseline_verification, "
            "call git_commit, and submit the report via write_coder_report."
        )
    elif mode == "findings_fix":
        re_verif = run_dir / artifacts.RE_VERIFICATION
        retry_note = (
            f" Also inspect runs/{change_id}/{artifacts.RE_VERIFICATION} for any prior "
            "re-verification failure."
            if re_verif.is_file()
            else ""
        )
        task_note = (
            f"Read runs/{change_id}/{artifacts.HUMAN_REVIEW_DECISIONS} and fix ONLY "
            "the findings marked ACCEPTED or MODIFIED without expanding scope or "
            f"weakening tests.{retry_note} Run run_baseline_verification, call "
            "git_commit if files changed, and submit 11-fix-report.md via "
            "write_coder_report including the '## Findings Addressed' section."
        )
    else:
        report_path = run_dir / artifacts.CODER_REPORT
        prior_report = (
            report_path.read_text(encoding="utf-8").strip()
            if report_path.is_file()
            else ""
        )
        if prior_report:
            report_note = (
                " Your updated 05-coder-report.md MUST be cumulative: preserve the "
                "overall Change Request summary, all Requirements Covered, and the "
                "implementation plan from your prior report, and add the verification "
                "fix details.\n\n"
                f"Prior 05-coder-report.md:\n{prior_report}"
            )
        else:
            report_note = (
                " Note that 05-coder-report.md is currently missing and MUST be "
                "submitted via write_coder_report covering the full Change Request "
                "implementation plus this verification fix."
            )
        task_note = (
            f"Read runs/{change_id}/{artifacts.VERIFICATION} and fix ONLY the "
            "verification failures reported there without expanding scope or weakening "
            "tests. Re-run run_baseline_verification, call git_commit if files changed, "
            f"and submit the updated cumulative report via write_coder_report.{report_note}"
        )

    prompt = (
        f"MODE: {mode}\n"
        f"CHANGE_ID: {change_id}\n"
        f"Branch {branch} is already checked out.\n"
        f"{task_note}"
    )
    print(f"[{change_id}] Running CoderAgent (mode={mode})...")
    return run_agent_with_retry(
        coder_agent,
        prompt,
        initial_state={"change_id": change_id, "mode": mode},
    )


def _run_test_analyst(change_id: str) -> str:
    run_dir = _run_dir(change_id)
    prompt = (
        f"Perform test gap analysis for {change_id}.\n"
        f"Read runs/{change_id}/{artifacts.CHANGE_REQUEST}, docs/REQUIREMENTS.md, "
        f"runs/{change_id}/{artifacts.VERIFICATION}, inspect the current changes with "
        "inspect_git_diff, and review tests/product/.\n"
        "Add missing negative, boundary, or regression tests strictly under "
        "tests/product/ using write_test_file if needed, and run "
        "run_baseline_verification after any test edits."
    )
    print(f"[{change_id}] Running TestAnalystAgent...")
    report = run_agent_with_retry(
        test_analyst_agent,
        prompt,
        initial_state={"change_id": change_id, "mode": "implement"},
    )
    (run_dir / artifacts.TEST_ANALYSIS).write_text(report + "\n", encoding="utf-8")

    status = parse_status(report, {"TESTS_READY", "HUMAN_CLARIFICATION_REQUIRED"})
    if status is None:
        raise ValueError(
            "TestAnalystAgent output missing valid STATUS header "
            "(expected TESTS_READY or HUMAN_CLARIFICATION_REQUIRED). Stopped fail-closed."
        )
    return status


def _run_reviewer(change_id: str, mode: str) -> bool:
    run_dir = _run_dir(change_id)
    target_name = (
        artifacts.RE_REVIEW_REPORT if mode == "re_review" else artifacts.REVIEW_REPORT
    )
    target_path = run_dir / target_name
    verif_file = (
        artifacts.RE_VERIFICATION if mode == "re_review" else artifacts.VERIFICATION
    )
    extra = (
        f" Also read runs/{change_id}/{artifacts.REVIEW_REPORT} and "
        f"runs/{change_id}/{artifacts.HUMAN_REVIEW_DECISIONS}, and mark every prior "
        "finding RESOLVED, PARTIALLY RESOLVED, or NOT RESOLVED."
        if mode == "re_review"
        else ""
    )
    for attempt in range(1, MAX_AGENT_ARTIFACT_ATTEMPTS + 1):
        retry_hint = (
            f"\nIMPORTANT: Previous attempt did not write {target_name}. Follow all "
            "validator rules strictly and call write_review_report before stopping."
            if attempt > 1
            else ""
        )
        prompt = (
            f"MODE: {mode}\n"
            f"CHANGE_ID: {change_id}\n"
            f"Read runs/{change_id}/{verif_file}, runs/{change_id}/{artifacts.CHANGE_REQUEST}, "
            f"runs/{change_id}/{artifacts.IMPLEMENTATION_PLAN}, docs/REQUIREMENTS.md, "
            "docs/SPEC.md, and docs/ARCHITECTURE.md. Inspect the implementation diff with "
            f"inspect_git_diff, verify symbols with find_symbol/read_repo_file, and submit "
            f"{target_name} via write_review_report.{extra}{retry_hint}"
        )
        print(f"[{change_id}] Running ReviewerAgent (mode={mode}, attempt={attempt})...")
        run_agent_with_retry(
            reviewer_agent,
            prompt,
            initial_state={"change_id": change_id, "mode": mode},
        )
        if target_path.is_file() and target_path.read_text(encoding="utf-8").strip():
            return True
    return False


def _run_security(change_id: str, mode: str) -> bool:
    run_dir = _run_dir(change_id)
    target_path = run_dir / artifacts.SECURITY_REPORT
    verif_file = (
        artifacts.RE_VERIFICATION if mode == "re_review" else artifacts.VERIFICATION
    )
    prior_mtime = target_path.stat().st_mtime_ns if target_path.is_file() else None
    for attempt in range(1, MAX_AGENT_ARTIFACT_ATTEMPTS + 1):
        retry_hint = (
            "\nIMPORTANT: Previous attempt did not persist a validated "
            "09-security-report.md. Follow all validator rules and call "
            "write_security_report before stopping."
            if attempt > 1
            else ""
        )
        re_review_note = (
            " This is a re-review after fixes: re-run run_security_scanners and update "
            "09-security-report.md to reflect the current fixed code."
            if mode == "re_review"
            else ""
        )
        prompt = (
            f"MODE: {mode}\n"
            f"CHANGE_ID: {change_id}\n"
            "Call run_security_scanners first. Read "
            f"runs/{change_id}/{verif_file}, runs/{change_id}/{artifacts.CHANGE_REQUEST}, "
            f"runs/{change_id}/{artifacts.IMPLEMENTATION_PLAN}, inspect the diff with "
            "inspect_git_diff, read affected campusflow/ files, and submit "
            f"09-security-report.md via write_security_report.{re_review_note}{retry_hint}"
        )
        print(f"[{change_id}] Running SecurityAgent (mode={mode}, attempt={attempt})...")
        run_agent_with_retry(
            security_agent,
            prompt,
            initial_state={"change_id": change_id, "mode": mode},
        )
        if target_path.is_file() and target_path.read_text(encoding="utf-8").strip():
            if mode != "re_review" or prior_mtime is None:
                return True
            if target_path.stat().st_mtime_ns != prior_mtime:
                return True
    return False


def _check_evidence_prerequisites(change_id: str, state: dict) -> list[str]:
    run_dir = _run_dir(change_id)
    errors: list[str] = []
    gates = state.get("human_gates", {})
    for gate in ("plan", "review"):
        if gates.get(gate) not in {"APPROVED", "MODIFIED"}:
            errors.append(f"unapproved_prior_gates:{gate}")
        decision_file = run_dir / artifacts.human_gate_decision_filename(gate)
        if not decision_file.is_file():
            errors.append(f"missing_gate_decision:{decision_file.name}")

    required = list(MANDATORY_BASE_ARTIFACTS)
    fix_occurred = (
            state.get("review") == "RE_REVIEWED"
            or gates.get("review") == "MODIFIED"
            or gates.get("release") == "MODIFIED"
            or any(
        entry.get("to") == "FIX_CYCLE_PENDING"
        for entry in state.get("history", [])
    )
    )
    if fix_occurred:
        required.extend(MANDATORY_FIX_ARTIFACTS)
    for name in required:
        if not (run_dir / name).is_file():
            errors.append(f"missing_mandatory_artifacts:{name}")
    return errors


def _evidence_outputs_valid(change_id: str) -> list[str]:
    run_dir = _run_dir(change_id)
    missing_or_bad: list[str] = []
    for name in sorted(artifacts.EVIDENCE_WRITABLE_FILES):
        path = run_dir / name
        if not path.is_file() or not path.read_text(encoding="utf-8").strip():
            missing_or_bad.append(name)
            continue
        if name == artifacts.FACTORY_RUN:
            try:
                json.loads(path.read_text(encoding="utf-8"))
            except json.JSONDecodeError:
                missing_or_bad.append(f"{name} (invalid JSON)")
    return missing_or_bad

def _run_evidence(change_id: str) -> tuple[bool, list[str]]:
    run_dir = _run_dir(change_id)
    state = _load_state(change_id)
    human_gates = state.get("human_gates", {})
    existing_artifacts = sorted(
        p.name
        for p in run_dir.iterdir()
        if p.is_file()
        and p.name not in {"tool-calls.jsonl", *artifacts.EVIDENCE_WRITABLE_FILES}
    )
    missing: list[str] = []
    for attempt in range(1, MAX_AGENT_ARTIFACT_ATTEMPTS + 1):
        retry_hint = (
            f"\nIMPORTANT: Still missing or invalid: {', '.join(missing)}. "
            "Call write_run_evidence for ALL three required files."
            if attempt > 1
            else ""
        )
        prompt = (
            f"Consolidate all run evidence for {change_id}.\n"
            f"Use list_repo_files('runs/{change_id}') and read_repo_file to inspect "
            "every produced artifact in the run folder. Never fabricate missing data.\n"
            "Write ALL three deliverables via write_run_evidence:\n"
            f"1. {artifacts.EVIDENCE_SUMMARY} — MUST document ALL Human Gate decisions "
            f"from factory-state.json ({json.dumps(human_gates)}), reference "
            "08-review-report.md and 09-security-report.md (plus re-review files if "
            "present), cite exact verification counts, and end with "
            "'RECOMMENDATION: READY' or 'RECOMMENDATION: NOT READY' and "
            "'Human release decision required: YES'.\n"
            f"2. {artifacts.TRACEABILITY} — full requirement/AC traceability table.\n"
            f"3. {artifacts.FACTORY_RUN} — valid JSON object with exact keys:\n"
            f'   - "change_id": "{change_id}"\n'
            '   - "status": "AWAITING_RELEASE_DECISION" (NEVER "COMPLETED")\n'
            '   - "recommendation": "READY" or "NOT READY"\n'
            f'   - "verification": "{state.get("verification", "NOT_RUN")}"\n'
            f'   - "human_gates": {json.dumps(human_gates)}\n'
            f'   - "artifacts_present": {json.dumps(existing_artifacts)}\n'
            '   - "open_blocking_findings": <integer>\n'
            '   - "human_release_decision_required": true\n'
            f"{retry_hint}"
        )
        print(f"[{change_id}] Running EvidenceAgent (attempt={attempt})...")
        run_agent_with_retry(
            evidence_agent,
            prompt,
            initial_state={"change_id": change_id},
        )
        missing = _evidence_outputs_valid(change_id)
        if not missing:
            return True, []
    return False, missing

def _commit_test_analyst_files(change_id: str) -> list[str]:
    """Deterministically commit TestAnalystAgent changes under tests/product/."""
    tests_dir = REPO_ROOT / "tests" / "product"
    if not (REPO_ROOT / ".git").exists() or not tests_dir.is_dir():
        return []

    branch_res = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    expected_branch = _branch_name(change_id)
    if branch_res.returncode != 0 or branch_res.stdout.strip() != expected_branch:
        return []

    status_res = subprocess.run(
        ["git", "status", "--porcelain", "--", "tests/product"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if status_res.returncode != 0 or not status_res.stdout.strip():
        return []

    add_res = subprocess.run(
        ["git", "add", "--", "tests/product"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if add_res.returncode != 0:
        raise RuntimeError(f"git add tests/product failed: {add_res.stderr.strip()}")

    staged_res = subprocess.run(
        ["git", "diff", "--cached", "--name-only", "--", "tests/product"],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    staged_files = [
        line.strip() for line in staged_res.stdout.splitlines() if line.strip()
    ]
    if not staged_files:
        return []

    commit_res = subprocess.run(
        [
            "git",
            "commit",
            "-m",
            f"test({change_id}): add TestAnalystAgent tests",
            "--",
            "tests/product",
        ],
        cwd=REPO_ROOT,
        capture_output=True,
        text=True,
        check=False,
    )
    if commit_res.returncode != 0:
        raise RuntimeError(
            f"git commit tests/product failed: {commit_res.stderr.strip()}"
        )
    return staged_files

def advance_run(change_id: str) -> dict:
    load_dotenv(REPO_ROOT / ".env")
    state = _load_state(change_id)

    while True:
        current = state.get("status")
        if current in TERMINAL_STATES:
            print(f"[{change_id}] STOP: Run is in terminal state {current!r}.")
            return state

        if current in GATE_BY_AWAITING_STATE:
            gate = GATE_BY_AWAITING_STATE[current]
            decision = state.get("human_gates", {}).get(gate, "PENDING")
            next_status = _resolve_gate_transition(gate, decision)
            if next_status is None:
                print(
                    f"[{change_id}] STOP: Waiting for Human Gate {gate!r} "
                    f"(status={current}, decision={decision})."
                )
                return state
            evidence_path = _run_dir(change_id) / artifacts.human_gate_decision_filename(gate)
            if not evidence_path.is_file():
                print(
                    f"[{change_id}] STOP: Gate {gate!r} is {decision!r} in state, "
                    f"but missing {evidence_path.name}."
                )
                return state
            if next_status == "FIX_CYCLE_PENDING":
                decisions_md = _run_dir(change_id) / artifacts.HUMAN_REVIEW_DECISIONS
                if not decisions_md.is_file():
                    print(
                        f"[{change_id}] STOP: Gate {gate!r} is MODIFIED, but missing "
                        f"{decisions_md.name}. Create it with ACCEPTED/MODIFIED/REJECTED "
                        "findings before resuming."
                    )
                    return state
            if (
                gate == "plan"
                and next_status == "CODING_PENDING"
                and state.get("human_gates", {}).get("requirements") == "PENDING"
            ):
                state.setdefault("human_gates", {})["requirements"] = "NOT_REQUIRED"
            evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
            approver = evidence.get("recorded_by", "unknown")
            note = f"Human Gate ({gate}): {decision} by {approver}"
            state = _save_state(change_id, state, next_status, note)
            continue

        if current == "INTAKE_PENDING":
            next_status = _run_intake(change_id)
            note = "IntakeAgent completed"
            if next_status == "PLANNING_PENDING":
                state.setdefault("human_gates", {})["requirements"] = "NOT_REQUIRED"
            elif next_status == "AWAITING_REQUIREMENTS_CLARIFICATION":
                intake_path = _run_dir(change_id) / artifacts.INTAKE_REPORT
                if intake_path.is_file():
                    raw = intake_path.read_text(encoding="utf-8")
                    if (
                            parse_status(raw, {"PROCEED", "HUMAN_CLARIFICATION_REQUIRED"})
                            == "PROCEED"
                    ):
                        note = (
                            "IntakeAgent returned PROCEED with open ambiguities; "
                            "escalated fail-closed to Product Owner"
                        )
            state = _save_state(change_id, state, next_status, note)
            continue

        if current == "PLANNING_PENDING":
            next_status = _run_planner(change_id)
            state = _save_state(change_id, state, next_status, "PlannerAgent completed")
            continue

        if current in {"CODING_PENDING", "CODING_FIX_PENDING"}:
            mode = "implement" if current == "CODING_PENDING" else "verification_fix"
            state = _ensure_factory_branch(change_id, state)
            _run_coder(change_id, mode)
            passed, _ = _run_verification(change_id, artifacts.VERIFICATION)
            report_ok = (_run_dir(change_id) / artifacts.CODER_REPORT).is_file()
            state["verification"] = "PASS" if passed else "FAIL"
            if passed and report_ok:
                state = _save_state(
                    change_id,
                    state,
                    "TEST_ANALYSIS_PENDING",
                    f"CoderAgent ({mode}) passed deterministic verification",
                )
                continue

            iterations = int(state.get("iterations", 0)) + 1
            state["iterations"] = iterations
            reason = "verification failed" if not passed else "missing 05-coder-report.md"
            if iterations >= MAX_CODING_ITERATIONS:
                state = _save_state(
                    change_id,
                    state,
                    "HUMAN_ESCALATION_REQUIRED",
                    f"CoderAgent ({mode}) stopped after {iterations} attempts ({reason})",
                )
                continue
            state = _save_state(
                change_id,
                state,
                "CODING_FIX_PENDING",
                f"CoderAgent ({mode}) attempt {iterations}/{MAX_CODING_ITERATIONS}: {reason}",
            )
            continue

        if current == "TEST_ANALYSIS_PENDING":
            state = _ensure_factory_branch(change_id, state)
            ta_status = _run_test_analyst(change_id)
            if ta_status == "HUMAN_CLARIFICATION_REQUIRED":
                state = _save_state(
                    change_id,
                    state,
                    "AWAITING_REQUIREMENTS_CLARIFICATION",
                    "TestAnalystAgent requested edge-case clarification",
                )
                continue

            passed, _ = _run_verification(change_id, artifacts.VERIFICATION)
            state["verification"] = "PASS" if passed else "FAIL"
            if passed:
                committed_tests = _commit_test_analyst_files(change_id)
                note = "TestAnalystAgent completed and deterministic verification passed"
                if committed_tests:
                    note += f" (committed: {', '.join(committed_tests)})"
                state = _save_state(
                    change_id,
                    state,
                    "REVIEW_PENDING",
                    note,
                )
                continue

            iterations = int(state.get("iterations", 0)) + 1
            state["iterations"] = iterations
            if iterations >= MAX_CODING_ITERATIONS:
                state = _save_state(
                    change_id,
                    state,
                    "HUMAN_ESCALATION_REQUIRED",
                    "Verification failed after TestAnalystAgent and max retries reached",
                )
                continue
            state = _save_state(
                change_id,
                state,
                "CODING_FIX_PENDING",
                "Verification failed after TestAnalystAgent added tests; returning to Coder",
            )
            continue

        if current == "REVIEW_PENDING":
            state = _ensure_factory_branch(change_id, state)
            if not _verification_file_passed(change_id, artifacts.VERIFICATION):
                state = _save_state(
                    change_id,
                    state,
                    "HUMAN_ESCALATION_REQUIRED",
                    "Cannot run review: 07-verification.txt missing or not VERIFY_REPO: PASS",
                )
                continue
            review_done = (
                    state.get("review") == "DONE"
                    and (_run_dir(change_id) / artifacts.REVIEW_REPORT).is_file()
            )
            if not review_done:
                if not _run_reviewer(change_id, "review"):
                    state = _save_state(
                        change_id,
                        state,
                        "HUMAN_ESCALATION_REQUIRED",
                        "ReviewerAgent did not produce a valid 08-review-report.md",
                    )
                    continue
                state["review"] = "DONE"
                state = _save_state(
                    change_id,
                    state,
                    "REVIEW_PENDING",
                    "ReviewerAgent completed; checkpoint saved before SecurityAgent",
                )
            if not _run_security(change_id, "review"):
                state = _save_state(
                    change_id,
                    state,
                    "HUMAN_ESCALATION_REQUIRED",
                    "SecurityAgent did not produce a valid 09-security-report.md",
                )
                continue
            state["security"] = "DONE"
            state = _save_state(
                change_id,
                state,
                "AWAITING_REVIEW_DECISIONS",
                "Independent ReviewerAgent and SecurityAgent completed",
            )
            continue

        if current == "FIX_CYCLE_PENDING":
            decisions_md = _run_dir(change_id) / artifacts.HUMAN_REVIEW_DECISIONS
            if not decisions_md.is_file():
                print(
                    f"[{change_id}] STOP: Missing {decisions_md.name}; "
                    "cannot run findings_fix without human review decisions."
                )
                return state
            state = _ensure_factory_branch(change_id, state)
            _run_coder(change_id, "findings_fix")
            passed, _ = _run_verification(change_id, artifacts.RE_VERIFICATION)
            fix_report_ok = (_run_dir(change_id) / artifacts.FIX_REPORT).is_file()
            state["verification"] = "PASS" if passed else "FAIL"
            if passed and fix_report_ok:
                state = _save_state(
                    change_id,
                    state,
                    "RE_REVIEW_PENDING",
                    "CoderAgent (findings_fix) passed deterministic re-verification",
                )
                continue

            fix_iterations = int(state.get("fix_iterations", 0)) + 1
            state["fix_iterations"] = fix_iterations
            reason = (
                "re-verification failed" if not passed else "missing 11-fix-report.md"
            )
            if fix_iterations >= MAX_FIX_ITERATIONS:
                state = _save_state(
                    change_id,
                    state,
                    "HUMAN_ESCALATION_REQUIRED",
                    f"Fix cycle stopped after {fix_iterations} attempts ({reason})",
                )
                continue
            state = _save_state(
                change_id,
                state,
                "FIX_CYCLE_PENDING",
                f"Fix cycle attempt {fix_iterations}/{MAX_FIX_ITERATIONS}: {reason}",
            )
            continue

        if current == "RE_REVIEW_PENDING":
            state = _ensure_factory_branch(change_id, state)
            if not _verification_file_passed(change_id, artifacts.RE_VERIFICATION):
                state = _save_state(
                    change_id,
                    state,
                    "HUMAN_ESCALATION_REQUIRED",
                    "Cannot run re-review: 12-re-verification.txt missing or not PASS",
                )
                continue
            if not _run_reviewer(change_id, "re_review"):
                state = _save_state(
                    change_id,
                    state,
                    "HUMAN_ESCALATION_REQUIRED",
                    "ReviewerAgent did not produce a valid 13-re-review.md",
                )
                continue
            if not _run_security(change_id, "re_review"):
                state = _save_state(
                    change_id,
                    state,
                    "HUMAN_ESCALATION_REQUIRED",
                    "SecurityAgent did not update 09-security-report.md during re-review",
                )
                continue
            state["review"] = "RE_REVIEWED"
            state["security"] = "RE_REVIEWED"
            state = _save_state(
                change_id,
                state,
                "AWAITING_REVIEW_DECISIONS",
                "Independent re-review and security re-check completed; "
                "awaiting final Gate 2 confirmation",
            )
            continue

        if current == "EVIDENCE_PENDING":
            prereq_errors = _check_evidence_prerequisites(change_id, state)
            if prereq_errors:
                state = _save_state(
                    change_id,
                    state,
                    "HUMAN_ESCALATION_REQUIRED",
                    f"Evidence blocked: {'; '.join(prereq_errors)}",
                )
                continue
            ok, missing = _run_evidence(change_id)
            if not ok:
                state = _save_state(
                    change_id,
                    state,
                    "HUMAN_ESCALATION_REQUIRED",
                    f"EvidenceAgent missing/invalid outputs: {', '.join(missing)}",
                )
                continue
            state = _save_state(
                change_id,
                state,
                "AWAITING_RELEASE_DECISION",
                "EvidenceAgent consolidated summary, traceability and factory-run.json",
            )
            continue

        print(f"[{change_id}] STOP: Unhandled workflow state {current!r}.")
        return state


def main() -> int:
    if len(sys.argv) != 2:
        print("Usage: uv run python -m factory_app.orchestrator <CR-ID>")
        return 1
    change_id = sys.argv[1].strip().upper()
    advance_run(change_id)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())