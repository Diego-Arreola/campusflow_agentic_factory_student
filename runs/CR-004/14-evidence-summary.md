# 14 — Run Evidence Summary: CR-004 Registration CSV Export

## Change Summary
CR-004 implements CSV export functionality for active event registrations.
- **New Exception:** `UnauthorizedError` added in `campusflow/errors.py` (mapping to HTTP 403).
- **Service Layer:** `export_registrations(event_id, actor_id)` added in `campusflow/service.py` with validation for event existence (`EventNotFoundError`), organizer authorization (`actor_id == event.owner_id`, raising `UnauthorizedError`), retrieval of active registrations in deterministic ID order, standard RFC 4180 CSV generation (`event_id,user_id`), and formula injection neutralization for cell values starting with `=`, `+`, `-`, `@`, `\t`, or `\r`.
- **API Layer:** `GET /events/{event_id}/registrations/export` endpoint added in `campusflow/api.py` accepting the `X-User-Id` header and returning `text/csv` responses.
- **Repository Support:** Updated `sqlite3.connect` in `campusflow/repository.py` with `check_same_thread=False` for thread-safe test client execution.
- **Tests:** Comprehensive test suite added in `tests/product/test_export.py`.

## Verification Summary
- **Test Results:** 145 tests passed, 1 xfailed (verification output in `runs/CR-004/07-verification.txt`).
- **Linter / Static Analysis:** Ruff lint checks passed cleanly with zero errors or warnings (`campusflow`, `tests`, `factory_app`, `scripts`).
- **Verification Status:** PASS.

## Independent Review & Security Findings
- **Review Report (`08-review-report.md`):** Status: PASS / DONE. MUST FIX count: 0. SHOULD FIX count: 0. OPTIONAL count: 0.
- **Security Report (`09-security-report.md`):** Status: CLEAR. HIGH count: 0. MEDIUM count: 0. LOW count: 0. Scanners (Ruff SAST/Bandit, Semgrep, pip-audit/OSV) executed with zero findings.

## Human Gate Decisions
- **Requirements Gate:** `APPROVED` (David Torres / Product Owner, recorded at `2026-12-03T23:04:42.833360+00:00`).
- **Plan Gate:** `APPROVED` (David Torres / Tech Lead, recorded at `2026-12-03T23:10:35.443582+00:00`).
- **Review Gate:** `APPROVED` (David Torres / Human Reviewer, recorded at `2026-12-03T23:54:14.669293+00:00`).
- **Release Gate:** `PENDING` (Awaiting final human release decision).

## Remaining Risks & Open Items
- None. All acceptance criteria, authorization requirements, security checks, and automated tests are fully implemented and verified.

## Release Recommendation
- RECOMMENDATION: READY
- Human release decision required: YES
