#!/usr/bin/env python3
"""Thin CLI wrapper around factory_app.review_report_validation.

The reusable logic lives in factory_app/review_report_validation.py so the
Reviewer's write_review_report tool and this CLI check the exact same
rules.

Usage:
    python validate_review_report.py REPORT_FILE [--repo-root PATH]
        [--re-review]
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[4]
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from factory_app.review_report_validation import validate_review_report  # noqa: E402


def main() -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("report_file", help="Path to the review report Markdown file")
    parser.add_argument("--repo-root", default=str(REPO_ROOT), help="Repository root for citations")
    parser.add_argument(
        "--re-review", action="store_true", help="Validate as 13-re-review.md (re_review mode)"
    )
    args = parser.parse_args()

    report_path = Path(args.report_file)
    if not report_path.is_file():
        print(f"error: report file not found: {report_path}")
        return 1
    content = report_path.read_text(encoding="utf-8")

    result = validate_review_report(
        content, repo=Path(args.repo_root), is_re_review=args.re_review
    )
    if result.ok:
        print("OK: review report is valid.")
        return 0
    print("INVALID: review report has errors:")
    for error in result.errors:
        print(f"  - {error}")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
