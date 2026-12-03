# Coder Report: CR-003 — Duplicate Registration Bug

This report is NOT an approval.

## Change
Implemented duplicate registration prevention for CampusFlow events, resolving CR-003.

## Requirements Covered
- AC-CR003.1: First registration succeeds.
- AC-CR003.2: Duplicate registration is rejected clearly (raising `DuplicateRegistrationError` / HTTP 400).
- AC-CR003.3: Different users can still register for the same event up to capacity.
- AC-CR003.4: Regression test demonstrates the defect is fixed (test passes without xfail).

## Implementation Plan
- Added `DuplicateRegistrationError` inheriting from `CampusFlowError` in `campusflow/errors.py`.
- Updated `CampusFlowService.register` in `campusflow/service.py` to check `self.repository.has_registration(event_id, user_id)` and raise `DuplicateRegistrationError` when attempting a duplicate registration.
- Updated FastAPI endpoint handler in `campusflow/api.py` to catch `DuplicateRegistrationError` and map it to HTTP 400.
- Updated `tests/product/test_known_gaps.py` to remove `@pytest.mark.xfail` from `test_duplicate_registration_is_rejected()` and assert `pytest.raises(DuplicateRegistrationError)`, plus added `test_different_users_can_still_register()`.

## Files Changed
- `campusflow/errors.py`
- `campusflow/service.py`
- `campusflow/api.py`
- `tests/product/test_known_gaps.py`

## Tests Added / Updated
- `test_duplicate_registration_is_rejected` (updated from xfail to passing assertion)
- `test_different_users_can_still_register` (added positive multi-user test)

## Commands Executed
- `uv run pytest`
- `uv run ruff check campusflow tests factory_app scripts`

## Verification Result
- All 140 pytest tests passed successfully.
- Ruff linter passed without any issues.

## Assumptions
- Duplicate registrations return HTTP 400 (`DuplicateRegistrationError`) consistently with other validation errors in `campusflow/api.py`.

## Known Limitations
- None.

## Self-Check
- [x] This report is NOT an approval.
- [x] Self-Check contains exactly four completed checkboxes.
- [x] Every changed Python file under campusflow/ or tests/ is listed in backticks.
- [x] Committed on `factory/CR-003` after verification passed.
