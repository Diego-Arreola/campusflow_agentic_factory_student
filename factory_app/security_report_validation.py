"""Deterministic validation for the Security Agent's persisted report."""

from __future__ import annotations

from dataclasses import dataclass, field

REQUIRED_SECTIONS = (
    "Security Assessment",
    "Scanner Results",
    "Findings",
    "Human Decisions",
    "Limitations",
)


@dataclass
class ValidationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)


def validate_security_scan_results(scan_results: object) -> ValidationResult:
    errors: list[str] = []
    if not isinstance(scan_results, dict):
        return ValidationResult(ok=False, errors=["scan results must be an object"])

    findings = scan_results.get("findings")
    blocking_ids = scan_results.get("blocking_finding_ids")
    scanner_errors = scan_results.get("errors")
    if (
        scan_results.get("status") not in {"CLEAR", "BLOCKED"}
        or not isinstance(scan_results.get("execution_ok"), bool)
        or not isinstance(scan_results.get("gitleaks_completed"), bool)
        or not isinstance(findings, list)
        or not isinstance(blocking_ids, list)
        or not all(isinstance(item, str) for item in blocking_ids)
        or not isinstance(scanner_errors, list)
        or not all(isinstance(item, str) for item in scanner_errors)
    ):
        return ValidationResult(ok=False, errors=["scan results have invalid fields"])

    if not all(
        isinstance(item, dict)
        and item.get("scanner") in {"Semgrep", "pip-audit", "Gitleaks"}
        and isinstance(item.get("finding_id"), str)
        and isinstance(item.get("blocking"), bool)
        for item in findings
    ):
        errors.append("scan results contain malformed findings")
        return ValidationResult(ok=False, errors=errors)

    expected_blocking_ids = [
        item["finding_id"] for item in findings if item["blocking"]
    ]
    if blocking_ids != expected_blocking_ids:
        errors.append("blocking finding identifiers do not match findings")
    if scan_results["execution_ok"] != (not scanner_errors):
        errors.append("execution status does not match scanner errors")
    if scan_results["gitleaks_completed"] == any(
        error.startswith("gitleaks_") for error in scanner_errors
    ):
        errors.append("Gitleaks completion status does not match scanner errors")

    expected_status = (
        "CLEAR" if not scanner_errors and not blocking_ids else "BLOCKED"
    )
    if scan_results["status"] != expected_status:
        errors.append("scan status does not match findings and errors")
    return ValidationResult(ok=not errors, errors=errors)


def validate_security_report(content: str, scan_results: dict) -> ValidationResult:
    errors: list[str] = []
    expected_status = (
        "SECURITY_STATUS: CLEAR"
        if scan_results.get("status") == "CLEAR"
        else "SECURITY_STATUS: BLOCKED"
    )
    first_line = content.splitlines()[0].strip() if content.splitlines() else ""
    if first_line != expected_status:
        errors.append(f"first line must be {expected_status!r}")

    for section in REQUIRED_SECTIONS:
        if f"## {section}" not in content.splitlines():
            errors.append(f"missing section: {section}")

    if "Human decision required: YES" not in content:
        errors.append("missing required human decision line")

    for finding in scan_results.get("findings", []):
        finding_id = finding.get("finding_id")
        if finding_id and finding_id not in content:
            errors.append(f"report omits scanner finding {finding_id}")

    for scanner_error in scan_results.get("errors", []):
        if scanner_error not in content:
            errors.append(f"report omits scanner error {scanner_error}")

    return ValidationResult(ok=not errors, errors=errors)
