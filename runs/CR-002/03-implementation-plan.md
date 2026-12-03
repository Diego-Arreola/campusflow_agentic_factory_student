STATUS: READY_FOR_HUMAN_APPROVAL

# Implementation Plan: CR-002 - Event Modification Authorization

## Context Consulted
- `docs/ARCHITECTURE.md`
- `docs/SPEC.md`
- `campusflow/domain.py`
- `campusflow/errors.py`
- `campusflow/repository.py`
- `campusflow/service.py`
- `campusflow/api.py`
- `tests/product/test_service.py`
- `runs/CR-002/02-human-clarification.md`

## Scope & Out-of-Scope Boundaries
- **In-Scope:**
  - Adding `UnauthorizedError` [NEW] under `campusflow/errors.py`.
  - Adding `update_event(event_id: int, title: str, capacity: int) -> Event` [NEW] to `SQLiteCampusFlowRepository` in `campusflow/repository.py`.
  - Updating `CampusFlowService.__init__(self, repository, admin_ids: set[str] | None = None)` [NEW/MODIFIED] and adding `CampusFlowService.update_event(self, event_id: int, actor_id: str | None, title: str, capacity: int) -> Event` [NEW] in `campusflow/service.py`.
  - Exposing `PATCH /events/{event_id}` in `campusflow/api.py` [NEW] accepting `title` and `capacity` in request body, reading `X-User-Id` header for `actor_id`, and handling `UnauthorizedError` (HTTP 403), `EventNotFoundError` (HTTP 404), and `InvalidEventError` / `CampusFlowError` (HTTP 400).
  - Writing comprehensive tests for authorization matrix, service methods, repository updates, and FastAPI endpoints.
- **Out-of-Scope:**
  - Modifying `docs/SPEC.md` or `docs/REQUIREMENTS.md`.
  - Client-supplied payload fields for roles/permissions (`is_admin`, `role`, etc.).
  - RBAC tables or database storage for admins.

## Requirements / Acceptance Criteria Covered
- **FR-01 (Events) & CR-002:** Event modification authorized only for event owner or configured administrators.
- **NFR-01 (Architecture):** All business and authorization rules implemented in `CampusFlowService`.
- **AC-CR002.1 - AC-CR002.4:** Access control matrix, authorization failure mapping (HTTP 403), immutable event `id` and `owner_id`.

## Affected Files & Planned Changes

1. **`campusflow/errors.py`**
   - Add `UnauthorizedError(CampusFlowError)` [NEW].

2. **`campusflow/repository.py`**
   - Add `update_event(self, event_id: int, title: str, capacity: int) -> Event` [NEW] method to `SQLiteCampusFlowRepository` which updates `title` and `capacity` for the given `event_id` in the database and returns the updated `Event` (or raises `EventNotFoundError` if event does not exist).

3. **`campusflow/service.py`**
   - Update `CampusFlowService.__init__(self, repository, admin_ids: set[str] | None = None)` [MODIFIED] to accept optional `admin_ids` (defaulting to empty set `set()`).
   - Add `update_event(self, event_id: int, actor_id: str | None, title: str, capacity: int) -> Event` [NEW] method:
     - Check event existence via repository `get_event(event_id)`. If missing, raise `EventNotFoundError`.
     - Normalize / validate `actor_id`: if `actor_id` is `None`, empty/whitespace, or neither matches `event.owner_id` nor is in `admin_ids`, raise `UnauthorizedError`.
     - Validate `title` (non-empty after stripping) and `capacity` (`> 0`), raising `InvalidEventError` if invalid.
     - Delegate to `repository.update_event(event_id, title.strip(), capacity)`.

4. **`campusflow/api.py`**
   - Define Pydantic request model `EventUpdate(BaseModel)` [NEW] with `title: str` and `capacity: int = Field(gt=0)`.
   - Add `patch("/events/{event_id}")` endpoint [NEW] reading optional `x_user_id: str | None = Header(default=None, alias="X-User-Id")`.
   - Delegate to `service.update_event(event_id, x_user_id, payload.title, payload.capacity)`.
   - Add exception handlers/try-except block mapping `UnauthorizedError` -> `HTTPException(403, str(exc))`, `EventNotFoundError` -> `HTTPException(404, str(exc))`, and `InvalidEventError` / `CampusFlowError` -> `HTTPException(400, str(exc))`.

5. **`tests/product/test_service.py` and `tests/product/test_api.py` [NEW]`**
   - Add unit and integration tests covering:
     - Owner update (ALLOW)
     - Configured admin update (ALLOW)
     - Non-owner normal user update (DENY -> `UnauthorizedError` / HTTP 403)
     - Missing / blank actor ID update (DENY -> `UnauthorizedError` / HTTP 403)
     - Unknown event update (HTTP 404 / `EventNotFoundError`)
     - Invalid title/capacity update (HTTP 400 / `InvalidEventError`)
     - Immutable `id` and `owner_id` verification.

## Architecture & Security Constraints
- Business logic and authorization check strictly reside in `CampusFlowService`.
- Repository handles pure persistence (`update_event`).
- API layer acts strictly as protocol adapter (FastAPI header reading, status code mapping).
- No trust in client payloads for privilege escalation (roles/admin flags ignored; only trusted `admin_ids` collection and persisted `owner_id` used).

## Test Plan
- **Positive Cases:**
  - Event owner updates event title/capacity successfully.
  - Configured admin (`admin_ids={"admin01"}`) updates event title/capacity successfully.
- **Negative & Boundary Cases:**
  - Non-owner user (`bob`) attempts update -> raises `UnauthorizedError` / HTTP 403.
  - Missing (`None`) or blank (`""`) actor ID attempts update -> raises `UnauthorizedError` / HTTP 403.
  - Updating non-existent event ID -> raises `EventNotFoundError` / HTTP 404.
  - Updating with empty title or non-positive capacity -> raises `InvalidEventError` / HTTP 400.
- **Regression Cases:**
  - Existing service creation, event listing, registration, and cancellation tests continue to pass without regression.

## Deterministic Verification Commands
```bash
uv run python scripts/verify_repo.py
uv run pytest tests/product/test_service.py
uv run pytest
```

## Assumptions & Open Questions for Tech Lead
- None. All ambiguities resolved by Product Owner clarification.
