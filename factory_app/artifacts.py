"""Canonical names for files written under runs/<CR-ID>/.

Single source of truth for artifact filenames so tools, Skills and
runs/README.md stay in sync with docs/ARCHITECTURE.md and the agent
contracts in factory_app/contracts/*.yaml.
"""

from __future__ import annotations

CHANGE_REQUEST = "00-change-request.md"
INTAKE_REPORT = "01-intake-report.md"
IMPLEMENTATION_PLAN = "03-implementation-plan.md"
CODER_REPORT = "05-coder-report.md"
TEST_ANALYSIS = "06-test-analysis.md"
VERIFICATION = "07-verification.txt"
REVIEW_REPORT = "08-review-report.md"
SECURITY_REPORT = "09-security-report.md"
SECURITY_SCAN_RESULTS = "09-security-scans.json"
HUMAN_REVIEW_DECISIONS = "10-human-review-decisions.md"
FIX_REPORT = "11-fix-report.md"
RE_VERIFICATION = "12-re-verification.txt"
RE_REVIEW_REPORT = "13-re-review.md"
EVIDENCE_SUMMARY = "14-evidence-summary.md"
TRACEABILITY = "traceability.md"
FACTORY_RUN = "factory-run.json"
FACTORY_STATE = "factory-state.json"
TOOL_CALL_LOG = "tool-calls.jsonl"


def human_gate_decision_filename(gate: str) -> str:
    """Matches the naming scripts/approve_gate.py already writes."""
    return f"human-{gate}-decision.json"


# Files the Coder is allowed to read from its own run folder, per mode.
# Reports owned by other agents (06-/08-/09-) are intentionally excluded:
# the Coder must stay independent from Reviewer/Security/Test Analyst.
CODER_READABLE_RUN_FILES = frozenset(
    {
        CHANGE_REQUEST,
        IMPLEMENTATION_PLAN,
        human_gate_decision_filename("plan"),
        VERIFICATION,
        RE_VERIFICATION,
        HUMAN_REVIEW_DECISIONS,
    }
)

# Files the Reviewer is allowed to read from its own run folder, per mode.
# Coder/Security/Test-Analyst artifacts (05-/06-/09-/11-), tool-calls.jsonl,
# the raw factory-state.json and human-*.json decisions are intentionally
# excluded: the Reviewer must stay independent from the Coder, and git log /
# commit messages are never exposed by any tool at all.
REVIEWER_READABLE_RUN_FILES = frozenset(
    {
        CHANGE_REQUEST,
        IMPLEMENTATION_PLAN,
        VERIFICATION,
        RE_VERIFICATION,
        HUMAN_REVIEW_DECISIONS,
        REVIEW_REPORT,
    }
)

# Files the Security Agent is allowed to read from its own run folder.
# Coder/Test-Analyst/Reviewer artifacts (05-/06-/08-/11-/13-), tool-calls.jsonl,
# factory-state.json and human-*.json are excluded to keep security review
# independent.
SECURITY_READABLE_RUN_FILES = frozenset(
    {
        CHANGE_REQUEST,
        IMPLEMENTATION_PLAN,
        VERIFICATION,
        RE_VERIFICATION,
        HUMAN_REVIEW_DECISIONS,
        SECURITY_SCAN_RESULTS,
        SECURITY_REPORT,
    }
)

# Only files EvidenceAgent is permitted to write via write_run_evidence.
# Prevents overwriting factory-state.json, human gate decisions, or prior reports.
EVIDENCE_WRITABLE_FILES = frozenset(
    {
        EVIDENCE_SUMMARY,
        TRACEABILITY,
        FACTORY_RUN,
    }
)