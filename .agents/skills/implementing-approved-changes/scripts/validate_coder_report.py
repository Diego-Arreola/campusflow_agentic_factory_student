#!/usr/bin/env python3
"""Thin CLI wrapper around factory_app.coder_report_validation.

The reusable logic lives in factory_app/coder_report_validation.py so the
Coder's write_coder_report tool and this CLI check the exact same rules.

Usage:
    python validate_coder_report.py REPORT_FILE [--repo-root PATH]
        [--base-commit SHA] [--fix-report]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from factory_app.coder_report_validation import validate_coder_report  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report_file", help="Path to the coder report Markdown file")
    parser.add_argument("--repo-root", default=str(REPO_ROOT), help="Repository root for git diff")
    parser.add_argument("--base-commit", default=None, help="base_commit to diff against")
    parser.add_argument(
        "--fix-report", action="store_true", help="Validate as 11-fix-report.md (findings_fix)"
    )
    args = parser.parse_args()

    report_path = Path(args.report_file)
    if not report_path.is_file():
        print(f"error: report file not found: {report_path}")
        return 1
    content = report_path.read_text(encoding="utf-8")

    result = validate_coder_report(
        content,
        repo=Path(args.repo_root),
        base_commit=args.base_commit,
        is_fix_report=args.fix_report,
    )
    if result.ok:
        print("OK: coder report is valid.")
        return 0
    print("INVALID: coder report has errors:")
    for error in result.errors:
        print(f"  - {error}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
