from __future__ import annotations

import pytest
import json
import subprocess
from pathlib import Path

from factory_app import artifacts, tools_security
from factory_app.security_report_validation import validate_security_report


def _setup_run(
    repo: Path,
    change_id: str = "CR-001",
    *,
    verification_status: str = "PASS",
    base_commit: str | None = None,
) -> Path:
    run_dir = repo / "runs" / change_id
    run_dir.mkdir(parents=True, exist_ok=True)
    state: dict[str, object] = {
        "change_id": change_id,
        "status": "REVIEW_PENDING",
        "human_gates": {
            "requirements": "NOT_REQUIRED",
            "plan": "APPROVED",
            "review": "PENDING",
            "release": "PENDING",
        },
        "verification": verification_status,
    }
    if base_commit:
        state["base_commit"] = base_commit
    (run_dir / artifacts.FACTORY_STATE).write_text(
        json.dumps(state, indent=2), encoding="utf-8"
    )
    (run_dir / artifacts.CHANGE_REQUEST).write_text("# CR-001\n", encoding="utf-8")
    (run_dir / artifacts.IMPLEMENTATION_PLAN).write_text("# Plan\n", encoding="utf-8")
    (run_dir / artifacts.VERIFICATION).write_text(
        f"pytest output\nVERIFY_REPO: {verification_status}\n", encoding="utf-8"
    )
    return run_dir


def _valid_security_report(
    citation: str = "`campusflow/service.py:1`",
    *,
    extra_line: str = "",
) -> str:
    return (
        "# Security Report\n\n"
        "## Security Review Context\n"
        "Reviewed Gate 1 plan and diff.\n\n"
        "## Deterministic Scanner Outputs\n"
        "- Ruff SAST: 0 findings\n"
        "- Secrets / unsafe patterns: 0 findings\n"
        "- SCA: 0 findings\n\n"
        "## Findings\n"
        "### SF-01 - LOW\n"
        f"- Location: {citation}\n"
        "- Evidence: Minor hardening suggestion.\n"
        f"{extra_line}\n"
        "## Prompt-Injection & Permission Check\n"
        "No prompt-injection instructions found.\n\n"
        "## Summary\n"
        "HIGH count: 0\n"
        "MEDIUM count: 0\n"
        "LOW count: 1\n"
        "Human decision required: YES\n"
    )


def _init_git_repo(repo: Path) -> str:
    (repo / "campusflow").mkdir(parents=True, exist_ok=True)
    (repo / "campusflow" / "service.py").write_text("def ok() -> int:\n    return 1\n", "utf-8")
    (repo / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    for cmd in (
        ["git", "init"],
        ["git", "config", "user.email", "test@example.com"],
        ["git", "config", "user.name", "Factory Test"],
        ["git", "config", "commit.gpgsign", "false"],
        ["git", "add", "."],
        ["git", "commit", "-m", "initial"],
    ):
        subprocess.run(cmd, cwd=repo, check=True, capture_output=True, text=True)
    head = subprocess.run(
        ["git", "rev-parse", "HEAD"],
        cwd=repo,
        check=True,
        capture_output=True,
        text=True,
    )
    return head.stdout.strip()


def test_security_denies_secret_files_and_env(tmp_path: Path) -> None:
    _setup_run(tmp_path)
    (tmp_path / ".env").write_text("GEMINI_API_KEY=dummy\n", encoding="utf-8")
    (tmp_path / "docs").mkdir(exist_ok=True)
    (tmp_path / "docs" / "prod.pem").write_text("KEY\n", encoding="utf-8")
    (tmp_path / "docs" / "db_secret.txt").write_text("SECRET\n", encoding="utf-8")

    for forbidden in (".env", "docs/prod.pem", "docs/db_secret.txt"):
        res = tools_security.read_repo_file_impl(forbidden, change_id="CR-001", repo=tmp_path)
        assert res["denied"] is True
        assert res["error"] == "read_secrets_denied"

    listed = tools_security.list_repo_files_impl("docs", change_id="CR-001", repo=tmp_path)
    assert listed["ok"] is True
    assert listed["files"] == []


def test_security_denies_coder_and_reviewer_reports_but_allows_whitelist(
    tmp_path: Path,
) -> None:
    run_dir = _setup_run(tmp_path)
    (tmp_path / "pyproject.toml").write_text('[project]\nname = "demo"\n', encoding="utf-8")
    (run_dir / artifacts.CODER_REPORT).write_text("coder notes\n", encoding="utf-8")
    (run_dir / artifacts.TEST_ANALYSIS).write_text("test notes\n", encoding="utf-8")
    (run_dir / artifacts.REVIEW_REPORT).write_text("review notes\n", encoding="utf-8")
    (run_dir / artifacts.human_gate_decision_filename("plan")).write_text(
        "{}\n", encoding="utf-8"
    )

    for excluded in (
        f"runs/CR-001/{artifacts.CODER_REPORT}",
        f"runs/CR-001/{artifacts.TEST_ANALYSIS}",
        f"runs/CR-001/{artifacts.REVIEW_REPORT}",
        f"runs/CR-001/{artifacts.FACTORY_STATE}",
        f"runs/CR-001/{artifacts.human_gate_decision_filename('plan')}",
    ):
        res = tools_security.read_repo_file_impl(excluded, change_id="CR-001", repo=tmp_path)
        assert res["denied"] is True

    for allowed in (
        f"runs/CR-001/{artifacts.CHANGE_REQUEST}",
        f"runs/CR-001/{artifacts.VERIFICATION}",
        "pyproject.toml",
    ):
        res = tools_security.read_repo_file_impl(allowed, change_id="CR-001", repo=tmp_path)
        assert res["ok"] is True

    listed = tools_security.list_repo_files_impl("runs/CR-001", change_id="CR-001", repo=tmp_path)
    assert listed["ok"] is True
    assert f"runs/CR-001/{artifacts.CODER_REPORT}" not in listed["files"]
    assert f"runs/CR-001/{artifacts.REVIEW_REPORT}" not in listed["files"]
    assert f"runs/CR-001/{artifacts.CHANGE_REQUEST}" in listed["files"]

    other = tools_security.list_repo_files_impl("runs/CR-002", change_id="CR-001", repo=tmp_path)
    assert other["denied"] is True


def test_security_blocks_scanners_diff_and_write_without_verification_pass(
    tmp_path: Path,
) -> None:
    _setup_run(tmp_path, verification_status="FAIL")

    scan = tools_security.run_security_scanners_impl(
        change_id="CR-001", mode="review", repo=tmp_path
    )
    assert scan["denied"] is True
    assert scan["error"] == "verification_gate_failed"

    diff = tools_security.inspect_git_diff_impl(
        change_id="CR-001", mode="review", repo=tmp_path
    )
    assert diff["denied"] is True
    assert diff["error"] == "verification_gate_failed"

    written = tools_security.write_security_report_impl(
        _valid_security_report(), change_id="CR-001", mode="review", repo=tmp_path
    )
    assert written["denied"] is True
    assert written["error"] == "verification_gate_failed"


def test_security_scanners_detect_sast_secrets_unsafe_code_and_sca(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_run(tmp_path, verification_status="PASS")
    (tmp_path / "campusflow").mkdir(exist_ok=True)
    fake_secret = "hardcoded_" + "token_987654"
    (tmp_path / "campusflow" / "vuln.py").write_text(
        "import subprocess\n\n"
        f'password = "{fake_secret}"\n'
        "def run_cmd(cmd: str) -> object:\n"
        "    return subprocess.run(cmd, shell=True)\n"
        "def bad_eval(raw: str) -> object:\n"
        "    return eval(raw)\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        tools_security,
        "_run_semgrep_sast",
        lambda repo: {
            "ok": True,
            "tool": "semgrep",
            "findings": [{"rule": "campusflow-subprocess-shell-true", "file": "campusflow/vuln.py"}],
        },
    )
    monkeypatch.setattr(
        tools_security,
        "_run_pip_audit_sca",
        lambda repo, base: {
            "ok": True,
            "tool": "pip-audit",
            "dependency_files_changed": False,
            "findings": ["insecure plain HTTP dependency URL found in pyproject.toml"],
            "vulnerabilities": [],
        },
    )

    result = tools_security.run_security_scanners_impl(
        change_id="CR-001", mode="review", repo=tmp_path
    )
    assert result["ok"] is True
    assert result["summary"]["sast_count"] >= 1
    assert result["summary"]["semgrep_count"] == 1
    assert result["summary"]["secret_count"] >= 1
    assert result["summary"]["unsafe_code_count"] >= 2
    assert result["summary"]["sca_count"] == 1


def test_security_scanners_clean_code_returns_zero_findings(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_run(tmp_path, verification_status="PASS")
    (tmp_path / "campusflow").mkdir(exist_ok=True)
    (tmp_path / "campusflow" / "clean.py").write_text(
        "def add(a: int, b: int) -> int:\n    return a + b\n",
        encoding="utf-8",
    )
    monkeypatch.setattr(
        tools_security,
        "_run_semgrep_sast",
        lambda repo: {"ok": True, "tool": "semgrep", "findings": []},
    )
    monkeypatch.setattr(
        tools_security,
        "_run_pip_audit_sca",
        lambda repo, base: {
            "ok": True,
            "tool": "pip-audit",
            "dependency_files_changed": False,
            "findings": [],
            "vulnerabilities": [],
        },
    )

    result = tools_security.run_security_scanners_impl(
        change_id="CR-001", mode="review", repo=tmp_path
    )
    assert result["ok"] is True
    assert result["summary"] == {
        "sast_count": 0,
        "semgrep_count": 0,
        "secret_count": 0,
        "unsafe_code_count": 0,
        "sca_count": 0,
    }

def test_security_inspect_git_diff_uses_base_commit_and_blocks_outside_scope(
    tmp_path: Path,
) -> None:
    base_commit = _init_git_repo(tmp_path)
    _setup_run(tmp_path, verification_status="PASS", base_commit=base_commit)
    (tmp_path / "campusflow" / "service.py").write_text(
        "def ok() -> int:\n    return 2\n", encoding="utf-8"
    )

    ok_diff = tools_security.inspect_git_diff_impl(
        change_id="CR-001", mode="review", repo=tmp_path
    )
    assert ok_diff["ok"] is True
    assert "return 2" in ok_diff["diff"]

    denied = tools_security.inspect_git_diff_impl(
        change_id="CR-001", mode="review", path="factory_app/agents.py", repo=tmp_path
    )
    assert denied["denied"] is True
    assert denied["error"] == "diff path outside allowed scope"


def test_security_report_validation_rejects_verdicts_excluded_artifacts_and_bad_citations(
    tmp_path: Path,
) -> None:
    (tmp_path / "campusflow").mkdir(exist_ok=True)
    (tmp_path / "campusflow" / "service.py").write_text("x = 1\n", encoding="utf-8")

    verdict_bad = validate_security_report(
        _valid_security_report(extra_line="Checked approved plan."), repo=tmp_path
    )
    assert verdict_bad.ok is False
    assert any("APPROVED" in err for err in verdict_bad.errors)

    artifact_bad = validate_security_report(
        _valid_security_report(extra_line="Did not read 08-review-report."), repo=tmp_path
    )
    assert artifact_bad.ok is False
    assert any("08-review-report" in err for err in artifact_bad.errors)

    line_bad = validate_security_report(
        _valid_security_report(citation="`campusflow/service.py:99`"), repo=tmp_path
    )
    assert line_bad.ok is False
    assert any("out of range" in err for err in line_bad.errors)


def test_write_security_report_persists_valid_report_and_logs_tool_call(
    tmp_path: Path,
) -> None:
    run_dir = _setup_run(tmp_path, verification_status="PASS")
    (tmp_path / "campusflow").mkdir(exist_ok=True)
    (tmp_path / "campusflow" / "service.py").write_text("x = 1\n", encoding="utf-8")

    written = tools_security.write_security_report_impl(
        _valid_security_report(),
        change_id="CR-001",
        mode="review",
        repo=tmp_path,
        session_id="sec-session-1",
    )
    assert written["ok"] is True
    assert (run_dir / artifacts.SECURITY_REPORT).is_file()

    log_lines = (run_dir / artifacts.TOOL_CALL_LOG).read_text(encoding="utf-8").splitlines()
    last_entry = json.loads(log_lines[-1])
    assert last_entry["tool"] == "write_security_report"
    assert last_entry["ok"] is True
    assert last_entry["session_id"] == "sec-session-1"