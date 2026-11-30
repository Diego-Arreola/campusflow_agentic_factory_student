"""Reusable validation logic for the Reviewer's report.

Shared by factory_app.tools_reviewer.write_review_report and by the thin
CLI wrapper at
.agents/skills/reviewing-change-requests/scripts/validate_review_report.py,
so there is a single place that defines what a valid review report looks
like.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path

REQUIRED_SECTIONS = [
    "Review Context",
    "Review Contract",
    "Requirements Reviewed",
    "Verification Evidence Reviewed",
    "Findings",
    "Missing Evidence / Open Questions",
    "Summary",
]
VALID_SEVERITIES = ("MUST FIX", "SHOULD FIX", "OPTIONAL")
HUMAN_DECISION_LINE = "Human decision required: YES"
# "PASS" alone is not forbidden: the report legitimately cites the
# deterministic verification gate's PASS result as evidence. These two
# phrases are never legitimate in a Reviewer report - they are a release or
# approval decision, which is exclusively a human call.
FORBIDDEN_VERDICT_WORDS = ("APPROVED", "READY FOR HUMAN MERGE")
FORBIDDEN_ARTIFACTS = (
    "05-coder-report",
    "06-test-analysis",
    "09-security-report",
    "11-fix-report",
)
# ### RF-01 - MUST FIX  (allow em/en dash or hyphen)
_FINDING_HEADING_RE = re.compile(
    r"^###\s+(?P<id>\S+)\s*[-–—]\s*(?P<severity>MUST FIX|SHOULD FIX|OPTIONAL)\s*$",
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
    errors = []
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


def validate_review_report(
    content: str,
    *,
    repo: Path | None = None,
    is_re_review: bool = False,
) -> ValidationResult:
    errors: list[str] = []

    for heading in REQUIRED_SECTIONS:
        if not _section_present(content, heading):
            errors.append(f"missing section: {heading}")

    if HUMAN_DECISION_LINE not in content:
        errors.append(f"missing required line: {HUMAN_DECISION_LINE!r}")

    for word in FORBIDDEN_VERDICT_WORDS:
        if word in content.upper():
            errors.append(f"report must not state a release/merge verdict ({word!r} found)")

    for name in FORBIDDEN_ARTIFACTS:
        if name in content:
            errors.append(f"report must not reference an excluded artifact: {name}")

    findings = _FINDING_HEADING_RE.findall(content)
    for finding_id, severity in findings:
        if severity not in VALID_SEVERITIES:
            errors.append(f"finding {finding_id} has an invalid severity: {severity}")

    must_fix_count_match = re.search(r"MUST FIX count:\s*(\d+)", content)
    should_fix_count_match = re.search(r"SHOULD FIX count:\s*(\d+)", content)
    optional_count_match = re.search(r"OPTIONAL count:\s*(\d+)", content)
    actual_counts = {
        "MUST FIX": sum(1 for _, sev in findings if sev == "MUST FIX"),
        "SHOULD FIX": sum(1 for _, sev in findings if sev == "SHOULD FIX"),
        "OPTIONAL": sum(1 for _, sev in findings if sev == "OPTIONAL"),
    }
    for match, label in (
        (must_fix_count_match, "MUST FIX"),
        (should_fix_count_match, "SHOULD FIX"),
        (optional_count_match, "OPTIONAL"),
    ):
        if match is None:
            errors.append(f"missing summary count for {label}")
        elif int(match.group(1)) != actual_counts[label]:
            errors.append(
                f"Summary {label} count ({match.group(1)}) does not match "
                f"the number of {label} findings ({actual_counts[label]})"
            )

    if repo is not None:
        errors.extend(_file_line_citations_are_real(content, repo))

    if is_re_review and not any(
        status in content for status in ("RESOLVED", "PARTIALLY RESOLVED", "NOT RESOLVED")
    ):
        errors.append(
            "re-review report must mark each finding RESOLVED, PARTIALLY RESOLVED or NOT RESOLVED"
        )

    return ValidationResult(ok=not errors, errors=errors)
