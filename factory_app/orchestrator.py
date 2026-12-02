from __future__ import annotations

import asyncio
import json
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
    intake_agent,
    planner_agent,
    reviewer_agent,
    security_agent,
    test_analyst_agent,
)
from .security_report_validation import validate_security_scan_results
from .tools_coder import _branch_name, _current_branch, git_create_branch_impl

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "campusflow_factory"
USER_ID = "factory_orchestrator"
TRANSIENT_MARKERS = ("429", "503", "UNAVAILABLE", "RESOURCE_EXHAUSTED")
MAX_CODING_ITERATIONS = 3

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
            if line.strip() and not line[3:].strip().replace("\\", "/").startswith("runs/")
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


def run_agent_with_retry(
    agent: LlmAgent,
    prompt: str,
    initial_state: dict[str, object] | None = None,
    max_attempts: int = 4,
    base_delay: float = 5.0,
) -> str:
    last_error: Exception | None = None
    for attempt in range(1, max_attempts + 1):
        try:
            return asyncio.run(_run_single_agent(agent, prompt, initial_state))
        except Exception as exc:
            last_error = exc
            msg = str(exc).upper()
            is_transient = any(marker in msg for marker in TRANSIENT_MARKERS)
            if not is_transient or attempt == max_attempts:
                raise
            wait_s = base_delay * (2 ** (attempt - 1))
            print(
                f"[{agent.name}] Transient API error ({attempt}/{max_attempts}); "
                f"retrying in {wait_s:.0f}s..."
            )
            time.sleep(wait_s)
    raise RuntimeError(f"{agent.name} failed") from last_error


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


def _run_reviewer(change_id: str) -> bool:
    prompt = (
        f"MODE: review\nCHANGE_ID: {change_id}\n"
        "Review the verified implementation candidate. Read the CR, requirements, "
        "specification, architecture, approved plan, verification evidence and actual "
        "diff/code/tests. Write the report with write_review_report, then stop. "
        "Do not make an approval or release decision."
    )
    print(f"[{change_id}] Running ReviewerAgent...")
    run_agent_with_retry(
        reviewer_agent,
        prompt,
        initial_state={"change_id": change_id, "mode": "review"},
    )
    return (_run_dir(change_id) / artifacts.REVIEW_REPORT).is_file()


def _run_security(change_id: str) -> dict:
    prompt = (
        f"MODE: review\nCHANGE_ID: {change_id}\n"
        "Read the CR, requirements, spec, architecture and PASS verification. Run "
        "all security scanners before reading source, searching repository contents "
        "or inspecting the diff. Read the sanitized results from "
        f"runs/{change_id}/{artifacts.SECURITY_SCAN_RESULTS}. If Gitleaks reports "
        "a finding or did not complete, do not inspect source or the diff. Otherwise, "
        "independently review the verified implementation candidate. Write "
        f"runs/{change_id}/{artifacts.SECURITY_REPORT} using write_security_report, "
        "then stop. Never include secret values."
    )
    print(f"[{change_id}] Running SecurityAgent...")
    run_agent_with_retry(
        security_agent,
        prompt,
        initial_state={"change_id": change_id, "mode": "review"},
    )
    result_path = _run_dir(change_id) / artifacts.SECURITY_SCAN_RESULTS
    if not result_path.is_file():
        return {
            "status": "BLOCKED",
            "execution_ok": False,
            "blocking_finding_ids": [],
            "errors": ["security_scan_results_missing"],
        }
    try:
        result = json.loads(result_path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return {
            "status": "BLOCKED",
            "execution_ok": False,
            "blocking_finding_ids": [],
            "errors": ["security_scan_results_invalid"],
        }
    if not isinstance(result, dict):
        return {
            "status": "BLOCKED",
            "execution_ok": False,
            "blocking_finding_ids": [],
            "errors": ["security_scan_results_invalid"],
        }
    if not validate_security_scan_results(result).ok:
        return {
            "status": "BLOCKED",
            "execution_ok": False,
            "blocking_finding_ids": [],
            "errors": ["security_scan_results_invalid"],
        }
    result["report_written"] = (
        _run_dir(change_id) / artifacts.SECURITY_REPORT
    ).is_file()
    return result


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
            if (
                gate == "review"
                and decision == "APPROVED"
                and state.get("security") == "BLOCKED"
            ):
                print(
                    f"[{change_id}] STOP: unresolved security findings prevent "
                    "advancing past Human Gate 2."
                )
                return state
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
            if next_status == "PLANNING_PENDING":
                state.setdefault("human_gates", {})["requirements"] = "NOT_REQUIRED"
            state = _save_state(change_id, state, next_status, "IntakeAgent completed")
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
                state = _save_state(
                    change_id,
                    state,
                    "REVIEW_PENDING",
                    "TestAnalystAgent completed and deterministic verification passed",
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
            security_result = _run_security(change_id)
            findings = security_result.get("findings")
            secret_scan_clear = (
                security_result.get("gitleaks_completed") is True
                and isinstance(findings, list)
                and not any(
                    finding.get("scanner") == "Gitleaks"
                    for finding in findings
                    if isinstance(finding, dict)
                )
            )
            reviewer_report_ok = (
                _run_reviewer(change_id) if secret_scan_clear else False
            )
            state["review"] = "REPORT_READY" if reviewer_report_ok else "REPORT_MISSING"
            state["security"] = (
                "BLOCKED" if security_result.get("status") == "BLOCKED" else "PASS"
            )
            if not reviewer_report_ok or not security_result.get("report_written"):
                security_result["execution_ok"] = False
                security_result.setdefault("errors", []).append("review_report_missing")
            if not security_result.get("execution_ok"):
                state = _save_state(
                    change_id,
                    state,
                    "HUMAN_ESCALATION_REQUIRED",
                    "Security scanner or review report could not be completed",
                )
                continue
            blocking_ids = security_result.get("blocking_finding_ids", [])
            note = (
                "Reviewer and Security reports generated; blocking findings require "
                f"Gate 2 decisions: {', '.join(blocking_ids)}"
                if blocking_ids
                else "Reviewer and Security reports generated; deterministic security scans clear"
            )
            state = _save_state(
                change_id,
                state,
                "AWAITING_REVIEW_DECISIONS",
                note,
            )
            continue

        print(f"[{change_id}] STOP: State {current!r} is not handled by F2 orchestrator yet.")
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