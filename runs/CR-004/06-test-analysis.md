STATUS: TESTS_READY

## Context Consulted
- `runs/CR-004/00-change-request.md`
- `docs/REQUIREMENTS.md`
- `runs/CR-004/07-verification.txt`
- `inspect_git_diff` (current product and test changes)
- `tests/product/`

## Coverage & Gap Analysis
- **AC-CR004.1 (Unknown event rejected):** Covered by `test_export_registrations_unknown_event` and API integration test (`test_api_export_endpoint` with 404 response).
- **AC-CR004.2 (Header + one row per active registration):** Covered by `test_export_registrations_success_and_order` and `test_export_registrations_zero_registrations`.
- **AC-CR004.3 (Fields correctly CSV-escaped & formula injection defense):** Covered by `test_export_registrations_csv_escaping_and_formula_injection` (testing formula injection prefixes `=`, `+`, `-`, `@`, `\t`, `\r`, quotes, commas, and newlines).
- **AC-CR004.4 / NFR-02 (Automated tests exist & pass):** Covered thoroughly in `tests/product/test_export.py` covering service and API client layers.
- **Additional Security & Boundary Cases:** Added `test_export_registrations_whitespace_owner_matching` and `test_export_registrations_unauthorized_cases` ensuring strict owner authentication and handling whitespace-padded actor IDs.

## Tests Added / Updated
- `tests/product/test_export.py`: Added comprehensive unit and integration tests covering successful CSV exports, empty registration lists, unknown events, unauthorized access attempts, CSV escaping/formula injection mitigation, whitespace owner matching, and FastAPI endpoint integration.

## Deterministic Verification Evidence
- Pytest: 145 passed, 1 xfailed in ~60s (`pytest -q`).
- Ruff check: All checks passed (0 errors, strict line length <= 100 chars enforced).

## Open Edge-Case Questions
- None. All requirements and security considerations for CR-004 are fully covered and verified.
