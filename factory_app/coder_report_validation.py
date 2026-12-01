"""Reusable validation logic for the Coder's report.

Shared by factory_app.tools_coder.write_coder_report and by the thin CLI
wrapper at .agents/skills/implementing-approved-changes/scripts/validate_coder_report.py
so there is a single place that defines what a valid coder report looks like.
"""

from __future__ import annotations

import re
import subprocess
from dataclasses import dataclass, field
from pathlib import Path

REQUIRED_SECTIONS = [
    "Change",
    "Requirements Covered",
    "Implementation Plan",
    "Files Changed",
    "Tests Added / Updated",
    "Commands Executed",
    "Verification Result",
    "Assumptions",
    "Known Limitations",
    "Self-Check",
]
FIX_ONLY_SECTION = "Findings Addressed"
NOT_APPROVAL_LINE = "This report is NOT an approval."
SELF_CHECK_BOX_COUNT = 4


@dataclass
class ValidationResult:
    ok: bool
    errors: list[str] = field(default_factory=list)


def _section_present(content: str, heading: str) -> bool:
    pattern = re.compile(rf"^#{{1,3}}\s+{re.escape(heading)}\s*$", re.MULTILINE)
    return bool(pattern.search(content))


def _files_changed_paths(content: str) -> set[str]:
    match = re.search(
        r"^#{1,3}\s+Files Changed\s*$(.*?)(?=^#{1,3}\s+\S|\Z)",
        content,
        re.MULTILINE | re.DOTALL,
    )
    if not match:
        return set()
    paths: set[str] = set()
    for line in match.group(1).splitlines():
        paths.update(re.findall(r"`([^`]+\.py)`", line))
    return paths


def _real_changed_paths(repo: Path, base_commit: str) -> set[str]:
    diff = subprocess.run(
        ["git", "diff", "--name-only", base_commit, "--", "campusflow", "tests"],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )
    untracked = subprocess.run(
        ["git", "ls-files", "--others", "--exclude-standard", "--", "campusflow", "tests"],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )
    paths: set[str] = set()
    for output in (diff.stdout, untracked.stdout):
        for line in output.splitlines():
            if line.strip():
                paths.add(line.strip().replace("\\", "/"))
    return paths


def validate_coder_report(
    content: str,
    *,
    repo: Path | None = None,
    base_commit: str | None = None,
    is_fix_report: bool = False,
) -> ValidationResult:
    """Validate structure, the disclaimer line, the self-check, and (when a
    repo + base_commit are given) that Files Changed matches the real diff."""
    errors: list[str] = []
    required = [*REQUIRED_SECTIONS, FIX_ONLY_SECTION] if is_fix_report else list(REQUIRED_SECTIONS)
    for heading in required:
        if not _section_present(content, heading):
            errors.append(f"missing section: {heading}")

    if NOT_APPROVAL_LINE not in content:
        errors.append(f"missing required line: {NOT_APPROVAL_LINE!r}")

    checkbox_count = len(re.findall(r"^-\s*\[[ xX]\]", content, re.MULTILINE))
    if checkbox_count != SELF_CHECK_BOX_COUNT:
        errors.append(
            f"Self-Check must have exactly {SELF_CHECK_BOX_COUNT} checkboxes, "
            f"found {checkbox_count}"
        )

    if repo is not None and base_commit:
        claimed = _files_changed_paths(content)
        real = _real_changed_paths(repo, base_commit)
        if claimed != real:
            detail = []
            missing = real - claimed
            extra = claimed - real
            if missing:
                detail.append(f"missing from report: {sorted(missing)}")
            if extra:
                detail.append(f"not actually changed: {sorted(extra)}")
            errors.append("Files Changed does not match git diff (" + "; ".join(detail) + ")")

    return ValidationResult(ok=not errors, errors=errors)
