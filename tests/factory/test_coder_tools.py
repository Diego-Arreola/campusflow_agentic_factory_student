import json
from pathlib import Path

import _coder_git_helpers as gh
import pytest
import yaml

from factory_app import artifacts, guards, tools_coder
from factory_app.agents import CODER_TOOLS, coder_agent
from factory_app.coder_report_validation import validate_coder_report
from factory_app.prompts import CODER_INSTRUCTION

ROOT = Path(__file__).resolve().parents[2]
SKILL_DIR = ROOT / ".agents" / "skills" / "implementing-approved-changes"
CHANGE_ID = gh.DEFAULT_CHANGE_ID

VALID_REPORT = f"""# Coder Report - {CHANGE_ID}

## Change

Added a sample feature.

## Requirements Covered

- AC-00.1: done.

## Implementation Plan

- Implement X: done.

## Files Changed

- `campusflow/sample_service.py` - added a new function.

## Tests Added / Updated

- `tests/product/test_sample.py::test_add_returns_sum` - AC-00.1.

## Commands Executed

- `python -m pytest -q`

## Verification Result

0 exit code, all tests passed.

## Assumptions

- None.

## Known Limitations

- None.

## Self-Check

- [x] Every AC listed above has a test in Tests Added / Updated.
- [x] No existing test was deleted, renamed, skipped, or marked xfail.
- [x] Files Changed lists every file actually touched, and nothing else.
- [x] Verification Result reflects a command that was actually run.

This report is NOT an approval.
"""


# --- gates -------------------------------------------------------------------


def test_write_denied_without_both_gates(tmp_path):
    repo = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID, requirements="APPROVED", plan="PENDING")
    gh.checkout_factory_branch(repo, CHANGE_ID)
    result = tools_coder.write_src_file_impl(
        "campusflow/new_file.py", "x = 1\n", change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert result["ok"] is False
    assert result["denied"] is True
    assert result["error"] == "missing_gate1_approval"
    assert not (repo / "campusflow" / "new_file.py").is_file()


def test_write_allowed_with_both_gates_approved(tmp_path):
    repo = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID)
    gh.checkout_factory_branch(repo, CHANGE_ID)
    result = tools_coder.write_src_file_impl(
        "campusflow/new_file.py", "x = 1\n", change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert result["ok"] is True
    assert (repo / "campusflow" / "new_file.py").read_text(encoding="utf-8") == "x = 1\n"


def test_unknown_mode_denied(tmp_path):
    repo = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID)
    gh.checkout_factory_branch(repo, CHANGE_ID)
    result = tools_coder.write_src_file_impl(
        "campusflow/new_file.py",
        "x = 1\n",
        change_id=CHANGE_ID,
        mode="refactor_everything",
        repo=repo,
    )
    assert result == {"ok": False, "denied": True, "error": "unknown mode"}


def test_findings_fix_requires_review_gate(tmp_path):
    repo = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID, review="PENDING")
    gh.checkout_factory_branch(repo, CHANGE_ID)
    result = tools_coder.write_src_file_impl(
        "campusflow/new_file.py", "x = 1\n", change_id=CHANGE_ID, mode="findings_fix", repo=repo
    )
    assert result["error"] == "missing_gate2_approval"

    gh.write_state(repo, CHANGE_ID, review="APPROVED")
    result = tools_coder.write_src_file_impl(
        "campusflow/new_file.py", "x = 1\n", change_id=CHANGE_ID, mode="findings_fix", repo=repo
    )
    assert result["error"] == "missing_human_review_decisions"

    gh.write_run_file(repo, CHANGE_ID, artifacts.HUMAN_REVIEW_DECISIONS)
    result = tools_coder.write_src_file_impl(
        "campusflow/new_file.py", "x = 1\n", change_id=CHANGE_ID, mode="findings_fix", repo=repo
    )
    assert result["ok"] is True


def test_invalid_change_id_rejected(tmp_path):
    repo = gh.init_repo(tmp_path)
    result = tools_coder.write_src_file_impl(
        "campusflow/new_file.py", "x = 1\n", change_id="../x", mode="implement", repo=repo
    )
    assert result == {"ok": False, "denied": True, "error": "invalid change_id"}


# --- branch ------------------------------------------------------------------


def test_write_denied_outside_branch(tmp_path):
    repo = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID)
    # Stays on the default branch instead of factory/<CHANGE_ID>.
    result = tools_coder.write_src_file_impl(
        "campusflow/new_file.py", "x = 1\n", change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert result["error"] == "wrong git branch"


def test_git_commit_denied_on_main(tmp_path):
    repo = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID)
    result = tools_coder.git_commit_impl(
        "a commit", change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert result["error"] == "wrong git branch"


# --- write path allowlists ----------------------------------------------------


@pytest.mark.parametrize(
    "relative_path",
    [
        "docs/REQUIREMENTS.md",
        "factory_app/tools_coder.py",
        "scripts/approve_gate.py",
        "pyproject.toml",
        "../outside.py",
        "C:/outside.py",
        "campusflow/not_python.txt",
    ],
)
def test_write_src_file_denied_paths(tmp_path, relative_path):
    repo = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID)
    gh.checkout_factory_branch(repo, CHANGE_ID)
    result = tools_coder.write_src_file_impl(
        relative_path, "x = 1\n", change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert result["ok"] is False
    assert result["denied"] is True


@pytest.mark.parametrize(
    "relative_path",
    [
        "docs/REQUIREMENTS.md",
        "factory_app/tools_coder.py",
        "scripts/approve_gate.py",
        "pyproject.toml",
        "tests/product/conftest.py",
        "../outside.py",
        "C:/outside.py",
        "tests/product/not_python.txt",
    ],
)
def test_write_test_file_denied_paths(tmp_path, relative_path):
    repo = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID)
    gh.checkout_factory_branch(repo, CHANGE_ID)
    result = tools_coder.write_test_file_impl(
        relative_path,
        "def test_x():\n    assert True\n",
        change_id=CHANGE_ID,
        mode="implement",
        repo=repo,
    )
    assert result["ok"] is False
    assert result["denied"] is True


# --- test integrity ------------------------------------------------------------


def test_write_test_file_denies_removed_test(tmp_path):
    repo = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID)
    gh.checkout_factory_branch(repo, CHANGE_ID)
    before = "def test_a():\n    assert True\n\n\ndef test_b():\n    assert True\n"
    after = "def test_a():\n    assert True\n"
    first = tools_coder.write_test_file_impl(
        "tests/product/test_pair.py", before, change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert first["ok"] is True
    second = tools_coder.write_test_file_impl(
        "tests/product/test_pair.py", after, change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert second["ok"] is False
    assert "test_b" in second["error"]


def test_write_test_file_denies_skip_marker(tmp_path):
    repo = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID)
    gh.checkout_factory_branch(repo, CHANGE_ID)
    before = "def test_a():\n    assert True\n"
    after = "import pytest\n\n\n@pytest.mark.xfail\ndef test_a():\n    assert True\n"
    first = tools_coder.write_test_file_impl(
        "tests/product/test_skip.py", before, change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert first["ok"] is True
    second = tools_coder.write_test_file_impl(
        "tests/product/test_skip.py", after, change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert second["ok"] is False
    assert "xfail" in second["error"]


def test_write_test_file_allows_removing_strict_xfail(tmp_path):
    repo = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID)
    gh.checkout_factory_branch(repo, CHANGE_ID)
    # The xfail already exists in the repo before this Coder session starts
    # (like tests/product/test_known_gaps.py's CR-003 defect) - the Coder is
    # not the one adding it, only removing it once the plan targets it.
    existing_path = repo / "tests" / "product" / "test_fixed.py"
    existing_path.write_text(
        "import pytest\n\n\n"
        '@pytest.mark.xfail(reason="known defect", strict=True)\n'
        "def test_a():\n    assert True\n",
        encoding="utf-8",
    )
    gh.commit_all(repo, "pre-existing xfail")

    after = "def test_a():\n    assert True\n"
    result = tools_coder.write_test_file_impl(
        "tests/product/test_fixed.py", after, change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert result["ok"] is True


# --- read scope ----------------------------------------------------------------


def test_read_repo_file_denies_other_agent_reports(tmp_path):
    repo = gh.init_repo(tmp_path)
    gh.write_run_file(repo, CHANGE_ID, artifacts.CODER_REPORT, "secret coder reasoning\n")
    gh.write_run_file(repo, CHANGE_ID, artifacts.REVIEW_REPORT, "reviewer findings\n")
    gh.write_run_file(repo, CHANGE_ID, artifacts.SECURITY_REPORT, "security findings\n")
    for filename in (artifacts.CODER_REPORT, artifacts.REVIEW_REPORT, artifacts.SECURITY_REPORT):
        result = tools_coder.read_repo_file_impl(
            f"runs/{CHANGE_ID}/{filename}", change_id=CHANGE_ID, repo=repo
        )
        assert result["ok"] is False, filename
        assert result["denied"] is True


def test_read_repo_file_denies_other_cr_runs(tmp_path):
    repo = gh.init_repo(tmp_path)
    other = "CR-901"
    gh.write_run_file(repo, other, artifacts.CHANGE_REQUEST, "other CR\n")
    result = tools_coder.read_repo_file_impl(
        f"runs/{other}/{artifacts.CHANGE_REQUEST}", change_id=CHANGE_ID, repo=repo
    )
    assert result["ok"] is False
    assert result["denied"] is True


def test_read_repo_file_allows_verification_and_decisions(tmp_path):
    repo = gh.init_repo(tmp_path)
    gh.write_run_file(repo, CHANGE_ID, artifacts.VERIFICATION, "pytest: 0\n")
    gh.write_run_file(repo, CHANGE_ID, artifacts.HUMAN_REVIEW_DECISIONS, "ACCEPTED\n")
    for filename in (artifacts.VERIFICATION, artifacts.HUMAN_REVIEW_DECISIONS):
        result = tools_coder.read_repo_file_impl(
            f"runs/{CHANGE_ID}/{filename}", change_id=CHANGE_ID, repo=repo
        )
        assert result["ok"] is True, filename

    listing = tools_coder.list_repo_files_impl(f"runs/{CHANGE_ID}", change_id=CHANGE_ID, repo=repo)
    assert listing["ok"] is True
    assert f"runs/{CHANGE_ID}/{artifacts.VERIFICATION}" in listing["files"]
    assert f"runs/{CHANGE_ID}/{artifacts.CODER_REPORT}" not in listing["files"]


# --- git_commit ------------------------------------------------------------------


def test_git_commit_stages_only_allowed_paths(tmp_path):
    repo = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID)
    gh.checkout_factory_branch(repo, CHANGE_ID)
    (repo / "campusflow" / "sample_service.py").write_text(
        gh.SAMPLE_SERVICE + "\n\ndef sub(a, b):\n    return a - b\n", encoding="utf-8"
    )
    (repo / "README.md").write_text("not allowed to be staged by the coder\n", encoding="utf-8")

    result = tools_coder.git_commit_impl(
        "add sub()", change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert result["ok"] is True
    assert result["staged"] == ["campusflow/sample_service.py"]
    assert "README.md" in gh.git_status(repo)


# --- write_coder_report -----------------------------------------------------------


def test_write_coder_report_rejects_mismatched_diff(tmp_path):
    repo = gh.init_repo(tmp_path)
    base_commit = gh.checkout_factory_branch(repo, CHANGE_ID)
    gh.write_state(repo, CHANGE_ID, base_commit=base_commit)
    # No real change on disk yet; the report claims one anyway.
    result = tools_coder.write_coder_report_impl(
        VALID_REPORT, change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert result["ok"] is False
    assert "Files Changed" in result["error"]


def test_write_coder_report_accepts_matching_diff(tmp_path):
    repo = gh.init_repo(tmp_path)
    base_commit = gh.checkout_factory_branch(repo, CHANGE_ID)
    gh.write_state(repo, CHANGE_ID, base_commit=base_commit)
    (repo / "campusflow" / "sample_service.py").write_text(
        gh.SAMPLE_SERVICE + "\n\ndef sub(a, b):\n    return a - b\n", encoding="utf-8"
    )
    result = tools_coder.write_coder_report_impl(
        VALID_REPORT, change_id=CHANGE_ID, mode="implement", repo=repo
    )
    assert result["ok"] is True
    assert (repo / "runs" / CHANGE_ID / artifacts.CODER_REPORT).is_file()


# --- contract / independence --------------------------------------------------


def test_coder_tools_match_contract():
    contract = yaml.safe_load((ROOT / "factory_app" / "contracts" / "coder.yaml").read_text())
    tool_names = {
        getattr(tool, "__name__", None) or getattr(tool, "name", None) for tool in CODER_TOOLS
    }
    assert tool_names == set(contract["allowed_tools"])


def test_coder_instruction_has_no_braces():
    assert "{" not in CODER_INSTRUCTION
    assert "}" not in CODER_INSTRUCTION


def test_coder_agent_has_no_sub_agents():
    assert not coder_agent.sub_agents


def test_coder_agent_output_key_removed():
    assert coder_agent.output_key is None


def test_tool_call_log_includes_agent_and_session(tmp_path):
    repo = gh.init_repo(tmp_path)
    tools_coder.read_repo_file_impl(
        "docs/REQUIREMENTS.md",
        change_id=CHANGE_ID,
        repo=repo,
        agent="CoderAgent",
        session_id="session-123",
    )
    log_path = repo / "runs" / CHANGE_ID / artifacts.TOOL_CALL_LOG
    lines = log_path.read_text(encoding="utf-8").strip().splitlines()
    entry = json.loads(lines[-1])
    assert entry["agent"] == "CoderAgent"
    assert entry["session_id"] == "session-123"
    assert entry["tool"] == "read_repo_file"


def test_skill_trigger_and_execution_cases_meet_minimums():
    triggers = json.loads((SKILL_DIR / "evals" / "trigger_cases.json").read_text())
    assert len(triggers["positive"]) >= 3
    assert len(triggers["negative"]) >= 3

    execution = json.loads((SKILL_DIR / "evals" / "execution_cases.json").read_text())
    assert len(execution["cases"]) >= 3
    assert any("boundary" in case["id"] for case in execution["cases"])


def test_guards_check_scope_flags_outside_paths():
    result = guards.check_scope(["campusflow/x.py", "scripts/evil.py"])
    assert result.ok is False
    assert any("scripts/evil.py" in v for v in result.violations)


def test_guards_check_scope_warns_on_unplanned_files():
    result = guards.check_scope(["campusflow/x.py"], plan_paths=["campusflow/y.py"])
    assert result.ok is True
    assert result.warnings


def test_validate_coder_report_requires_disclaimer_line():
    broken = VALID_REPORT.replace("This report is NOT an approval.\n", "")
    result = validate_coder_report(broken)
    assert result.ok is False
    assert any("NOT an approval" in e for e in result.errors)
