# Change
Implemented a waitlist system for events. When an event reaches capacity, new registrations are marked as `WAITLISTED`. When an active participant cancels, the oldest waitlisted user is automatically promoted to `ACTIVE`.

# Requirements Covered
- AC-CR001.1: Event capacity management maintained.
- AC-CR001.2: Full event -> WAITLISTED.
- AC-CR001.3: Waitlist is FIFO.
- AC-CR001.4: Cancellation promotes first waiting user.
- AC-CR001.5: Baseline event/list behavior does not regress.

# Implementation Plan
- Updated `campusflow/domain.py` to include `RegistrationStatus` enum and update `Registration` dataclass.
- Updated `campusflow/repository.py` to add `status` column to `registrations` table, and added methods for waitlist management (`get_oldest_waitlisted`, `promote_waitlisted`).
- Updated `campusflow/service.py` to handle registration logic (check capacity, set status) and cancellation logic (promote waitlisted).
- Updated `tests/product/test_service.py` to adapt to the new behavior (full events no longer raise `CapacityReachedError`).
- Added `tests/product/test_waitlist.py` to verify waitlist and promotion logic.

# Files Changed
- `campusflow/domain.py`
- `campusflow/repository.py`
- `campusflow/service.py`
- `tests/product/test_service.py`
- `tests/product/test_waitlist.py`

# Tests Added / Updated
- Updated `tests/product/test_service.py` to reflect that full events now accept registrations as `WAITLISTED`.
- Added `tests/product/test_waitlist.py` with tests for:
    - `test_waitlist_when_full`
    - `test_waitlist_fifo_promotion`
    - `test_multiple_cancellations_promote_multiple_waitlisted`

# Commands Executed
- `uv run pytest`
- `uv run ruff check campusflow tests factory_app scripts`

# Verification Result
- All tests passed (135 passed, 1 xfailed).
- Ruff check passed (after fixing imports).

# Findings Addressed
- Fixed import formatting error in `tests/product/test_waitlist.py` reported by `ruff`.

# Assumptions
- Assuming no hard limit on waitlist size.
- Assuming silent promotion (no notifications).

# Known Limitations
- None.

# Self-Check
- [x] I have implemented the approved plan.
- [x] I have added/updated tests for every AC.
- [x] I have verified the changes with `pytest` and `ruff`.
- [x] I have committed the changes to the `factory/CR-001` branch.

This report is NOT an approval.
