# Review Report - CR-001

## Review Context
- **Goal**: Implement waitlist functionality for events.
- **ACs**:
    - AC-CR001.1: below capacity remains active.
    - AC-CR001.2: full event -> WAITLISTED.
    - AC-CR001.3: waitlist is FIFO.
    - AC-CR001.4: cancellation promotes first waiting user.
    - AC-CR001.5: baseline event/list behavior does not regress.

## Review Contract
- Reviewing implementation of waitlist logic in `campusflow/` and new tests in `tests/product/test_waitlist.py`.
- Validating against ACs and architectural constraints.

## Requirements Reviewed
- All ACs listed in `runs/CR-001/00-change-request.md` were reviewed.

## Verification Evidence Reviewed
- `runs/CR-001/07-verification.txt`: PASS (137 passed, 1 xfailed).
- Implementation diff:
    - `campusflow/domain.py`: Added `RegistrationStatus` enum and updated `Registration` dataclass.
    - `campusflow/repository.py`: Added `status` column to `registrations` table, updated `add_registration`, `count_registrations`, `list_registrations`, and added `get_oldest_waitlisted` and `promote_waitlisted`.
    - `campusflow/service.py`: Updated `register` to handle capacity and `cancel` to handle promotion.
    - `tests/product/test_service.py`: Updated `test_registration_rejects_when_event_is_full` to reflect new behavior.
    - `tests/product/test_waitlist.py`: Added new functional tests for waitlist and promotion.

## Findings

### RF-01 - OPTIONAL
- **Category**: Test Maintenance
- **File:line**: `tests/product/test_service.py:40`
- **Evidence**: The test `test_registration_rejects_when_event_is_full` was modified to assert success instead of `CapacityReachedError`.
- **Problem**: The test name is now misleading as it no longer tests rejection.
- **Risk**: Low.
- **Recommended next step**: Rename the test to `test_registration_waitlists_when_event_is_full` to accurately reflect its purpose.

## Missing Evidence / Open Questions
- None.

## Summary
MUST FIX count: 0
SHOULD FIX count: 0
OPTIONAL count: 1
Human decision required: YES
