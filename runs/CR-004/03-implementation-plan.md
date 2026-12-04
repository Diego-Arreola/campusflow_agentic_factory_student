# STATUS: READY_FOR_HUMAN_APPROVAL

## Context Consulted
- `docs/ARCHITECTURE.md`
- `docs/SPEC.md`
- `change_requests/CR-004-csv-export.md`
- `campusflow/domain.py`
- `campusflow/errors.py`
- `campusflow/repository.py`
- `campusflow/service.py`
- `campusflow/api.py`
- `tests/product/test_service.py`
- `tests/product/test_known_gaps.py`

## Scope & Out-of-Scope Boundaries
### In-Scope
- Implementing `UnauthorizedError` [NEW] exception in `campusflow/errors.py`.
- Implementing `export_registrations(event_id, actor_id)` [NEW] method in `CampusFlowService` in `campusflow/service.py` with the following business rules:
  1. Verify event exists (`EventNotFoundError` if missing, HTTP 404).
  2. Verify authorization (`actor_id == event.owner_id`, raise `UnauthorizedError` if missing or unauthorized, HTTP 403).
  3. Retrieve active registrations for the event from repository in deterministic registration ID order.
  4. Format output as CSV with strictly two columns `'event_id,user_id'`, header-only when zero active registrations.
  5. Apply Python `csv` module (RFC 4180 escaping) and formula injection neutralization for cell values starting with `=`, `+`, `-`, `@`, tab (`\t`), or carriage return (`\r`) by prefixing with a single quote (`'`).
- Exposing `GET /events/{event_id}/registrations/export` [NEW] endpoint in `campusflow/api.py` accepting an `X-User-Id` header (via `Header(...)`), calling the service method, catching errors (`UnauthorizedError` -> HTTP 403, `EventNotFoundError` -> HTTP 404), and returning `Response(content=..., media_type="text/csv")`.
- Automated unit and API integration tests covering all requirements and edge cases.

### Out-of-Scope
- Exporting waitlisted or cancelled registrations.
- Including secrets or unrelated user data.
- Modifying general event creation or registration logic beyond CR-004 requirements.

## Requirements / Acceptance Criteria Covered
- `FR-01` / `FR-02` / `FR-03` (Event management and registration export)
- `NFR-01` (Architecture: Business rules in Service; API -> Service -> Repository dependency direction)
- `NFR-02` (Automated testing requirement)
- CR-004 Acceptance Criteria:
  - `AC-CR004.1`: Unknown event rejected (`EventNotFoundError` -> HTTP 404).
  - `AC-CR004.2`: Header (`event_id,user_id`) + one active registration row per record in registration ID order; header-only if 0 active registrations.
  - `AC-CR004.3`: RFC 4180 CSV escaping and formula injection neutralization.
  - `AC-CR004.4`: Automated tests exist and pass.
  - Organizer Authorization: Only event owner (`actor_id == event.owner_id` via `X-User-Id` header) may export, raising `UnauthorizedError` (HTTP 403) when missing or unauthorized.

## Affected Files & Planned Changes
1. `campusflow/errors.py`
   - Add `UnauthorizedError(CampusFlowError)` [NEW].
2. `campusflow/service.py`
   - Add `export_registrations(self, event_id: int, actor_id: str | None) -> str` [NEW]:
     - Look up event via `self.repository.get_event(event_id)`. If `None`, raise `EventNotFoundError`.
     - Check authorization: if `not actor_id` or `actor_id != event.owner_id`, raise `UnauthorizedError`.
     - Fetch active registrations (`self.repository.list_registrations(event_id)`).
     - Format CSV using Python `csv` module with a `io.StringIO` buffer, writing header `["event_id", "user_id"]`, then each registration row.
     - Implement formula injection neutralization helper [NEW]: if a cell value starts with any of `=`, `+`, `-`, `@`, `\t`, `\r`, prepend `'`.
3. `campusflow/api.py`
   - Add `GET /events/{event_id}/registrations/export` [NEW] endpoint:
     - Accepts `x_user_id: str | None = Header(default=None, alias="X-User-Id")`.
     - Calls `service.export_registrations(event_id, x_user_id)`.
     - Catches `EventNotFoundError` (HTTP 404) and `UnauthorizedError` (HTTP 403).
     - Returns FastAPI `Response(content=csv_data, media_type="text/csv")`.
4. `tests/product/test_service.py` and/or `tests/product/test_export.py` [NEW]
   - Add comprehensive tests for successful export (owner authorization, CSV format, header-only for zero registrations, deterministic registration id order).
   - Add negative tests for unknown event (`EventNotFoundError` / HTTP 404).
   - Add negative/boundary tests for unauthorized callers (missing `X-User-Id` or mismatching `owner_id`, raising `UnauthorizedError` / HTTP 403).
   - Add test cases for CSV escaping and formula injection neutralization (e.g. user_id starting with `=`, `-`, etc.).

## Architecture & Security Constraints
- **Layering:** API adapter (`api.py`) handles HTTP transport and headers (`X-User-Id`), Service (`service.py`) enforces authorization and business policy (`UnauthorizedError`, `EventNotFoundError`), Repository (`repository.py`) handles persistence.
- **Security:** Strict authorization check (`actor_id == event.owner_id`) prevents unauthorized data access; formula injection neutralization prevents spreadsheet macro execution.

## Test Plan
- **Positive Test Cases:**
  - Organizer exports registrations for their event with multiple active registrations -> returns valid CSV with header `event_id,user_id` and correct rows in registration ID order.
  - Organizer exports registrations for an event with zero active registrations -> returns header-only CSV (`event_id,user_id\n`).
  - CSV escaping & formula injection neutralization: registration with user_id containing commas, quotes, or starting with `=`, `+`, `-`, `@`, `\t`, `\r` is correctly escaped and neutralized.
- **Negative Test Cases:**
  - Export with unknown event ID -> raises `EventNotFoundError` (HTTP 404).
  - Export with missing `X-User-Id` header -> raises `UnauthorizedError` (HTTP 403).
  - Export with non-owner `X-User-Id` header -> raises `UnauthorizedError` (HTTP 403).
- **Regression Cases:**
  - Existing event creation, listing, registration, and cancellation tests continue to pass without regression.

## Deterministic Verification Commands
```bash
uv run python scripts/verify_repo.py
uv run pytest
```

## Assumptions & Open Questions for Tech Lead
- None. Authoritative Product Owner clarification fully resolved all prior ambiguities.
