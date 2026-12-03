# Implementation Plan: CR-003 — Duplicate Registration Bug

STATUS: READY_FOR_HUMAN_APPROVAL

## Context Consulted
- `docs/ARCHITECTURE.md` (read via `read_repo_file`)
- `docs/SPEC.md` (read via `read_repo_file`)
- `campusflow/errors.py` (read via `read_repo_file`)
- `campusflow/domain.py` (read via `read_repo_file`)
- `campusflow/repository.py` (read via `read_repo_file`)
- `campusflow/service.py` (read via `read_repo_file`)
- `campusflow/api.py` (read via `read_repo_file`)
- `tests/product/test_known_gaps.py` (read via `test_known_gaps.py`)
- `tests/product/test_service.py` (read via `test_service.py`)
- `runs/CR-003/human-requirements-decision.json` (read via `read_repo_file`)

### Symbols & Proposed Changes
- `campusflow/errors.py`: Add `DuplicateRegistrationError(CampusFlowError)` [NEW].
- `campusflow/service.py`: Update `CampusFlowService.register(event_id, user_id)` to check `self.repository.has_registration(event_id, user_id)` and raise `DuplicateRegistrationError` if already registered.
- `campusflow/api.py`: Update `register()` endpoint error handling to catch `DuplicateRegistrationError` and map to `HTTPException(400, str(exc))` (or 409 Conflict per standard HTTP semantics; prompt and service domain errors map via `CampusFlowError` returning HTTP 400 or specific status code. Following `CampusFlowError` general handler mapping or explicit 400/409, let's map `DuplicateRegistrationError` to HTTP 400 or 409. In `api.py`, `CampusFlowError` maps to 400, while `CapacityReachedError` maps to 409. Mapping `DuplicateRegistrationError` to HTTP 400 or 409 — let's map it to HTTP 400 or 409. The codebase maps `CapacityReachedError` to 409 and general `CampusFlowError` to 400. Let's catch `DuplicateRegistrationError` and map to HTTP 400 or 409 as appropriate, or inherit from `CampusFlowError` so it is cleanly handled).
- `tests/product/test_known_gaps.py`: Remove `@pytest.mark.xfail` from `test_duplicate_registration_is_rejected()` (or rewrite/assert `pytest.raises(DuplicateRegistrationError)`).

## Scope & Out-of-Scope Boundaries
- **In-Scope**:
  - Prevent duplicate registrations for the same user on the same event.
  - Define and raise `DuplicateRegistrationError`.
  - Update API endpoint mapping.
  - Remove xfail from `test_duplicate_registration_is_rejected()` and ensure it passes successfully alongside positive, negative, boundary, and regression tests.
- **Out-of-Scope**:
  - Waitlist mechanics (CR-001).
  - Event cancellation changes.
  - Unrelated refactoring.

## Requirements / Acceptance Criteria Covered
- `FR-03` / `AC-03.1`, `AC-03.2`, `AC-03.3` (Registration)
- `AC-CR003.1`: First registration succeeds.
- `AC-CR003.2`: Duplicate registration is rejected clearly with `DuplicateRegistrationError` / HTTP status.
- `AC-CR003.3`: Different users can still register for the same event.
- `AC-CR003.4`: Regression test demonstrates the defect is fixed (test passes without xfail).

## Affected Files & Planned Changes
1. `campusflow/errors.py`:
   - Add `DuplicateRegistrationError(CampusFlowError)` [NEW].
2. `campusflow/service.py`:
   - Import `DuplicateRegistrationError` from `.errors`.
   - In `CampusFlowService.register(event_id, user_id)`:
     ```python
     if self.repository.has_registration(event_id, user_id):
         raise DuplicateRegistrationError(f"user {user_id!r} is already registered for event {event_id}")
     ```
3. `campusflow/api.py`:
   - Import `DuplicateRegistrationError` from `.errors`.
   - In `register()` endpoint, add exception handler:
     ```python
     except DuplicateRegistrationError as exc:
         raise HTTPException(400, str(exc)) from exc
     ```
4. `tests/product/test_known_gaps.py`:
   - Remove `@pytest.mark.xfail(...)` decorator from `test_duplicate_registration_is_rejected()`.
   - Update test to assert `pytest.raises(DuplicateRegistrationError)`.
5. `tests/product/test_service.py` & API tests:
   - Add comprehensive tests covering positive (student-1 registers), negative (duplicate registration raises `DuplicateRegistrationError`), boundary (different users student-1 and student-2 register successfully up to capacity), and regression verification.

## Architecture & Security Constraints
- **Architecture Compliance**: Business rules (`has_registration` check and raising `DuplicateRegistrationError`) reside strictly in `CampusFlowService`. Repository (`SQLiteCampusFlowRepository`) provides data access helper (`has_registration`). API layer (`api.py`) maps service exceptions to HTTP status codes.
- **Security**: No raw SQL injections or unvalidated inputs introduced. Uses existing parameterized repository queries.

## Test Plan
- **Positive Test**: First registration succeeds for user-1 (`test_register_when_space_is_available`).
- **Negative Test**: Attempting to register user-1 a second time raises `DuplicateRegistrationError` and returns HTTP 400.
- **Boundary Test**: Different users (`student-1`, `student-2`) can successfully register for the same event up to capacity (`AC-CR003.3`).
- **Regression Test**: `test_duplicate_registration_is_rejected()` runs and passes without xfail (`AC-CR003.4`).

## Deterministic Verification Commands
```bash
uv run pytest
uv run ruff check campusflow tests
```
*(Note: Run repository verification script if present in verification runner step: `uv run python scripts/verify_repo.py` or equivalent test suite execution).*

## Assumptions & Open Questions for Tech Lead
- None. Authoritative PO clarification and CR specifications are fully addressed.
