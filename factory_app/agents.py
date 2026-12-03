import os
import threading
import time
from pathlib import Path

from dotenv import load_dotenv
from google.adk.agents.llm_agent import LlmAgent
from google.genai import types

from .prompts import (
    CODER_INSTRUCTION,
    EVIDENCE_INSTRUCTION,
    INTAKE_INSTRUCTION,
    PLANNER_INSTRUCTION,
    REVIEWER_INSTRUCTION,
    SECURITY_INSTRUCTION,
    TEST_ANALYST_INSTRUCTION,
)
from .tools import (
    list_repo_files,
    read_repo_file,
    run_baseline_verification,
    search_repo,
    write_run_evidence,
)
from .tools_coder import (
    git_commit,
    git_create_branch,
    inspect_git_diff,
    write_coder_report,
    write_src_file,
    write_test_file,
)
from .tools_coder import list_repo_files as coder_list_repo_files
from .tools_coder import read_repo_file as coder_read_repo_file
from .tools_coder import search_repo as coder_search_repo
from .tools_reviewer import find_symbol, write_review_report
from .tools_reviewer import inspect_git_diff as reviewer_inspect_git_diff
from .tools_reviewer import list_repo_files as reviewer_list_repo_files
from .tools_reviewer import read_repo_file as reviewer_read_repo_file
from .tools_reviewer import search_repo as reviewer_search_repo
from .tools_security import inspect_git_diff as security_inspect_git_diff
from .tools_security import list_repo_files as security_list_repo_files
from .tools_security import read_repo_file as security_read_repo_file
from .tools_security import run_security_scanners, write_security_report
from .tools_security import search_repo as security_search_repo

load_dotenv(Path(__file__).resolve().parents[1] / ".env")

DEFAULT_MODEL = "gemini-3.8-flash"
GEMINI_MODEL = os.getenv("GEMINI_MODEL", "").strip() or DEFAULT_MODEL

DEFAULT_MIN_REQUEST_INTERVAL_S = 4.5
_RATE_LIMIT_LOCK = threading.Lock()
_RATE_LIMIT_STATE: dict[str, float | None] = {"last_call_at": None}


def _get_min_request_interval_seconds() -> float:
    raw = os.getenv("GEMINI_MIN_REQUEST_INTERVAL_S", "").strip()
    if not raw:
        return DEFAULT_MIN_REQUEST_INTERVAL_S
    try:
        return max(0.0, float(raw))
    except ValueError:
        return DEFAULT_MIN_REQUEST_INTERVAL_S


def reset_model_rate_limiter() -> None:
    """Reset in-process pacing state (used by deterministic tests)."""
    with _RATE_LIMIT_LOCK:
        _RATE_LIMIT_STATE["last_call_at"] = None


def pace_model_request(callback_context: object, llm_request: object) -> None:
    """ADK before_model_callback that paces LLM calls below Free Tier RPM limits."""
    del callback_context, llm_request
    min_interval = _get_min_request_interval_seconds()
    if min_interval <= 0:
        return None
    with _RATE_LIMIT_LOCK:
        now = time.monotonic()
        last_call = _RATE_LIMIT_STATE["last_call_at"]
        if last_call is not None:
            remaining = min_interval - (now - last_call)
            if remaining > 0:
                time.sleep(remaining)
                now = time.monotonic()
        _RATE_LIMIT_STATE["last_call_at"] = now
    return None


READ_TOOLS = [list_repo_files, read_repo_file, search_repo]

# The Coder gets its own role-scoped read tools (tools_coder.py), not the
# shared READ_TOOLS: the shared read_repo_file/list_repo_files can read all of
# runs/<CR-ID>/, which would let the Coder read Reviewer/Security reports and
# break independent review. Their __name__ still matches the YAML contract.
CODER_TOOLS = [
    coder_list_repo_files,
    coder_read_repo_file,
    coder_search_repo,
    write_src_file,
    write_test_file,
    run_baseline_verification,
    inspect_git_diff,
    git_create_branch,
    git_commit,
    write_coder_report,
]

# Same reasoning as CODER_TOOLS, mirrored for the Reviewer: its own
# role-scoped tools (tools_reviewer.py) read a different, narrower
# runs/<CR-ID>/ whitelist that excludes every Coder/Security/Test-Analyst
# artifact, so the Reviewer cannot read what the Coder produced.
REVIEWER_TOOLS = [
    reviewer_list_repo_files,
    reviewer_read_repo_file,
    reviewer_search_repo,
    reviewer_inspect_git_diff,
    find_symbol,
    write_review_report,
]

SECURITY_TOOLS = [
    security_list_repo_files,
    security_read_repo_file,
    security_search_repo,
    security_inspect_git_diff,
    run_security_scanners,
    write_security_report,
]

intake_agent = LlmAgent(
    name="IntakeAgent",
    model=GEMINI_MODEL,
    description=(
        "Analyzes a Change Request, detects ambiguity, and produces a bounded intake report."
    ),
    instruction=INTAKE_INSTRUCTION,
    tools=[*READ_TOOLS],
    output_key="intake_report",
    before_model_callback=pace_model_request,
)

planner_agent = LlmAgent(
    name="PlannerAgent",
    model=GEMINI_MODEL,
    description="Creates an implementation plan without changing code.",
    instruction=PLANNER_INSTRUCTION + "\n\nIntake report:\n{intake_report}",
    tools=READ_TOOLS,
    output_key="implementation_plan",
    before_model_callback=pace_model_request,
)

coder_agent = LlmAgent(
    name="CoderAgent",
    model=GEMINI_MODEL,
    description=(
        "Write-scoped Coder Agent. Implements a human-approved plan, or only "
        "human-authorized fixes, on a dedicated factory/<CR-ID> branch. Runs in "
        "its own session; publishes nothing into shared session state."
    ),
    instruction=CODER_INSTRUCTION,
    tools=CODER_TOOLS,
    generate_content_config=types.GenerateContentConfig(temperature=0.1),
    before_model_callback=pace_model_request,
    # No output_key: the Coder's report is a file (05-coder-report.md /
    # 11-fix-report.md) written via write_coder_report, never session state.
    # Publishing it into state would leak the Coder's context into any agent
    # that later reads that key, breaking independent review.
)

test_analyst_agent = LlmAgent(
    name="TestAnalystAgent",
    model=GEMINI_MODEL,
    description=(
        "Finds test gaps and adds authorized tests under tests/product/ "
        "without modifying product code."
    ),
    instruction=TEST_ANALYST_INSTRUCTION,
    tools=[*READ_TOOLS, write_test_file, run_baseline_verification, inspect_git_diff],
    output_key="test_analysis",
    before_model_callback=pace_model_request,
)

reviewer_agent = LlmAgent(
    name="ReviewerAgent",
    model=GEMINI_MODEL,
    description=(
        "Independent, read-only Reviewer Agent. Reviews a verified implementation "
        "candidate or re-reviews a fix, citing file:line evidence. Runs in its own "
        "session; publishes nothing into shared session state; never decides PASS."
    ),
    instruction=REVIEWER_INSTRUCTION,
    tools=REVIEWER_TOOLS,
    generate_content_config=types.GenerateContentConfig(temperature=0.1),
    before_model_callback=pace_model_request,
    # No output_key: the Reviewer's report is a file (08-review-report.md /
    # 13-re-review.md) written via write_review_report, never session state.
    # Publishing it into state would leak the Reviewer's findings into any
    # agent that later reads that key, breaking independent review.
)

security_agent = LlmAgent(
    name="SecurityAgent",
    model=GEMINI_MODEL,
    description=(
        "Independent, read-only Security Reviewer Agent with deterministic "
        "SAST/secrets/SCA scanners. Runs in its own session and publishes "
        "nothing into shared session state."
    ),
    instruction=SECURITY_INSTRUCTION,
    tools=SECURITY_TOOLS,
    generate_content_config=types.GenerateContentConfig(temperature=0.1),
    before_model_callback=pace_model_request,
)

evidence_agent = LlmAgent(
    name="EvidenceAgent",
    model=GEMINI_MODEL,
    description="Consolidates evidence without making the final release decision.",
    instruction=EVIDENCE_INSTRUCTION,
    tools=[*READ_TOOLS, write_run_evidence],
    output_key="evidence_summary",
    before_model_callback=pace_model_request,
)
