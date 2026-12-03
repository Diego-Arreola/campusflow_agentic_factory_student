# Coder Report: CR-002 — Event Modification Authorization

This report is NOT an approval.

## Change
Implemented event modification authorization rules restricting event updates strictly to the event owner or designated administrators (`admin_ids`), enforced at the service layer and exposed via API patch endpoint.

## Requirements Covered
- AC-CR002.1: Owner can modify own event.
- AC-CR002.2: Administrator can modify any event.
- AC-CR002.3: Another normal user receives clear authorization failure.
- AC-CR002.4: Authorization is enforced in Service, not only API.

## Implementation Plan
1. Added `UnauthorizedError` under `campusflow/errors.py`.
2. Added `update_event` method to `SQLiteCampusFlowRepository` in `campusflow/repository.py`.
3. Updated `CampusFlowService.__init__` to accept optional `admin_ids` set and implemented `update_event` method in `campusflow/service.py` enforcing ownership/admin checks and validating attributes.
4. Exposed `PATCH /events/{event_id}` in `campusflow/api.py` accepting `X-User-Id` header and mapping authorization and error conditions to HTTP status codes (403, 404, 400).
5. Added comprehensive test suite in `tests/product/test_event_modification.py`.

## Files Changed
- `campusflow/errors.py`
- `campusflow/repository.py`
- `campusflow/service.py`
- `campusflow/api.py`
- `tests/product/test_event_modification.py`

## Tests Added / Updated
- `tests/product/test_event_modification.py`:
  - `test_owner_can_modify_own_event`
  - `test_admin_can_modify_any_event`
  - `test_normal_user_receives_unauthorized_error`
  - `test_missing_or_blank_actor_id_unauthorized`
  - `test_update_nonexistent_event_raises_not_found`
  - `test_update_with_invalid_attributes_raises_invalid_event`
  - `test_api_event_update_authorization_and_status_codes`

## Commands Executed
- `uv run pytest -q`
- `uv run ruff check campusflow tests factory_app scripts`

## Verification Result
- All 145 product tests passed successfully.
- Ruff code formatting & linting checks passed with zero errors.

## Assumptions
- Administrators are passed as a configured set of user IDs (`admin_ids`) to `CampusFlowService`.
- Actor ID is supplied via `X-User-Id` request header for API requests.

## Known Limitations
- None.

## Self-Check
- [x] Includes the exact sentence: "This report is NOT an approval."
- [x] Self-Check contains exactly four completed checkboxes.
- [x] Lists every changed Python file under campusflow/ or tests/ in backticks.
- [x] Commits on factory/CR-002 after verification passes, then writes the report.
