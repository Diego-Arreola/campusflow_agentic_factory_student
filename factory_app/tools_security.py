"""Role-scoped tools and deterministic scanners for the Security Agent."""

from __future__ import annotations

import hashlib
import json
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from google.adk.tools.tool_context import ToolContext

from . import artifacts
from .security_report_validation import (
    validate_security_report,
    validate_security_scan_results,
)
from .tools_common import REPO_ROOT
from .tools_common import deny as _deny
from .tools_common import log_tool_call as _log
from .tools_common import validate_change_id as _validate_change_id
from .tools_reviewer import _verification_gate_error
from .tools_reviewer import inspect_git_diff_impl as _reviewer_inspect_git_diff_impl
from .tools_reviewer import list_repo_files_impl as _reviewer_list_repo_files_impl
from .tools_reviewer import read_repo_file_impl as _reviewer_read_repo_file_impl
from .tools_reviewer import search_repo_impl as _reviewer_search_repo_impl

MAX_FINDINGS = 500
SCANNER_TIMEOUT_SECONDS = 180
OSV_TIMEOUT_SECONDS = 10
HUMAN_DECISIONS = frozenset({"ACCEPTED", "MODIFIED", "REJECTED", "DEFERRED"})


def _finding_id(scanner: str, identity: str) -> str:
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:10]
    return f"SEC-{scanner.upper()}-{digest}"


def _human_decisions(repo: Path, change_id: str) -> dict[str, str]:
    path = repo / "runs" / change_id / artifacts.HUMAN_REVIEW_DECISIONS
    if not path.is_file():
        return {}
    decisions: dict[str, str] = {}
    for line in path.read_text(encoding="utf-8").splitlines():
        parts = line.strip().split(":", maxsplit=1)
        if len(parts) != 2:
            continue
        finding_id, decision = (part.strip() for part in parts)
        if finding_id.startswith("SEC-") and decision.upper() in HUMAN_DECISIONS:
            decisions[finding_id] = decision.upper()
    return decisions


def _severity_label(value: object) -> str:
    if not isinstance(value, str):
        return "UNKNOWN"
    normalized = value.strip().upper()
    aliases = {
        "CRITICAL": "CRITICAL",
        "HIGH": "HIGH",
        "MODERATE": "MEDIUM",
        "MEDIUM": "MEDIUM",
        "LOW": "LOW",
        "INFO": "LOW",
    }
    if normalized in aliases:
        return aliases[normalized]
    try:
        score = float(normalized)
    except ValueError:
        return "UNKNOWN"
    if score >= 9.0:
        return "CRITICAL"
    if score >= 7.0:
        return "HIGH"
    if score >= 4.0:
        return "MEDIUM"
    return "LOW"


def _osv_severity(vulnerability_id: str) -> str:
    url = f"https://api.osv.dev/v1/vulns/{quote(vulnerability_id, safe='')}"
    request = Request(url, headers={"Accept": "application/json"})
    with urlopen(request, timeout=OSV_TIMEOUT_SECONDS) as response:
        data = json.loads(response.read().decode("utf-8"))

    candidates: list[object] = [
        data.get("database_specific", {}).get("severity"),
    ]
    for affected in data.get("affected", []):
        if affected.get("package", {}).get("ecosystem") == "PyPI":
            candidates.append(affected.get("ecosystem_specific", {}).get("severity"))
    for severity in data.get("severity", []):
        candidates.append(severity.get("score"))

    labels = [_severity_label(value) for value in candidates]
    known = [label for label in labels if label != "UNKNOWN"]
    if not known:
        return "UNKNOWN"
    order = {"LOW": 1, "MEDIUM": 2, "HIGH": 3, "CRITICAL": 4}
    return max(known, key=order.__getitem__)


def _sanitize_semgrep(data: dict) -> list[dict]:
    results = data.get("results")
    if not isinstance(results, list):
        raise ValueError("Semgrep JSON has no results list")
    findings: list[dict] = []
    for result in results[:MAX_FINDINGS]:
        extra = result.get("extra") or {}
        raw_severity = str(extra.get("severity", "UNKNOWN")).upper()
        severity = {
            "ERROR": "HIGH",
            "WARNING": "MEDIUM",
            "INFO": "LOW",
        }.get(raw_severity, _severity_label(raw_severity))
        path = str(result.get("path", "")).replace("\\", "/")
        line = result.get("start", {}).get("line")
        rule = str(result.get("check_id", "unknown-rule"))
        findings.append({
            "finding_id": _finding_id("SAST", f"{rule}:{path}:{line}"),
            "scanner": "Semgrep",
            "rule": rule,
            "severity": severity,
            "classification": (
                "MUST FIX"
                if severity in {"HIGH", "CRITICAL", "UNKNOWN"}
                else "SHOULD FIX"
            ),
            "path": path,
            "line": line,
            "blocking": severity in {"HIGH", "CRITICAL", "UNKNOWN"},
        })
    return findings


def _sanitize_pip_audit(
    data: dict,
) -> tuple[list[dict], list[str]]:
    dependencies = data.get("dependencies")
    if not isinstance(dependencies, list):
        raise ValueError("pip-audit JSON has no dependencies list")

    findings: list[dict] = []
    errors: list[str] = []
    for dependency in dependencies:
        vulns = dependency.get("vulns", [])
        if not isinstance(vulns, list):
            raise ValueError("pip-audit dependency has malformed vulnerabilities")
        for vulnerability in vulns:
            vulnerability_id = str(vulnerability.get("id", "unknown-id"))
            package = str(dependency.get("name", "unknown-package"))
            version = str(dependency.get("version", "unknown-version"))
            try:
                severity = _osv_severity(vulnerability_id)
            except (HTTPError, URLError, TimeoutError, OSError, json.JSONDecodeError):
                severity = "UNKNOWN"
                errors.append(f"severity_lookup_failed:{vulnerability_id}")

            blocking = severity in {"CRITICAL", "HIGH", "UNKNOWN"}
            findings.append({
                "finding_id": _finding_id(
                    "SCA", f"{vulnerability_id}:{package}:{version}"
                ),
                "scanner": "pip-audit",
                "vulnerability_id": vulnerability_id,
                "package": package,
                "version": version,
                "fix_versions": [
                    str(item) for item in vulnerability.get("fix_versions", [])
                ],
                "severity": severity,
                "classification": (
                    "MUST FIX" if blocking else "SHOULD FIX"
                ),
                "blocking": blocking,
            })
            if len(findings) >= MAX_FINDINGS:
                errors.append("pip_audit_findings_truncated")
                return findings, errors
    return findings, errors


def _sanitize_gitleaks(data: object) -> list[dict]:
    if not isinstance(data, list):
        raise ValueError("Gitleaks JSON must be a findings list")
    findings: list[dict] = []
    for result in data[:MAX_FINDINGS]:
        path = str(result.get("File", "")).replace("\\", "/")
        line = result.get("StartLine")
        rule = str(result.get("RuleID", "unknown-rule"))
        fingerprint = str(result.get("Fingerprint", ""))
        identity = fingerprint or f"{rule}:{path}:{line}"
        findings.append({
            "finding_id": _finding_id("SECRET", identity),
            "scanner": "Gitleaks",
            "rule": rule,
            "severity": "HIGH",
            "classification": "MUST FIX",
            "path": path,
            "line": line,
            "blocking": True,
        })
    return findings


def _run_json_command(
    command: list[str],
    *,
    cwd: Path,
    accepted_exit_codes: frozenset[int] = frozenset({0}),
) -> tuple[dict | list | None, str | None]:
    try:
        completed = subprocess.run(
            command,
            cwd=cwd,
            text=True,
            encoding="utf-8",
            errors="replace",
            capture_output=True,
            timeout=SCANNER_TIMEOUT_SECONDS,
            check=False,
        )
    except FileNotFoundError:
        return None, "scanner_unavailable"
    except subprocess.TimeoutExpired:
        return None, "scanner_timeout"
    except OSError:
        return None, "scanner_execution_failed"

    try:
        output = json.loads(completed.stdout)
    except json.JSONDecodeError:
        return None, "scanner_invalid_json"
    if completed.returncode not in accepted_exit_codes:
        return None, "scanner_execution_failed"
    if not isinstance(output, (dict, list)):
        return None, "scanner_invalid_json"
    return output, None


def _run_pip_audit(repo: Path) -> tuple[list[dict], list[str]]:
    uv = shutil.which("uv")
    if not uv:
        return [], ["uv_unavailable_for_locked_export"]
    with tempfile.TemporaryDirectory(prefix="campusflow-audit-") as temp_dir:
        requirements_path = Path(temp_dir) / "locked-requirements.txt"
        try:
            exported = subprocess.run(
                [
                    uv,
                    "export",
                    "--locked",
                    "--format",
                    "requirements.txt",
                    "--all-groups",
                    "--all-extras",
                    "--no-emit-project",
                    "--no-annotate",
                    "--no-header",
                ],
                cwd=repo,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=SCANNER_TIMEOUT_SECONDS,
                check=False,
            )
        except FileNotFoundError:
            return [], ["uv_unavailable_for_locked_export"]
        except subprocess.TimeoutExpired:
            return [], ["locked_dependency_export_timeout"]
        except OSError:
            return [], ["locked_dependency_export_failed"]
        if exported.returncode != 0:
            return [], ["locked_dependency_export_failed"]
        try:
            requirements_path.write_text(exported.stdout, encoding="utf-8")
        except OSError:
            return [], ["locked_requirements_write_failed"]
        output, error = _run_json_command(
            [
                sys.executable,
                "-m",
                "pip_audit",
                "--requirement",
                str(requirements_path),
                "--format",
                "json",
                "--vulnerability-service",
                "osv",
                "--strict",
                "--desc",
                "off",
            ],
            cwd=repo,
            accepted_exit_codes=frozenset({0, 1}),
        )
    if error:
        return [], [f"pip_audit_{error}"]
    try:
        findings, errors = _sanitize_pip_audit(output)
    except (AttributeError, TypeError, ValueError):
        return [], ["pip_audit_invalid_output"]
    return findings, errors


def _run_gitleaks(repo: Path) -> tuple[list[dict], list[str]]:
    executable = shutil.which("gitleaks")
    if not executable:
        return [], ["gitleaks_unavailable"]
    with tempfile.TemporaryDirectory(prefix="campusflow-gitleaks-") as temp_dir:
        report_path = Path(temp_dir) / "report.json"
        try:
            completed = subprocess.run(
                [
                    executable,
                    "dir",
                    "--no-banner",
                    "--redact",
                    "--report-format",
                    "json",
                    "--report-path",
                    str(report_path),
                    str(repo),
                ],
                cwd=repo,
                text=True,
                encoding="utf-8",
                errors="replace",
                capture_output=True,
                timeout=SCANNER_TIMEOUT_SECONDS,
                check=False,
            )
        except FileNotFoundError:
            return [], ["gitleaks_unavailable"]
        except subprocess.TimeoutExpired:
            return [], ["gitleaks_timeout"]
        except OSError:
            return [], ["gitleaks_execution_failed"]

        if completed.returncode not in {0, 1}:
            return [], ["gitleaks_execution_failed"]
        if not report_path.is_file():
            return [], ["gitleaks_report_missing"]
        try:
            data = json.loads(report_path.read_text(encoding="utf-8"))
            return _sanitize_gitleaks(data), []
        except (json.JSONDecodeError, AttributeError, TypeError, ValueError):
            return [], ["gitleaks_invalid_report"]


def _scan_result_path(repo: Path, change_id: str) -> Path:
    return repo / "runs" / change_id / artifacts.SECURITY_SCAN_RESULTS


def _load_scan_results(repo: Path, change_id: str) -> tuple[dict | None, str | None]:
    if _validate_change_id(change_id):
        return None, "invalid_change_id"
    path = _scan_result_path(repo, change_id)
    if not path.is_file():
        return None, "missing_security_scan_results"
    try:
        results = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None, "security_scan_results_invalid"
    if not validate_security_scan_results(results).ok:
        return None, "security_scan_results_invalid"
    return results, None


def _secret_scan_access_error(repo: Path, change_id: str) -> str | None:
    results, error = _load_scan_results(repo, change_id)
    if error:
        if error == "missing_security_scan_results":
            return "run_security_scanners_before_reading_source"
        return error
    if not results["gitleaks_completed"]:
        return "secret_scan_unavailable_source_access_blocked"
    if any(error.startswith("gitleaks_") for error in results.get("errors", [])):
        return "secret_scan_unavailable_source_access_blocked"
    if any(finding.get("scanner") == "Gitleaks" for finding in results["findings"]):
        return "secret_finding_detected_source_access_blocked"
    return None


def run_security_scanners_impl(
    *,
    change_id: str,
    repo: Path = REPO_ROOT,
    agent: str = "security",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("run_security_scanners", repo, change_id, error, agent, session_id)
    gate_error = _verification_gate_error(repo, change_id, "review")
    if gate_error:
        return _deny(
            "run_security_scanners", repo, change_id, gate_error, agent, session_id
        )

    findings: list[dict] = []
    errors: list[str] = []

    uv = shutil.which("uv")
    if not uv:
        errors.append("uv_unavailable_for_semgrep")
    else:
        output, scan_error = _run_json_command(
            [
                uv,
                "tool",
                "run",
                "--from",
                "semgrep",
                "semgrep",
                "scan",
                "--config",
                "p/security-audit",
                "--json",
                "--metrics",
                "off",
                str(repo),
            ],
            cwd=repo,
        )
        if scan_error:
            errors.append(f"semgrep_{scan_error}")
        else:
            try:
                findings.extend(_sanitize_semgrep(output))
            except (AttributeError, TypeError, ValueError):
                errors.append("semgrep_invalid_output")

    audit_findings, audit_errors = _run_pip_audit(repo)
    findings.extend(audit_findings)
    errors.extend(audit_errors)

    secret_findings, secret_errors = _run_gitleaks(repo)
    findings.extend(secret_findings)
    errors.extend(secret_errors)

    decisions = _human_decisions(repo, change_id)
    for finding in findings:
        finding["human_decision"] = decisions.get(finding["finding_id"], "PENDING")

    blocking_ids = [finding["finding_id"] for finding in findings if finding["blocking"]]
    status = "CLEAR" if not errors and not blocking_ids else "BLOCKED"
    result = {
        "change_id": change_id,
        "status": status,
        "execution_ok": not errors,
        "gitleaks_completed": not secret_errors,
        "findings": findings,
        "blocking_finding_ids": blocking_ids,
        "errors": errors,
    }
    path = _scan_result_path(repo, change_id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(result, indent=2) + "\n", encoding="utf-8")
    _log(
        repo,
        change_id,
        "run_security_scanners",
        not errors,
        agent,
        session_id,
        {
            "status": status,
            "finding_count": len(findings),
            "error_count": len(errors),
        },
    )
    return {"ok": not errors, "status": status, "results_path": str(path.relative_to(repo))}


def list_repo_files(prefix: str, tool_context: ToolContext) -> dict:
    state = tool_context.state
    return _reviewer_list_repo_files_impl(
        prefix,
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


def read_repo_file(relative_path: str, tool_context: ToolContext) -> dict:
    state = tool_context.state
    change_id = state.get("change_id", "")
    normalized_path = relative_path.strip().replace("\\", "/")
    scan_results_path = (
        f"runs/{change_id}/{artifacts.SECURITY_SCAN_RESULTS}"
    )
    if normalized_path == scan_results_path:
        results, error = _load_scan_results(REPO_ROOT, change_id)
        if error:
            return _deny(
                "read_repo_file",
                REPO_ROOT,
                change_id,
                error,
                tool_context.agent_name,
                tool_context.session.id,
            )
        safe_results = {
            "status": results["status"],
            "execution_ok": results.get("execution_ok") is True,
            "gitleaks_completed": results["gitleaks_completed"],
            "findings": [
                {
                    key: finding[key]
                    for key in (
                        "finding_id",
                        "scanner",
                        "rule",
                        "severity",
                        "classification",
                        "path",
                        "line",
                        "blocking",
                        "human_decision",
                        "vulnerability_id",
                        "package",
                        "version",
                        "fix_versions",
                    )
                    if key in finding
                }
                for finding in results["findings"]
            ],
            "blocking_finding_ids": results["blocking_finding_ids"],
            "errors": results["errors"],
        }
        _log(
            REPO_ROOT,
            change_id,
            "read_repo_file",
            True,
            tool_context.agent_name,
            tool_context.session.id,
            {"path": normalized_path},
        )
        return {
        "ok": True,
        "path": normalized_path,
        "content": json.dumps(safe_results, indent=2),
        }
    if normalized_path.split("/", maxsplit=1)[0] in {"campusflow", "tests"}:
        error = _secret_scan_access_error(REPO_ROOT, change_id)
        if error:
            return _deny(
                "read_repo_file",
                REPO_ROOT,
                change_id,
                error,
                tool_context.agent_name,
                tool_context.session.id,
            )
    return _reviewer_read_repo_file_impl(
        relative_path,
        change_id=change_id,
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


def search_repo(query: str, tool_context: ToolContext) -> dict:
    state = tool_context.state
    change_id = state.get("change_id", "")
    error = _secret_scan_access_error(REPO_ROOT, change_id)
    if error:
        return _deny(
            "search_repo",
            REPO_ROOT,
            change_id,
            error,
            tool_context.agent_name,
            tool_context.session.id,
        )
    return _reviewer_search_repo_impl(
        query,
        change_id=change_id,
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


def inspect_git_diff(tool_context: ToolContext) -> dict:
    state = tool_context.state
    change_id = state.get("change_id", "")
    error = _secret_scan_access_error(REPO_ROOT, change_id)
    if error:
        return _deny(
            "inspect_git_diff",
            REPO_ROOT,
            change_id,
            error,
            tool_context.agent_name,
            tool_context.session.id,
        )
    return _reviewer_inspect_git_diff_impl(
        change_id=change_id,
        mode="review",
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


def run_security_scanners(tool_context: ToolContext) -> dict:
    state = tool_context.state
    return run_security_scanners_impl(
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


def write_security_report_impl(
    content: str,
    *,
    change_id: str,
    repo: Path = REPO_ROOT,
    agent: str = "security",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("write_security_report", repo, change_id, error, agent, session_id)
    gate_error = _verification_gate_error(repo, change_id, "review")
    if gate_error:
        return _deny("write_security_report", repo, change_id, gate_error, agent, session_id)

    scan_results, scan_error = _load_scan_results(repo, change_id)
    if scan_error:
        return _deny(
            "write_security_report",
            repo,
            change_id,
            scan_error,
            agent,
            session_id,
        )
    validation = validate_security_report(content, scan_results)
    if not validation.ok:
        return _deny(
            "write_security_report",
            repo,
            change_id,
            "; ".join(validation.errors),
            agent,
            session_id,
        )

    report_path = repo / "runs" / change_id / artifacts.SECURITY_REPORT
    if report_path.exists():
        return _deny(
            "write_security_report",
            repo,
            change_id,
            "security report already exists",
            agent,
            session_id,
        )
    report_path.parent.mkdir(parents=True, exist_ok=True)
    report_path.write_text(content, encoding="utf-8")
    relative_path = f"runs/{change_id}/{artifacts.SECURITY_REPORT}"
    _log(
        repo,
        change_id,
        "write_security_report",
        True,
        agent,
        session_id,
        {"path": relative_path},
    )
    return {"ok": True, "path": relative_path}


def write_security_report(content: str, tool_context: ToolContext) -> dict:
    state = tool_context.state
    return write_security_report_impl(
        content,
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )
