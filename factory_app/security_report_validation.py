"""Deterministic validation logic for the Security Agent's report."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

from .security_sanitization import contains_secret_material

REQUIRED_SECTIONS = [
    "Security Review Context",
    "Deterministic Scanner Outputs",
    "Findings",
    "Prompt-Injection & Permission Check",
    "Summary",
]
VALID_SEVERITIES = ("HIGH", "MEDIUM", "LOW")
HUMAN_DECISION_LINE = "Human decision required: YES"
FORBIDDEN_VERDICT_WORDS = ("APPROVED", "READY FOR HUMAN MERGE")
VALID_SCAN_SCANNERS = {
    "Ruff SAST",
    "Semgrep",
    "Secret scan",
    "Unsafe code",
    "pip-audit",
}
FORBIDDEN_ARTIFACTS = (
    "05-coder-report",
    "06-test-analysis",
    "08-review-report",
    "11-fix-report",
)
_FINDING_HEADING_RE = re.compile(
    r"^###\s+(?P<id>\S+)\s*[-–—]\s*(?P<severity>HIGH|MEDIUM|LOW)\s*$",
    re.MULTILINE,
)
_ANY_FINDING_HEADING_RE = re.compile(
    r"^###\s+\S+\s*[-–—]\s*(?P<severity>\S+)\s*$",
    re.MULTILINE,
)
_FINDING_BLOCK_RE = re.compile(
    r"^###\s+\S+\s*[-–—]\s*(?P<severity>HIGH|MEDIUM|LOW)\s*$"
    r"(?P<body>.*?)(?=^###\s|\Z)",
    re.MULTILINE | re.DOTALL,
)
_FILE_LINE_RE = re.compile(r"`([^`\s]+\.py):(\d+)`")


@dataclass
class ValidationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)


def _section_present(content: str, heading: str) -> bool:
    pattern = re.compile(rf"^#{{1,3}}\s+{re.escape(heading)}\s*$", re.MULTILINE)
    return bool(pattern.search(content))


def _file_line_citations_are_real(content: str, repo: Path) -> list[str]:
    errors: list[str] = []
    for match in _FILE_LINE_RE.finditer(content):
        rel_path, line_no = match.group(1), int(match.group(2))
        candidate = (repo / rel_path).resolve()
        try:
            candidate.relative_to(repo.resolve())
        except ValueError:
            errors.append(f"cited path escapes repository: {rel_path}")
            continue
        if not candidate.is_file():
            errors.append(f"cited file does not exist: {rel_path}")
            continue
        line_count = len(candidate.read_text(encoding="utf-8").splitlines())
        if line_no < 1 or line_no > line_count:
            errors.append(f"cited line out of range: {rel_path}:{line_no}")
    return errors


def validate_security_scan_results(scan_results: object) -> ValidationResult:
    if not isinstance(scan_results, dict):
        return ValidationResult(ok=False, errors=["scan results must be an object"])

    findings = scan_results.get("findings")
    blocking_ids = scan_results.get("blocking_finding_ids")
    scanner_errors = scan_results.get("errors")
    if (
        not isinstance(scan_results.get("change_id"), str)
        or scan_results.get("mode") not in {"review", "re_review"}
        or scan_results.get("status") not in {"CLEAR", "BLOCKED"}
        or not isinstance(scan_results.get("execution_ok"), bool)
        or not isinstance(findings, list)
        or not isinstance(blocking_ids, list)
        or not all(isinstance(item, str) for item in blocking_ids)
        or not isinstance(scanner_errors, list)
        or not all(isinstance(item, str) for item in scanner_errors)
    ):
        return ValidationResult(ok=False, errors=["scan results have invalid fields"])

    finding_ids: list[str] = []
    for finding in findings:
        if (
            not isinstance(finding, dict)
            or not isinstance(finding.get("scanner"), str)
            or finding.get("scanner") not in VALID_SCAN_SCANNERS
            or not isinstance(finding.get("finding_id"), str)
            or not finding["finding_id"].strip()
            or not isinstance(finding.get("rule"), str)
            or not finding["rule"].strip()
            or not isinstance(finding.get("blocking"), bool)
            or ("file" in finding and not isinstance(finding.get("file"), str))
            or ("line" in finding and not isinstance(finding.get("line"), int))
            or (
                "vulnerability_id" in finding
                and not isinstance(finding.get("vulnerability_id"), str)
            )
        ):
            return ValidationResult(ok=False, errors=["scan results contain malformed findings"])

        severity = finding.get("severity")
        if severity is not None and severity not in VALID_SEVERITIES:
            return ValidationResult(
                ok=False,
                errors=["scan results contain an unsupported severity category"],
            )
        finding_ids.append(finding["finding_id"])

    if len(finding_ids) != len(set(finding_ids)):
        return ValidationResult(ok=False, errors=["scan results contain duplicate finding IDs"])

    expected_blocking_ids = [
        finding["finding_id"] for finding in findings if finding["blocking"]
    ]
    errors: list[str] = []
    if blocking_ids != expected_blocking_ids:
        errors.append("blocking finding identifiers do not match findings")
    if scan_results["execution_ok"] != (not scanner_errors):
        errors.append("execution status does not match scanner errors")

    expected_status = (
        "CLEAR" if scan_results["execution_ok"] and not blocking_ids else "BLOCKED"
    )
    if scan_results["status"] != expected_status:
        errors.append("scan status does not match findings and errors")
    return ValidationResult(ok=not errors, errors=errors)


def validate_security_report(
    content: str,
    *,
    repo: Path | None = None,
    scan_results: dict | None = None,
) -> ValidationResult:
    errors: list[str] = []

    first_line = content.splitlines()[0].strip() if content.splitlines() else ""
    if first_line not in {"SECURITY_STATUS: CLEAR", "SECURITY_STATUS: BLOCKED"}:
        errors.append("first line must be SECURITY_STATUS: CLEAR or SECURITY_STATUS: BLOCKED")

    for heading in REQUIRED_SECTIONS:
        if not _section_present(content, heading):
            errors.append(f"missing section: {heading}")

    human_decision_re = re.compile(
        r"^\s*(?:[-*]\s+)?(?:\*\*)?Human decision required:(?:\*\*)?\s*(?:\*\*)?YES(?:\*\*)?\s*$",
        re.MULTILINE,
    )
    if not human_decision_re.search(content):
        errors.append(f"missing required line: {HUMAN_DECISION_LINE!r}")
    if contains_secret_material(content):
        errors.append("report must not contain secret material")

    upper_content = content.upper()
    for word in FORBIDDEN_VERDICT_WORDS:
        if word in upper_content:
            errors.append(f"report must not state a release/merge verdict ({word!r} found)")

    for name in FORBIDDEN_ARTIFACTS:
        if name in content:
            errors.append(f"report must not reference an excluded artifact: {name}")

    findings = _FINDING_HEADING_RE.findall(content)
    if any(
        match.group("severity") not in VALID_SEVERITIES
        for match in _ANY_FINDING_HEADING_RE.finditer(content)
    ):
        errors.append("report must use only HIGH, MEDIUM, or LOW finding severities")

    actual_counts = {
        sev: sum(1 for _, found_sev in findings if found_sev == sev)
        for sev in VALID_SEVERITIES
    }
    for sev in VALID_SEVERITIES:
        matches = re.findall(
            rf"^\s*(?:[-*]\s+)?(?:\*\*)?{sev} count:(?:\*\*)?\s*(?:\*\*)?(\d+)(?:\*\*)?\s*$",
            content,
            re.MULTILINE,
        )
        if not matches:
            errors.append(f"missing summary count for {sev}")
        elif len(matches) > 1:
            errors.append(f"duplicate summary count for {sev}")
        elif int(matches[0]) != actual_counts[sev]:
            errors.append(
                f"Summary {sev} count ({matches[0]}) does not match "
                f"the number of {sev} findings ({actual_counts[sev]})"
            )

    if first_line == "SECURITY_STATUS: CLEAR" and actual_counts["HIGH"]:
        errors.append("SECURITY_STATUS must be BLOCKED when the report has HIGH findings")

    if scan_results is not None:
        if not isinstance(scan_results, dict):
            errors.append("scan results must be an object")
        else:
            scan_validation = validate_security_scan_results(scan_results)
            if not scan_validation.ok:
                errors.extend(scan_validation.errors)
            if (
                scan_results.get("status") == "BLOCKED"
                and first_line == "SECURITY_STATUS: CLEAR"
            ):
                errors.append(
                    "report cannot be CLEAR when deterministic scan results are BLOCKED"
                )

            scan_findings = scan_results.get("findings")
            if isinstance(scan_findings, list):
                for finding in scan_findings:
                    if not isinstance(finding, dict):
                        continue
                    for key in ("finding_id", "rule", "vulnerability_id"):
                        token = finding.get(key)
                        if isinstance(token, str) and token and token not in content:
                            errors.append(
                                f"report omits scanner {key.replace('_', ' ')} {token}"
                            )
                    severity = finding.get("severity")
                    finding_id = finding.get("finding_id")
                    if severity in VALID_SEVERITIES and isinstance(finding_id, str):
                        matching_blocks = [
                            match
                            for match in _FINDING_BLOCK_RE.finditer(content)
                            if finding_id in match.group("body")
                        ]
                        if not matching_blocks:
                            errors.append(
                                f"report does not classify scanner finding {finding_id}"
                            )
                        elif all(
                            VALID_SEVERITIES.index(match.group("severity"))
                            > VALID_SEVERITIES.index(severity)
                            for match in matching_blocks
                        ):
                            errors.append(
                                f"report downgrades scanner finding {finding_id} below {severity}"
                            )

            scanner_errors = scan_results.get("errors")
            if isinstance(scanner_errors, list):
                for scanner_error in scanner_errors:
                    if (
                        isinstance(scanner_error, str)
                        and scanner_error not in content
                    ):
                        errors.append(f"report omits scanner error {scanner_error}")

    if repo is not None:
        errors.extend(_file_line_citations_are_real(content, repo))

    return ValidationResult(ok=not errors, errors=errors)