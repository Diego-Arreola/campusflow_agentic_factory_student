from __future__ import annotations

import argparse
import json
import sys
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
VALID_GATES = ("requirements", "plan", "review", "release")
VALID_DECISIONS = ("APPROVED", "MODIFIED", "REJECTED", "DEFERRED")

EXPECTED_STATE_BY_GATE = {
    "requirements": "AWAITING_REQUIREMENTS_CLARIFICATION",
    "plan": "AWAITING_PLAN_APPROVAL",
    "review": "AWAITING_REVIEW_DECISIONS",
    "release": "AWAITING_RELEASE_DECISION",
}


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="Record an auditable Human Gate decision without bypassing workflow order."
    )
    parser.add_argument("change_id", type=str.upper, help="Change Request ID, e.g. CR-001")
    parser.add_argument(
        "gate",
        type=str.lower,
        choices=VALID_GATES,
        help="Human gate name",
    )
    parser.add_argument(
        "decision",
        type=str.upper,
        choices=VALID_DECISIONS,
        help="Human decision",
    )
    parser.add_argument(
        "reason",
        nargs="+",
        help="Explicit rationale or clarified business policy",
    )
    parser.add_argument(
        "--by",
        default=None,
        help='Optional approver name and role, e.g. "Nombre / Tech Lead"',
    )
    return parser.parse_args()


def _resolve_approver(explicit_by: str | None) -> str:
    if explicit_by is not None:
        cleaned = explicit_by.strip()
        if not cleaned:
            raise SystemExit("--by cannot be empty")
        return cleaned
    if not sys.stdin.isatty():
        raise SystemExit('Non-interactive terminal: pass --by "Name / Role"')
    entered = input('Approver name and role (e.g. "Name / Tech Lead"): ').strip()
    if not entered:
        raise SystemExit("Human decision requires approver name and role")
    return entered


def main() -> None:
    args = _parse_args()
    change_id = args.change_id.strip()
    gate = args.gate
    decision = args.decision
    reason = " ".join(args.reason).strip()
    if not reason:
        raise SystemExit("Human decision requires a reason")

    run = ROOT / "runs" / change_id
    state_path = run / "factory-state.json"
    if not state_path.exists():
        raise SystemExit(f"Run not found: {change_id}")

    state = json.loads(state_path.read_text(encoding="utf-8"))
    current_status = state.get("status")
    expected_status = EXPECTED_STATE_BY_GATE[gate]
    if current_status != expected_status:
        raise SystemExit(
            f"Gate {gate!r} cannot be recorded while status is {current_status!r} "
            f"(expected {expected_status!r})."
        )

    recorded_by = _resolve_approver(args.by)
    now = datetime.now(timezone.utc).isoformat()
    state["human_gates"][gate] = decision
    state["updated_at"] = now
    state_path.write_text(json.dumps(state, indent=2) + "\n", encoding="utf-8")

    evidence = {
        "change_id": change_id,
        "gate": gate,
        "decision": decision,
        "reason": reason,
        "status_at_decision": current_status,
        "recorded_at": now,
        "recorded_by": recorded_by,
    }
    path = run / f"human-{gate}-decision.json"
    path.write_text(json.dumps(evidence, indent=2) + "\n", encoding="utf-8")
    print(f"Recorded {gate}: {decision} by {recorded_by} -> {path.relative_to(ROOT)}")


if __name__ == "__main__":
    main()