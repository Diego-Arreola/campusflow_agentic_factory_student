from __future__ import annotations

import json
import subprocess
from pathlib import Path
from types import SimpleNamespace

import pytest

from factory_app import artifacts, tools_security
from factory_app.security_report_validation import (
    validate_security_report,
    validate_security_scan_results,
)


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
    status: str = "CLEAR",
    severity: str = "LOW",
    extra_line: str = "",
) -> str:
    return (
        f"SECURITY_STATUS: {status}\n\n"
        "# Security Report\n\n"
        "## Security Review Context\n"
        "Reviewed Gate 1 plan and diff.\n\n"
        "## Deterministic Scanner Outputs\n"
        "- Ruff SAST: 0 findings\n"
        "- Secrets / unsafe patterns: 0 findings\n"
        "- SCA: 0 findings\n\n"
        "## Findings\n"
        f"### SF-01 - {severity}\n"
        f"- Location: {citation}\n"
        "- Evidence: Minor hardening suggestion.\n"
        f"{extra_line}\n"
        "## Prompt-Injection & Permission Check\n"
        "No prompt-injection instructions found.\n\n"
        "## Summary\n"
        f"HIGH count: {int(severity == 'HIGH')}\n"
        f"MEDIUM count: {int(severity == 'MEDIUM')}\n"
        f"LOW count: {int(severity == 'LOW')}\n"
        "Human decision required: YES\n"
    )


def _security_scan_results(
    *,
    change_id: str = "CR-001",
    mode: str = "review",
    findings: list[dict] | None = None,
    errors: list[str] | None = None,
) -> dict:
    findings = findings or []
    errors = errors or []
    blocking_ids = [item["finding_id"] for item in findings if item["blocking"]]
    execution_ok = not errors
    return {
        "change_id": change_id,
        "mode": mode,
        "status": "CLEAR" if execution_ok and not blocking_ids else "BLOCKED",
        "execution_ok": execution_ok,
        "findings": findings,
        "blocking_finding_ids": blocking_ids,
        "errors": errors,
    }


def _write_security_scan_results(
    repo: Path,
    *,
    mode: str = "review",
    findings: list[dict] | None = None,
    errors: list[str] | None = None,
) -> dict:
    results = _security_scan_results(mode=mode, findings=findings, errors=errors)
    path = repo / "runs" / "CR-001" / artifacts.SECURITY_SCAN_RESULTS
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(results), encoding="utf-8")
    return results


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

    source_read = tools_security.read_repo_file_impl(
        "campusflow/service.py", change_id="CR-001", repo=tmp_path
    )
    assert source_read["denied"] is True
    assert source_read["error"] == "verification_gate_failed; source access denied"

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
            "findings": [
                {
                    "rule": "campusflow-subprocess-shell-true",
                    "file": "campusflow/vuln.py",
                }
            ],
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
        "status": "CLEAR",
        "error_count": 0,
    }


def test_scanner_failures_persist_blocked_and_sanitized_evidence(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    _setup_run(tmp_path, verification_status="PASS")
    (tmp_path / "campusflow").mkdir(exist_ok=True)
    _write_security_scan_results(tmp_path)
    monkeypatch.setattr(
        tools_security,
        "_run_ruff_sast",
        lambda repo: {
            "ok": False,
            "error": 'password = "sentinelSecretValue"',
            "findings": [],
        },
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
            "findings": [],
            "vulnerabilities": [],
        },
    )
    monkeypatch.setattr(
        tools_security,
        "_scan_secrets_and_unsafe_code",
        lambda repo: {
            "ok": True,
            "secret_findings": [],
            "unsafe_code_findings": [],
        },
    )

    result = tools_security.run_security_scanners_impl(
        change_id="CR-001", mode="review", repo=tmp_path
    )
    saved = (tmp_path / "runs" / "CR-001" / artifacts.SECURITY_SCAN_RESULTS).read_text(
        encoding="utf-8"
    )

    assert result["execution_ok"] is False
    assert result["status"] == "BLOCKED"
    assert "ruff_sast:[REDACTED]" in result["errors"]
    assert "sentinelSecretValue" not in saved
    assert validate_security_scan_results(json.loads(saved)).ok is True


def test_semgrep_uses_pinned_uvx_without_wsl(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    (tmp_path / "pyproject.toml").write_text(
        '[tool.campusflow.security]\nsemgrep-version = "1.187.0"\n',
        encoding="utf-8",
    )
    rules = tmp_path / tools_security.SEMGREP_RULES_REL
    rules.parent.mkdir(parents=True)
    rules.write_text("rules: []\n", encoding="utf-8")
    (tmp_path / "campusflow").mkdir()
    captured: dict[str, object] = {}
    monkeypatch.setattr(
        tools_security.shutil,
        "which",
        lambda name: "uvx.exe" if name == "uvx" else None,
    )

    def fake_run(command: list[str], **kwargs: object) -> SimpleNamespace:
        captured["command"] = command
        captured["kwargs"] = kwargs
        return SimpleNamespace(returncode=0, stdout='{"results":[]}', stderr="")

    monkeypatch.setattr(tools_security.subprocess, "run", fake_run)

    result = tools_security._run_semgrep_sast(tmp_path)

    assert result["ok"] is True
    command = captured["command"]
    assert isinstance(command, list)
    assert command[:7] == [
        "uvx.exe",
        "--python",
        "3.11",
        "--from",
        "semgrep==1.187.0",
        "semgrep",
        "scan",
    ]
    assert "wsl" not in command


def test_osv_severity_is_normalized_and_critical_maps_to_high() -> None:
    label_record = {
        "affected": [{"database_specific": {"severity": "CRITICAL"}}],
    }
    vector_record = {
        "severity": [
            {
                "type": "CVSS_V3",
                "score": "CVSS:3.1/AV:N/AC:L/PR:N/UI:N/S:U/C:H/I:H/A:H",
            }
        ],
    }

    assert tools_security._severity_from_osv(label_record) == (
        "HIGH",
        "OSV database_specific.severity",
        None,
    )
    severity, source, score = tools_security._severity_from_osv(vector_record)
    assert severity == "HIGH"
    assert source == "OSV CVSS_V3"
    assert score == 9.8


def test_pip_audit_enriches_vulnerabilities_and_fails_closed_without_severity(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    audit_json = json.dumps(
        {
            "dependencies": [
                {
                    "name": "demo-package",
                    "version": "1.0",
                    "vulns": [{"id": "CVE-2025-0001", "fix_versions": ["1.1"]}],
                }
            ]
        }
    )
    monkeypatch.setattr(
        tools_security.subprocess,
        "run",
        lambda *args, **kwargs: SimpleNamespace(
            returncode=1, stdout=audit_json, stderr=""
        ),
    )

    class FakeResponse:
        def __init__(self, payload: dict) -> None:
            self.payload = payload

        def __enter__(self) -> "FakeResponse":
            return self

        def __exit__(self, *args: object) -> None:
            return None

        def read(self) -> bytes:
            return json.dumps(self.payload).encode("utf-8")

    monkeypatch.setattr(
        tools_security,
        "urlopen",
        lambda *args, **kwargs: FakeResponse(
            {"database_specific": {"severity": "CRITICAL"}}
        ),
    )
    enriched = tools_security._run_pip_audit_sca(tmp_path, None)
    assert enriched["ok"] is True
    assert enriched["vulnerabilities"][0]["severity"] == "HIGH"
    assert enriched["vulnerabilities"][0]["severity_source"] == (
        "OSV database_specific.severity"
    )

    monkeypatch.setattr(
        tools_security,
        "urlopen",
        lambda *args, **kwargs: FakeResponse({"id": "CVE-2025-0001"}),
    )
    unenriched = tools_security._run_pip_audit_sca(tmp_path, None)
    assert unenriched["ok"] is False
    assert unenriched["vulnerabilities"][0]["severity"] is None
    assert unenriched["errors"] == ["OSV severity evidence unavailable"]


def test_security_inspect_git_diff_uses_base_commit_and_blocks_outside_scope(
    tmp_path: Path,
) -> None:
    base_commit = _init_git_repo(tmp_path)
    _setup_run(tmp_path, verification_status="PASS", base_commit=base_commit)
    _write_security_scan_results(tmp_path)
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

    duplicate_count = validate_security_report(
        _valid_security_report() + "LOW count: 99\n", repo=tmp_path
    )
    assert duplicate_count.ok is False
    assert any("duplicate summary count for LOW" in err for err in duplicate_count.errors)

    secret_bad = validate_security_report(
        _valid_security_report(extra_line='password = "sentinelSecretValue"'),
        repo=tmp_path,
    )
    assert secret_bad.ok is False
    assert any("secret material" in error for error in secret_bad.errors)
    assert all("sentinelSecretValue" not in error for error in secret_bad.errors)


def test_write_security_report_persists_valid_report_and_logs_tool_call(
    tmp_path: Path,
) -> None:
    run_dir = _setup_run(tmp_path, verification_status="PASS")
    _write_security_scan_results(tmp_path)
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


def test_security_report_must_include_scan_findings_and_errors() -> None:
    scan_results = _security_scan_results(
        findings=[
            {
                "finding_id": "SEC-123ABC",
                "scanner": "Semgrep",
                "rule": "campusflow-subprocess-shell-true",
                "severity": "HIGH",
                "blocking": True,
            }
        ],
        errors=["pip_audit:insufficient_severity_evidence:CVE-2025-0001"],
    )
    omitted = validate_security_report(
        _valid_security_report(status="BLOCKED"),
        scan_results=scan_results,
    )
    included = validate_security_report(
        _valid_security_report(
            status="BLOCKED",
            severity="HIGH",
            extra_line=(
                "SEC-123ABC campusflow-subprocess-shell-true "
                "pip_audit:insufficient_severity_evidence:CVE-2025-0001"
            ),
        ),
        scan_results=scan_results,
    )
    downgraded = validate_security_report(
        _valid_security_report(
            status="BLOCKED",
            extra_line=(
                "SEC-123ABC campusflow-subprocess-shell-true "
                "pip_audit:insufficient_severity_evidence:CVE-2025-0001"
            ),
        ),
        scan_results=scan_results,
    )
    assert omitted.ok is False
    assert any("SEC-123ABC" in error for error in omitted.errors)
    assert any("scanner error" in error for error in omitted.errors)
    assert included.ok is True
    assert any("downgrades scanner finding" in error for error in downgraded.errors)


def test_scan_results_reject_unsupported_severity_and_status_mismatch() -> None:
    unsupported = _security_scan_results(
        findings=[
            {
                "finding_id": "SEC-123ABC",
                "scanner": "pip-audit",
                "rule": "dependency_vulnerability",
                "severity": "CRITICAL",
                "blocking": True,
            }
        ]
    )
    mismatch = _security_scan_results()
    mismatch["status"] = "BLOCKED"

    assert validate_security_scan_results(unsupported).ok is False
    assert validate_security_scan_results(mismatch).ok is False


def test_secret_finding_blocks_source_read_after_scanning(tmp_path: Path) -> None:
    _setup_run(tmp_path, verification_status="PASS")
    (tmp_path / "campusflow").mkdir()
    (tmp_path / "campusflow" / "service.py").write_text("password = 'secret'\n", encoding="utf-8")
    _write_security_scan_results(
        tmp_path,
        findings=[
            {
                "finding_id": "SEC-SECRET",
                "scanner": "Secret scan",
                "rule": "hardcoded_secret_assignment",
                "severity": "HIGH",
                "file": "campusflow/service.py",
                "line": 1,
                "blocking": True,
            }
        ],
    )

    result = tools_security.read_repo_file_impl(
        "campusflow/service.py", change_id="CR-001", repo=tmp_path
    )

    assert result["denied"] is True
    assert result["error"] == "secret_scan_finding_present; source access denied"


def test_source_access_requires_scan_for_current_mode(tmp_path: Path) -> None:
    run_dir = _setup_run(tmp_path, verification_status="PASS")
    (run_dir / artifacts.RE_VERIFICATION).write_text(
        "pytest output\nVERIFY_REPO: PASS\n", encoding="utf-8"
    )
    (tmp_path / "campusflow").mkdir()
    (tmp_path / "campusflow" / "service.py").write_text("value = 1\n", encoding="utf-8")
    _write_security_scan_results(tmp_path, mode="review")

    result = tools_security.read_repo_file_impl(
        "campusflow/service.py",
        change_id="CR-001",
        mode="re_review",
        repo=tmp_path,
    )

    assert result["denied"] is True
    assert result["error"] == "run_security_scanners_for_current_mode_before_source_access"