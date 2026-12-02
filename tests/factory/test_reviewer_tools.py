import json
from pathlib import Path

import _reviewer_git_helpers as gh
import pytest
import yaml

from factory_app import artifacts, tools_reviewer
from factory_app.agents import REVIEWER_TOOLS, reviewer_agent
from factory_app.prompts import REVIEWER_INSTRUCTION
from factory_app.review_report_validation import validate_review_report

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / ".agents" / "skills" / "reviewing-change-requests"
CHANGE_ID = gh.DEFAULT_CHANGE_ID

VALID_REPORT = f"""# Independent Review Report - {CHANGE_ID}

## Review Context

Change ID: {CHANGE_ID}
Mode: review

## Review Contract

- Requirements / AC in scope: AC-00.1
- Expected dependency flow: API -> Service -> Repository

## Requirements Reviewed

- AC-00.1: covered by test_add_returns_sum.

## Verification Evidence Reviewed

- `runs/{CHANGE_ID}/07-verification.txt`: PASS.

## Findings

### RF-01 - MUST FIX

Category: example
Requirement / AC: AC-00.1
File / Line: `campusflow/sample_service.py:1`
Evidence: the module docstring.
Problem: illustrative finding for the test fixture.
Risk: none, this is a fixture.
Recommended next step: none.

## Missing Evidence / Open Questions

- None.

## Summary

MUST FIX count: 1
SHOULD FIX count: 0
OPTIONAL count: 0

Human decision required: YES
"""


# --- verification gate -------------------------------------------------------


def test_inspect_git_diff_denied_without_pass_verification(tmp_path):
    repo, base_commit = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID, base_commit=base_commit)
    result = tools_reviewer.inspect_git_diff_impl(change_id=CHANGE_ID, mode="review", repo=repo)
    assert result["ok"] is False
    assert result["denied"] is True
    assert result["error"] == "verification_gate_failed"


def test_inspect_git_diff_denied_when_verification_fail(tmp_path):
    repo, base_commit = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID, base_commit=base_commit)
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=False)
    result = tools_reviewer.inspect_git_diff_impl(change_id=CHANGE_ID, mode="review", repo=repo)
    assert result["error"] == "verification_gate_failed"


def test_inspect_git_diff_allowed_with_pass_verification(tmp_path):
    repo, base_commit = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID, base_commit=base_commit)
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=True)
    result = tools_reviewer.inspect_git_diff_impl(change_id=CHANGE_ID, mode="review", repo=repo)
    assert result["ok"] is True


def test_unknown_mode_denied(tmp_path):
    repo, base_commit = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID, base_commit=base_commit)
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=True)
    result = tools_reviewer.inspect_git_diff_impl(
        change_id=CHANGE_ID, mode="approve_everything", repo=repo
    )
    assert result == {"ok": False, "denied": True, "error": "unknown mode"}


def test_invalid_change_id_rejected(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    result = tools_reviewer.read_repo_file_impl("AGENTS.md", change_id="../x", repo=repo)
    assert result == {"ok": False, "denied": True, "error": "invalid change_id"}


# --- read scope ----------------------------------------------------------------


@pytest.mark.parametrize(
    "path",
    [
        f"runs/{CHANGE_ID}/05-coder-report.md",
        f"runs/{CHANGE_ID}/06-test-analysis.md",
        f"runs/{CHANGE_ID}/09-security-report.md",
        f"runs/{CHANGE_ID}/11-fix-report.md",
        f"runs/{CHANGE_ID}/tool-calls.jsonl",
        f"runs/{CHANGE_ID}/factory-state.json",
        f"runs/{CHANGE_ID}/human-plan-decision.json",
        "../outside.md",
        "C:/outside.md",
        ".env",
    ],
)
def test_read_repo_file_denies_coder_and_forbidden_paths(tmp_path, path):
    repo, _ = gh.init_repo(tmp_path)
    for name in (
        "05-coder-report.md",
        "06-test-analysis.md",
        "09-security-report.md",
        "11-fix-report.md",
        "tool-calls.jsonl",
        "factory-state.json",
        "human-plan-decision.json",
    ):
        gh.write_run_file(repo, CHANGE_ID, name)
    result = tools_reviewer.read_repo_file_impl(path, change_id=CHANGE_ID, repo=repo)
    assert result["ok"] is False
    assert result["denied"] is True


def test_read_repo_file_denies_other_cr_runs(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    other = "CR-951"
    gh.write_run_file(repo, other, artifacts.CHANGE_REQUEST, "other CR\n")
    result = tools_reviewer.read_repo_file_impl(
        f"runs/{other}/{artifacts.CHANGE_REQUEST}", change_id=CHANGE_ID, repo=repo
    )
    assert result["ok"] is False
    assert result["denied"] is True


def test_read_repo_file_allows_review_scope(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    gh.write_run_file(repo, CHANGE_ID, artifacts.CHANGE_REQUEST, "the CR\n")
    gh.write_run_file(repo, CHANGE_ID, artifacts.IMPLEMENTATION_PLAN, "the plan\n")
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=True)
    scope = (artifacts.CHANGE_REQUEST, artifacts.IMPLEMENTATION_PLAN, artifacts.VERIFICATION)
    for filename in scope:
        result = tools_reviewer.read_repo_file_impl(
            f"runs/{CHANGE_ID}/{filename}", change_id=CHANGE_ID, repo=repo
        )
        assert result["ok"] is True, filename
    result = tools_reviewer.read_repo_file_impl("AGENTS.md", change_id=CHANGE_ID, repo=repo)
    assert result["ok"] is True


def test_read_repo_file_allows_re_review_scope(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    gh.write_verification(repo, CHANGE_ID, artifacts.RE_VERIFICATION, passed=True)
    gh.write_run_file(repo, CHANGE_ID, artifacts.HUMAN_REVIEW_DECISIONS, "ACCEPTED\n")
    gh.write_run_file(repo, CHANGE_ID, artifacts.REVIEW_REPORT, "earlier review\n")
    for filename in (
        artifacts.RE_VERIFICATION,
        artifacts.HUMAN_REVIEW_DECISIONS,
        artifacts.REVIEW_REPORT,
    ):
        result = tools_reviewer.read_repo_file_impl(
            f"runs/{CHANGE_ID}/{filename}", change_id=CHANGE_ID, repo=repo
        )
        assert result["ok"] is True, filename


def test_list_repo_files_excludes_coder_report(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    gh.write_run_file(repo, CHANGE_ID, artifacts.CODER_REPORT, "secret\n")
    gh.write_run_file(repo, CHANGE_ID, artifacts.VERIFICATION, "VERIFY_REPO: PASS\n")
    listing = tools_reviewer.list_repo_files_impl(
        f"runs/{CHANGE_ID}", change_id=CHANGE_ID, repo=repo
    )
    assert listing["ok"] is True
    assert f"runs/{CHANGE_ID}/{artifacts.VERIFICATION}" in listing["files"]
    assert f"runs/{CHANGE_ID}/{artifacts.CODER_REPORT}" not in listing["files"]


def test_search_repo_ignores_coder_report(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    unique = "UNIQUEKEYWORDXYZ"
    gh.write_run_file(repo, CHANGE_ID, artifacts.CODER_REPORT, f"{unique} is here\n")
    result = tools_reviewer.search_repo_impl(unique, change_id=CHANGE_ID, repo=repo)
    assert result["ok"] is True
    assert result["matches"] == []


# --- inspect_git_diff scope and commit-message isolation ---------------------


def test_inspect_git_diff_scope_and_excludes_commit_message(tmp_path):
    repo, base_commit = gh.init_repo(tmp_path)
    secret_message = "SECRET_COMMIT_MESSAGE_KEYWORD"
    (repo / "campusflow" / "sample_service.py").write_text(
        gh.SAMPLE_SERVICE + "\n\ndef subtract(a, b):\n    return a - b\n", encoding="utf-8"
    )
    (repo / "README.md").write_text("unrelated change\n", encoding="utf-8")
    gh._run_git(repo, "add", "-A")
    gh._run_git(repo, "commit", "-q", "-m", secret_message)
    gh.write_state(repo, CHANGE_ID, base_commit=base_commit)
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=True)

    result = tools_reviewer.inspect_git_diff_impl(change_id=CHANGE_ID, mode="review", repo=repo)
    assert result["ok"] is True
    assert "subtract" in result["diff"]
    assert "README" not in result["diff"]
    assert secret_message not in result["diff"]


def test_inspect_git_diff_rejects_path_outside_scope(tmp_path):
    repo, base_commit = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID, base_commit=base_commit)
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=True)
    result = tools_reviewer.inspect_git_diff_impl(
        change_id=CHANGE_ID, mode="review", path="docs/REQUIREMENTS.md", repo=repo
    )
    assert result["ok"] is False
    assert result["denied"] is True


# --- find_symbol ---------------------------------------------------------------


def test_find_symbol_found(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    result = tools_reviewer.find_symbol_impl("add", change_id=CHANGE_ID, repo=repo)
    assert result["ok"] is True
    assert result["found"] is True
    assert result["matches"][0]["path"] == "campusflow/sample_service.py"


def test_find_symbol_not_found(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    result = tools_reviewer.find_symbol_impl("priority_boost", change_id=CHANGE_ID, repo=repo)
    assert result["ok"] is True
    assert result["found"] is False
    assert result["matches"] == []


def test_find_symbol_does_not_execute_module(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    sentinel = repo / "side_effect_ran.txt"
    (repo / "campusflow" / "with_side_effect.py").write_text(
        f'open(r"{sentinel}", "w").close()\n\n\ndef dangerous():\n    pass\n', encoding="utf-8"
    )
    result = tools_reviewer.find_symbol_impl("dangerous", change_id=CHANGE_ID, repo=repo)
    assert result["ok"] is True
    assert result["found"] is True
    assert not sentinel.exists()


# --- write_review_report ---------------------------------------------------------


def test_write_review_report_allowed_with_pass_verification(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=True)
    result = tools_reviewer.write_review_report_impl(
        VALID_REPORT, change_id=CHANGE_ID, mode="review", repo=repo
    )
    assert result["ok"] is True
    assert (repo / "runs" / CHANGE_ID / artifacts.REVIEW_REPORT).is_file()


def test_write_review_report_rejects_existing_file(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=True)
    first = tools_reviewer.write_review_report_impl(
        VALID_REPORT, change_id=CHANGE_ID, mode="review", repo=repo
    )
    assert first["ok"] is True
    second = tools_reviewer.write_review_report_impl(
        VALID_REPORT, change_id=CHANGE_ID, mode="review", repo=repo
    )
    assert second["ok"] is False
    assert second["error"] == "report already exists"


def test_write_review_report_rejects_invalid_report(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=True)
    broken = VALID_REPORT.replace("Human decision required: YES\n", "")
    result = tools_reviewer.write_review_report_impl(
        broken, change_id=CHANGE_ID, mode="review", repo=repo
    )
    assert result["ok"] is False
    assert "Human decision required" in result["error"]


def test_write_review_report_re_review_requires_gate2(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    gh.write_verification(repo, CHANGE_ID, artifacts.RE_VERIFICATION, passed=True)
    gh.write_state(repo, CHANGE_ID, review="PENDING")
    result = tools_reviewer.write_review_report_impl(
        VALID_REPORT, change_id=CHANGE_ID, mode="re_review", repo=repo
    )
    assert result["error"] == "missing_gate2_approval"

    gh.write_state(repo, CHANGE_ID, review="APPROVED")
    result = tools_reviewer.write_review_report_impl(
        VALID_REPORT, change_id=CHANGE_ID, mode="re_review", repo=repo
    )
    assert result["error"] == "missing_human_review_decisions"

    gh.write_run_file(repo, CHANGE_ID, artifacts.HUMAN_REVIEW_DECISIONS)
    re_review_report = VALID_REPORT + "\nRF-01 re-review status: RESOLVED\n"
    result = tools_reviewer.write_review_report_impl(
        re_review_report, change_id=CHANGE_ID, mode="re_review", repo=repo
    )
    assert result["ok"] is True
    assert (repo / "runs" / CHANGE_ID / artifacts.RE_REVIEW_REPORT).is_file()


# --- validator -------------------------------------------------------------------


def test_validate_review_report_rejects_wrong_counts():
    broken = VALID_REPORT.replace("MUST FIX count: 1", "MUST FIX count: 0")
    result = validate_review_report(broken)
    assert result.ok is False
    assert any("does not match" in e for e in result.errors)


def test_validate_review_report_rejects_nonexistent_citation(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    broken = VALID_REPORT.replace(
        "campusflow/sample_service.py:1", "campusflow/does_not_exist.py:1"
    )
    result = validate_review_report(broken, repo=repo)
    assert result.ok is False
    assert any("does not exist" in e for e in result.errors)


def test_validate_review_report_rejects_release_verdict():
    broken = VALID_REPORT.replace(
        "Human decision required: YES", "Overall status: READY FOR HUMAN MERGE"
    )
    result = validate_review_report(broken)
    assert result.ok is False
    assert any("verdict" in e for e in result.errors)


def test_validate_review_report_requires_human_decision_line():
    broken = VALID_REPORT.replace("Human decision required: YES\n", "")
    result = validate_review_report(broken)
    assert result.ok is False
    assert any("Human decision required" in e for e in result.errors)


def test_validate_review_report_rejects_forbidden_artifact_mention():
    broken = VALID_REPORT + "\nSee also runs/CR-950/05-coder-report.md for context.\n"
    result = validate_review_report(broken)
    assert result.ok is False
    assert any("excluded artifact" in e for e in result.errors)


# --- contract / independence --------------------------------------------------


def test_reviewer_tools_match_contract():
    contract = yaml.safe_load((ROOT / "factory_app" / "contracts" / "reviewer.yaml").read_text())
    tool_names = {
        getattr(tool, "__name__", None) or getattr(tool, "name", None) for tool in REVIEWER_TOOLS
    }
    assert tool_names == set(contract["allowed_tools"])


def test_reviewer_tools_exclude_write_and_git():
    tool_names = {
        getattr(tool, "__name__", None) or getattr(tool, "name", None) for tool in REVIEWER_TOOLS
    }
    assert tool_names.isdisjoint({"write_src_file", "write_test_file", "git_commit", "merge_pr"})


def test_reviewer_instruction_has_no_braces():
    assert "{" not in REVIEWER_INSTRUCTION
    assert "}" not in REVIEWER_INSTRUCTION


def test_reviewer_agent_has_no_sub_agents():
    assert not reviewer_agent.sub_agents


def test_reviewer_agent_output_key_removed():
    assert reviewer_agent.output_key is None


def test_reviewer_tools_never_expose_coder_artifacts(tmp_path):
    repo, base_commit = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID, base_commit=base_commit)
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=True)
    unique = "CODERSECRETKEYWORD"
    gh.write_run_file(repo, CHANGE_ID, artifacts.CODER_REPORT, f"{unique}\n")
    gh.write_run_file(
        repo,
        CHANGE_ID,
        artifacts.TOOL_CALL_LOG,
        json.dumps({"tool": "write_src_file", "agent": "CoderAgent", "session_id": "coder-sess"})
        + "\n",
    )

    listing = tools_reviewer.list_repo_files_impl(
        f"runs/{CHANGE_ID}", change_id=CHANGE_ID, repo=repo
    )
    assert all("05-coder-report" not in f and "tool-calls" not in f for f in listing["files"])

    read_coder = tools_reviewer.read_repo_file_impl(
        f"runs/{CHANGE_ID}/{artifacts.CODER_REPORT}", change_id=CHANGE_ID, repo=repo
    )
    assert read_coder["denied"] is True

    search = tools_reviewer.search_repo_impl(unique, change_id=CHANGE_ID, repo=repo)
    assert search["matches"] == []


def test_tool_call_log_includes_agent_and_session(tmp_path):
    repo, _ = gh.init_repo(tmp_path)
    tools_reviewer.read_repo_file_impl(
        "AGENTS.md",
        change_id=CHANGE_ID,
        repo=repo,
        agent="ReviewerAgent",
        session_id="reviewer-session-1",
    )
    log_path = repo / "runs" / CHANGE_ID / artifacts.TOOL_CALL_LOG
    lines = log_path.read_text(encoding="utf-8").strip().splitlines()
    entry = json.loads(lines[-1])
    assert entry["agent"] == "ReviewerAgent"
    assert entry["session_id"] == "reviewer-session-1"
    assert entry["tool"] == "read_repo_file"


def test_skill_trigger_and_execution_cases_meet_minimums():
    triggers = json.loads((SKILL_DIR / "evals" / "trigger_cases.json").read_text())
    assert len(triggers["positive"]) >= 3
    assert len(triggers["negative"]) >= 3

    execution = json.loads((SKILL_DIR / "evals" / "execution_cases.json").read_text())
    assert len(execution["cases"]) >= 5
    assert any("boundary" in case["id"] for case in execution["cases"])
