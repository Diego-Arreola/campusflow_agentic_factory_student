# Coder Report - <CR-ID>

## Change

One or two sentences: what this run implemented or fixed, and in which mode
(implement / verification_fix / findings_fix).

## Requirements Covered

- AC-XX.X: how it is satisfied.

## Implementation Plan

- Task from `03-implementation-plan.md`: what was done.

## Files Changed

- `campusflow/path/to/file.py` - what changed and why.
- `tests/product/path/to/test_file.py` - what changed and why.

## Tests Added / Updated

- `tests/product/path/to/test_file.py::test_name` - AC it covers.

## Commands Executed

- `python -m pytest -q`
- `python -m ruff check campusflow tests factory_app scripts`

## Verification Result

Exit codes and a short excerpt of the actual output from the commands
above. Never state a result that was not just observed.

## Assumptions

- None, or list each assumption made when the plan left something open.

## Known Limitations

- None, or list each gap, with why it was left for a human or a later run.

## Findings Addressed

Only for `findings_fix` reports (`11-fix-report.md`). Omit this section
entirely for `implement` / `verification_fix` reports.

- Finding ID from `10-human-review-decisions.md`: what changed to resolve
  it, and the file:line now addressing it.

## Self-Check

- [ ] Every AC listed above has a test in Tests Added / Updated.
- [ ] No existing test was deleted, renamed, skipped, or marked xfail.
- [ ] Files Changed lists every file actually touched, and nothing else.
- [ ] Verification Result reflects a command that was actually run.

This report is NOT an approval.
