from __future__ import annotations

import asyncio
import json
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

from dotenv import load_dotenv
from google.adk.agents.llm_agent import LlmAgent
from google.adk.runners import Runner
from google.adk.sessions import InMemorySessionService
from google.genai import types

from .agents import intake_agent, planner_agent

REPO_ROOT = Path(__file__).resolve().parents[1]
APP_NAME = "campusflow_factory"
USER_ID = "factory_orchestrator"
TRANSIENT_MARKERS = ("429", "503", "UNAVAILABLE", "RESOURCE_EXHAUSTED")

TERMINAL_STATES = {
    "REJECTED",
    "READY_FOR_HUMAN_MERGE",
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
    state_path = _run_dir(change_id) / "factory-state.json"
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
    state_path = _run_dir(change_id) / "factory-state.json"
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
    cr_text = (run_dir / "00-change-request.md").read_text(encoding="utf-8")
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
    (run_dir / "01-intake-report.md").write_text(report + "\n", encoding="utf-8")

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
    intake_path = run_dir / "01-intake-report.md"
    if not intake_path.is_file():
        raise FileNotFoundError(f"Missing {intake_path}; cannot run PlannerAgent.")
    intake_text = intake_path.read_text(encoding="utf-8")

    clarification_parts: list[str] = []
    req_decision_path = run_dir / "human-requirements-decision.json"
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
    (run_dir / "03-implementation-plan.md").write_text(plan + "\n", encoding="utf-8")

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
            evidence_path = _run_dir(change_id) / f"human-{gate}-decision.json"
            if not evidence_path.is_file():
                print(
                    f"[{change_id}] STOP: Gate {gate!r} is {decision!r} in state, "
                    f"but missing {evidence_path.name}."
                )
                return state
            evidence = json.loads(evidence_path.read_text(encoding="utf-8"))
            approver = evidence.get("recorded_by", "unknown")
            note = f"Human Gate ({gate}): {decision} by {approver}"
            state = _save_state(change_id, state, next_status, note)
            continue

        if current == "INTAKE_PENDING":
            next_status = _run_intake(change_id)
            state = _save_state(change_id, state, next_status, "IntakeAgent completed")
            continue

        if current == "PLANNING_PENDING":
            next_status = _run_planner(change_id)
            state = _save_state(change_id, state, next_status, "PlannerAgent completed")
            continue

        print(f"[{change_id}] STOP: State {current!r} is not handled by F2-A orchestrator yet.")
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