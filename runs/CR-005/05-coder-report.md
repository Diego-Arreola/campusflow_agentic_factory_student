# Coder Report — CR-005 Priority Access

## Change
Implemented priority user access for popular events where full events place priority registrations at the front of the waitlist queue (ahead of existing non-priority waitlisted users while preserving FIFO ordering among priority users), while respecting event capacity constraints (`WAITLISTED` status).

## Requirements Covered
- **FR-03 (Registration)**: Priority user queue-jumping on popular events when full (`WAITLISTED` status).
- **SPEC.md (Register)**: Event creation with `is_popular` flag and registration with `is_priority_user` flag.

## Implementation Plan
- Updated `Event` domain dataclass with `is_popular: bool = False`.
- Updated SQLite `events` and `registrations` tables with `is_popular` and `is_priority` columns (and migration fallback).
- Updated `CampusFlowService.create_event` and `CampusFlowService.register` to accept `is_popular` and `is_priority_user`.
- Updated FastAPI models (`EventCreate`, `RegistrationCreate`) in `campusflow/api.py`.
- Implemented repository logic to insert waitlisted priority registrations at the front of the waitlist queue for popular events when full.

## Files Changed
- `campusflow/domain.py`
- `campusflow/repository.py`
- `campusflow/service.py`
- `campusflow/api.py`
- `tests/product/test_priority_waitlist.py`

## Tests Added / Updated
- `tests/product/test_priority_waitlist.py` (New test suite covering priority front-of-waitlist placement on popular events, FIFO ordering among multiple priority users, fallback to standard FIFO on non-popular events, and cancellation promotion behavior).

## Commands Executed
- `uv run python -m pytest -q`
- `uv run ruff check campusflow tests factory_app scripts`

## Verification Result
- All 147 product tests passed successfully.
- Ruff code linting passed without errors or warnings.

## Assumptions
- Priority access only applies when an event is marked as popular (`is_popular=True`) and has reached full capacity (`ACTIVE` count equals `capacity`), resulting in `WAITLISTED` status rather than bypassing event capacity constraints.

## Known Limitations
- None.

## Self-Check
- [x] Included exact sentence: "This report is NOT an approval."
- [x] Self-Check contains exactly four completed checkboxes.
- [x] Listed every changed Python file under campusflow/ or tests/ in backticks.
- [x] Committed on `factory/CR-005` after verification passed.

This report is NOT an approval.
