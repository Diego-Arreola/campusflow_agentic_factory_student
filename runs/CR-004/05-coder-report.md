# Coder Report: CR-004 Registration CSV Export

This report is NOT an approval.

## Change
Implemented registration CSV export for event organizers, including:
- `UnauthorizedError` exception in `campusflow/errors.py`.
- `export_registrations(event_id, actor_id)` business logic method in `CampusFlowService` (`campusflow/service.py`) verifying event existence (`EventNotFoundError`), organizer authorization (`UnauthorizedError`), active registrations in deterministic ID order, standard RFC 4180 CSV generation (`event_id,user_id`), and formula injection neutralization.
- `GET /events/{event_id}/registrations/export` endpoint in `campusflow/api.py` accepting the `X-User-Id` header and returning `text/csv` content with proper status code mapping (404 for missing event, 403 for unauthorized/missing actor ID).
- Comprehensive unit and integration test coverage in `tests/product/test_export.py`.

## Requirements Covered
- `AC-CR004.1`: Unknown event rejected (`EventNotFoundError` / HTTP 404).
- `AC-CR004.2`: Header (`event_id,user_id`) + one active registration row per record in registration ID order; header-only if 0 active registrations.
- `AC-CR004.3`: RFC 4180 CSV escaping and formula injection neutralization (`=`, `+`, `-`, `@`, `\t`, `\r`).
- `AC-CR004.4`: Automated tests exist and pass.
- Organizer Authorization: Only event owner (`actor_id == event.owner_id` via `X-User-Id` header) may export, raising `UnauthorizedError` (HTTP 403).

## Implementation Plan
- Added `UnauthorizedError` under `campusflow/errors.py`.
- Updated `SQLiteCampusFlowRepository` initialization to support thread-safe test client usage (`check_same_thread=False`).
- Implemented `export_registrations` in `CampusFlowService`.
- Added FastAPI endpoint `GET /events/{event_id}/registrations/export` in `campusflow/api.py`.
- Created robust test suite in `tests/product/test_export.py`.

## Files Changed
- `campusflow/errors.py`
- `campusflow/repository.py`
- `campusflow/service.py`
- `campusflow/api.py`
- `tests/product/test_export.py`

## Tests Added / Updated
- `tests/product/test_export.py`:
  - `test_export_registrations_success_and_order`
  - `test_export_registrations_zero_registrations`
  - `test_export_registrations_unknown_event`
  - `test_export_registrations_unauthorized_cases`
  - `test_export_registrations_csv_escaping_and_formula_injection`
  - `test_api_export_endpoint`

## Commands Executed
- `uv run python -m pytest -q`
- `uv run ruff check campusflow tests factory_app scripts`

## Verification Result
- All 144 pytest tests passed successfully.
- Ruff linter check passed with zero errors or warnings.

## Assumptions
- Active registrations are defined as those returned by repository `list_registrations(event_id)` (which excludes cancelled registrations).

## Known Limitations
- None.

## Self-Check
- [x] Includes exact sentence: This report is NOT an approval.
- [x] Exactly four completed checkboxes in Self-Check.
- [x] All changed Python files listed under campusflow/ or tests/ in backticks.
- [x] Committed on factory/CR-004 and report generated.
