STATUS: READY_FOR_HUMAN_APPROVAL

## Context Consulted
- `docs/ARCHITECTURE.md` (read via `read_repo_file`)
- `docs/SPEC.md` (read via `read_repo_file`)
- `campusflow/domain.py` (read via `read_repo_file`)
- `campusflow/repository.py` (read via `read_repo_file`)
- `campusflow/service.py` (read via `read_repo_file`)
- `campusflow/api.py` (read via `read_repo_file`)
- `tests/product/test_waitlist.py` (read via `read_repo_file`)
- `tests/product/test_waitlist_edge_cases.py` (read via `read_repo_file`)
- `runs/CR-005/02-human-clarification.md` (read via `read_repo_file`)

## Scope & Out-of-Scope Boundaries
### In Scope
- Add `is_popular: bool = False` to `Event` domain dataclass, SQLite `events` table (with default/migration or table schema creation handling), and `create_event` service/repository methods.
- Support `is_priority_user: bool = False` parameter in `register` service method and API registration endpoint (`RegistrationCreate`).
- When a popular event (`is_popular=True`) is full, waitlisted priority user registrations are inserted at the front of the waitlist queue (ahead of existing non-priority waitlisted users, while preserving FIFO order among priority users themselves). Non-popular events (`is_popular=False`) or non-priority registrations continue standard FIFO waitlist behavior.
- Comprehensive unit and integration test coverage for priority access, popular event flags, waitlist front-insertion, and FIFO ordering among priority users.

### Out of Scope
- Role-based automatic user priority inference (priority must be explicitly requested via `is_priority_user=True`).
- Automatic popularity determination from registration counts or capacity.
- Bypassing event capacity for active registrations (AC-03.3 is strictly respected: priority users are waitlisted when full).
- Duplicate registration prevention beyond existing CR-003 features (if applicable).

## Requirements / Acceptance Criteria Covered
- **FR-03 (Registration)**: Priority user queue-jumping on popular events when full, inserting at the front of the waitlist queue while respecting capacity constraints (`RegistrationStatus.WAITLISTED`).
- **SPEC.md (Register)**: Event creation with `is_popular` flag and registration with `is_priority_user` flag.

## Affected Files & Planned Changes
1. **`campusflow/domain.py`**
   - Update `Event` dataclass to include `is_popular: bool = False` [NEW].
2. **`campusflow/repository.py`**
   - Update SQLite `events` schema to include `is_popular BOOLEAN NOT NULL DEFAULT 0` [NEW].
   - Update `create_event` repository method to accept and persist `is_popular` [NEW].
   - Update `get_event` and `list_events` to populate `is_popular` on returned `Event` instances [NEW].
   - Add/update repository queries to support inserting a waitlisted registration at the front of the waitlist queue for an event when requested (e.g., inserting with an ID or sequence adjustment, or inserting normally and adjusting sort/queue order, or implementing `add_waitlisted_priority_registration` or modifying row insertion) [NEW].
3. **`campusflow/service.py`**
   - Update `create_event` to accept `is_popular: bool = False` [NEW].
   - Update `register` to accept `is_priority_user: bool = False` [NEW].
   - Implement business logic: if event is popular (`is_popular=True`) and full, and `is_priority_user=True`, register as `WAITLISTED` inserted at the front of the waitlist queue. Otherwise, register normally (ACTIVE if capacity permits, or WAITLISTED at back of queue).
4. **`campusflow/api.py`**
   - Update `EventCreate` model to include `is_popular: bool = False` [NEW].
   - Update `RegistrationCreate` model to include `is_priority_user: bool = False` [NEW].
   - Pass `is_popular` and `is_priority_user` to service methods [NEW].
5. **`tests/product/test_priority_waitlist.py`** [NEW]
   - Add dedicated test cases covering priority registration on popular vs non-popular events, front-of-queue placement, FIFO ordering among priority users, and capacity enforcement (`WAITLISTED` status).

## Architecture & Security Constraints
- **Architecture separation**: Business rules reside in `CampusFlowService`, HTTP parsing and validation in `api.py`, and data access / persistence in `SQLiteCampusFlowRepository`.
- **Security & data integrity**: Inputs validated via Pydantic in `api.py` and guarded in `service.py`. No stored roles or privilege escalation vulnerabilities introduced.

## Test Plan
- **Positive cases**:
  - Registering a priority user on a full popular event (`is_popular=True`) places them at the front of the waitlist (`WAITLISTED`).
  - Multiple priority users arrive in order; they maintain FIFO order among themselves at the front of the waitlist.
  - Cancellation of an active registration promotes the front waitlisted user (which is the priority user who jumped to the front).
- **Negative / Boundary cases**:
  - Registering a priority user on a full *non-popular* event (`is_popular=False`) appends them to the back of the waitlist (standard FIFO).
  - Registering a non-priority user on a full popular event appends them to the back of the waitlist behind existing priority users.
  - Priority user registration on a full event never results in `ACTIVE` status exceeding capacity.
- **Regression verification**:
  - Run existing test suite (`tests/product/test_waitlist.py`, `tests/product/test_waitlist_edge_cases.py`, etc.) to ensure no regressions in standard FIFO waitlisting or cancellation promotion.

## Deterministic Verification Commands
```bash
uv run python scripts/verify_repo.py
uv run pytest tests/product/
```

## Assumptions & Open Questions for Tech Lead
- None. All ambiguities were formally resolved by Product Owner authoritative clarification (CR-005 `02-human-clarification.md`).
