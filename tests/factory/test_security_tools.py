from __future__ import annotations

import json
from pathlib import Path
from unittest.mock import Mock

import _reviewer_git_helpers as gh

from factory_app import artifacts, tools_security
from factory_app.agents import SECURITY_TOOLS, security_agent
from factory_app.security_report_validation import validate_security_report

CHANGE_ID = gh.DEFAULT_CHANGE_ID


def _security_report(status: str, *finding_ids: str, errors: tuple[str, ...] = ()) -> str:
    lines = [
        f"SECURITY_STATUS: {status}",
        "",
        "## Security Assessment",
        "Assessment.",
        "",
        "## Scanner Results",
        "Semgrep, pip-audit and Gitleaks completed.",
        "",
        "## Findings",
        *(finding_ids or ("None.",)),
        "",
        "## Human Decisions",
        "No blocking finding was waived.",
        "",
        "## Limitations",
        *(errors or ("None.",)),
        "",
        "Human decision required: YES",
    ]
    return "\n".join(lines) + "\n"


def test_semgrep_error_is_high_and_scanner_output_is_sanitized() -> None:
    secret_marker = "SOURCE_SNIPPET_MUST_NOT_LEAK"
    findings = tools_security._sanitize_semgrep({
        "results": [
            {
                "check_id": "python.lang.security.audit.eval-detected",
                "path": "campusflow/service.py",
                "start": {"line": 12},
                "extra": {
                    "severity": "ERROR",
                    "lines": secret_marker,
                    "message": secret_marker,
                },
            }
        ]
    })

    assert findings[0]["severity"] == "HIGH"
    assert findings[0]["classification"] == "MUST FIX"
    assert findings[0]["blocking"] is True
    assert secret_marker not in json.dumps(findings)


def test_pip_audit_unknown_severity_blocks_and_keeps_only_safe_fields(
    monkeypatch,
) -> None:
    monkeypatch.setattr(
        tools_security, "_osv_severity", Mock(return_value="UNKNOWN")
    )
    findings, errors = tools_security._sanitize_pip_audit({
        "dependencies": [
            {
                "name": "sample-package",
                "version": "1.2.3",
                "vulns": [
                    {
                        "id": "PYSEC-2026-1",
                        "description": "Description is not included in the report.",
                        "fix_versions": ["1.2.4"],
                    }
                ],
            }
        ]
    })

    assert not errors
    assert findings[0]["severity"] == "UNKNOWN"
    assert findings[0]["blocking"] is True
    assert "description" not in findings[0]


def test_gitleaks_sanitizer_never_returns_secret_material() -> None:
    raw_secret = "this-is-a-dummy-secret-value"
    findings = tools_security._sanitize_gitleaks([
        {
            "RuleID": "generic-api-key",
            "File": "campusflow/settings.py",
            "StartLine": 9,
            "Fingerprint": "base:path:rule:9",
            "Secret": raw_secret,
            "Match": raw_secret,
        }
    ])

    assert findings[0]["blocking"] is True
    assert findings[0]["path"] == "campusflow/settings.py"
    assert raw_secret not in json.dumps(findings)


def test_run_security_scanners_persists_blocking_results_without_raw_output(
    tmp_path: Path, monkeypatch
) -> None:
    repo, base_commit = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID, base_commit=base_commit)
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=True)
    monkeypatch.setattr(tools_security.shutil, "which", lambda command: command)
    monkeypatch.setattr(
        tools_security,
        "_run_json_command",
        Mock(return_value=(
            {
                "results": [
                    {
                        "check_id": "python.security.test",
                        "path": "campusflow/sample_service.py",
                        "start": {"line": 4},
                        "extra": {"severity": "ERROR", "lines": "not persisted"},
                    }
                ]
            },
            None,
        )),
    )
    monkeypatch.setattr(
        tools_security, "_run_pip_audit", Mock(return_value=([], []))
    )
    monkeypatch.setattr(
        tools_security, "_run_gitleaks", Mock(return_value=([], []))
    )

    result = tools_security.run_security_scanners_impl(
        change_id=CHANGE_ID,
        repo=repo,
    )
    scan_path = repo / "runs" / CHANGE_ID / artifacts.SECURITY_SCAN_RESULTS
    saved = json.loads(scan_path.read_text(encoding="utf-8"))

    assert result["ok"] is True
    assert result["status"] == "BLOCKED"
    assert saved["blocking_finding_ids"] == [saved["findings"][0]["finding_id"]]
    assert "not persisted" not in scan_path.read_text(encoding="utf-8")


def test_scanner_unavailable_is_fail_closed(tmp_path: Path, monkeypatch) -> None:
    repo, base_commit = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID, base_commit=base_commit)
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=True)
    monkeypatch.setattr(
        tools_security.shutil, "which", Mock(return_value=None)
    )
    monkeypatch.setattr(
        tools_security,
        "_run_pip_audit",
        Mock(return_value=([], ["pip_audit_unavailable"])),
    )
    monkeypatch.setattr(
        tools_security,
        "_run_gitleaks",
        Mock(return_value=([], ["gitleaks_unavailable"])),
    )

    result = tools_security.run_security_scanners_impl(change_id=CHANGE_ID, repo=repo)
    saved = json.loads(
        (repo / "runs" / CHANGE_ID / artifacts.SECURITY_SCAN_RESULTS).read_text(
            encoding="utf-8"
        )
    )

    assert result["ok"] is False
    assert result["status"] == "BLOCKED"
    assert "uv_unavailable_for_semgrep" in saved["errors"]
    assert saved["gitleaks_completed"] is False


def test_source_access_requires_a_completed_clean_secret_scan(tmp_path: Path) -> None:
    repo, _ = gh.init_repo(tmp_path)
    scan_path = repo / "runs" / CHANGE_ID / artifacts.SECURITY_SCAN_RESULTS

    assert (
        tools_security._secret_scan_access_error(repo, CHANGE_ID)
        == "run_security_scanners_before_reading_source"
    )

    scan_path.parent.mkdir(parents=True)
    results = {
        "status": "BLOCKED",
        "execution_ok": False,
        "gitleaks_completed": False,
        "findings": [],
        "blocking_finding_ids": [],
        "errors": ["gitleaks_unavailable"],
    }
    scan_path.write_text(json.dumps(results), encoding="utf-8")
    assert (
        tools_security._secret_scan_access_error(repo, CHANGE_ID)
        == "secret_scan_unavailable_source_access_blocked"
    )

    results.update(
        status="CLEAR",
        execution_ok=True,
        gitleaks_completed=True,
        errors=[],
    )
    scan_path.write_text(json.dumps(results), encoding="utf-8")
    assert tools_security._secret_scan_access_error(repo, CHANGE_ID) is None

    results.update(
        status="BLOCKED",
        findings=[
            {
                "scanner": "Gitleaks",
                "finding_id": "SEC-SECRET-abc",
                "blocking": True,
            }
        ],
        blocking_finding_ids=["SEC-SECRET-abc"],
    )
    scan_path.write_text(json.dumps(results), encoding="utf-8")
    assert (
        tools_security._secret_scan_access_error(repo, CHANGE_ID)
        == "secret_finding_detected_source_access_blocked"
    )

    results["status"] = "CLEAR"
    scan_path.write_text(json.dumps(results), encoding="utf-8")
    assert (
        tools_security._secret_scan_access_error(repo, CHANGE_ID)
        == "security_scan_results_invalid"
    )


def test_security_agent_reads_only_sanitized_scan_results(
    tmp_path: Path, monkeypatch
) -> None:
    repo, _ = gh.init_repo(tmp_path)
    monkeypatch.setattr(tools_security, "REPO_ROOT", repo)
    raw_secret = "not-for-use-secret-material"
    scan_results = {
        "status": "BLOCKED",
        "execution_ok": True,
        "gitleaks_completed": True,
        "findings": [
            {
                "finding_id": "SEC-SECRET-abc",
                "scanner": "Gitleaks",
                "rule": "generic-api-key",
                "severity": "HIGH",
                "classification": "MUST FIX",
                "path": "campusflow/settings.py",
                "line": 9,
                "blocking": True,
                "secret": raw_secret,
            }
        ],
        "blocking_finding_ids": ["SEC-SECRET-abc"],
        "errors": [],
    }
    scan_path = repo / "runs" / CHANGE_ID / artifacts.SECURITY_SCAN_RESULTS
    scan_path.parent.mkdir(parents=True)
    scan_path.write_text(json.dumps(scan_results), encoding="utf-8")
    tool_context = Mock()
    tool_context.state = {"change_id": CHANGE_ID}
    tool_context.agent_name = "SecurityAgent"
    tool_context.session.id = "security-session"

    result = tools_security.read_repo_file(
        f"runs/{CHANGE_ID}/{artifacts.SECURITY_SCAN_RESULTS}",
        tool_context,
    )
    log_path = repo / "runs" / CHANGE_ID / artifacts.TOOL_CALL_LOG

    assert result["ok"] is True
    assert raw_secret not in result["content"]
    assert "SEC-SECRET-abc" in result["content"]
    assert log_path.is_file()
    assert raw_secret not in log_path.read_text(encoding="utf-8")


def test_security_report_must_match_deterministic_scan_status_and_findings() -> None:
    scan_results = {
        "status": "BLOCKED",
        "findings": [{"finding_id": "SEC-SAST-deadbeef01"}],
        "errors": [],
    }

    valid = validate_security_report(
        _security_report("BLOCKED", "SEC-SAST-deadbeef01"),
        scan_results,
    )
    omitted = validate_security_report(
        _security_report("CLEAR"),
        scan_results,
    )

    assert valid.ok is True
    assert omitted.ok is False


def test_write_security_report_requires_scan_evidence(tmp_path: Path) -> None:
    repo, base_commit = gh.init_repo(tmp_path)
    gh.write_state(repo, CHANGE_ID, base_commit=base_commit)
    gh.write_verification(repo, CHANGE_ID, artifacts.VERIFICATION, passed=True)

    result = tools_security.write_security_report_impl(
        _security_report("CLEAR"),
        change_id=CHANGE_ID,
        repo=repo,
    )

    assert result["ok"] is False
    assert result["error"] == "missing_security_scan_results"


def test_security_tools_match_contract_and_agent_has_no_output_key() -> None:
    import yaml

    root = Path(__file__).resolve().parents[2]
    contract = yaml.safe_load(
        (root / "factory_app" / "contracts" / "security.yaml").read_text(encoding="utf-8")
    )
    names = {
        getattr(tool, "__name__", None) or getattr(tool, "name", None)
        for tool in SECURITY_TOOLS
    }

    assert names == set(contract["allowed_tools"])
    assert set(contract["denied_tools"]).isdisjoint(names)
    assert security_agent.output_key is None
