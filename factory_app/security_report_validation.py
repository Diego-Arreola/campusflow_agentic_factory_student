"""Deterministic validation logic for the Security Agent's report."""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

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


def validate_security_report(
    content: str,
    *,
    repo: Path | None = None,
) -> ValidationResult:
    errors: list[str] = []

    for heading in REQUIRED_SECTIONS:
        if not _section_present(content, heading):
            errors.append(f"missing section: {heading}")

    if HUMAN_DECISION_LINE not in content:
        errors.append(f"missing required line: {HUMAN_DECISION_LINE!r}")

    upper_content = content.upper()
    for word in FORBIDDEN_VERDICT_WORDS:
        if word in upper_content:
            errors.append(f"report must not state a release/merge verdict ({word!r} found)")

    for name in FORBIDDEN_ARTIFACTS:
        if name in content:
            errors.append(f"report must not reference an excluded artifact: {name}")

    findings = _FINDING_HEADING_RE.findall(content)
    actual_counts = {
        sev: sum(1 for _, found_sev in findings if found_sev == sev)
        for sev in VALID_SEVERITIES
    }
    for sev in VALID_SEVERITIES:
        match = re.search(rf"{sev} count:\s*(\d+)", content)
        if match is None:
            errors.append(f"missing summary count for {sev}")
        elif int(match.group(1)) != actual_counts[sev]:
            errors.append(
                f"Summary {sev} count ({match.group(1)}) does not match "
                f"the number of {sev} findings ({actual_counts[sev]})"
            )

    if repo is not None:
        errors.extend(_file_line_citations_are_real(content, repo))

    return ValidationResult(ok=not errors, errors=errors)