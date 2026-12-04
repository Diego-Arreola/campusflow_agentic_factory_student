STATUS: HUMAN_CLARIFICATION_REQUIRED

### Context Consulted
- `docs/REPO_MAP.md`
- `docs/REQUIREMENTS.md`
- `docs/SPEC.md`
- `change_requests/CR-004-csv-export.md`

### Requested Outcome
Enable organizers to export active event registrations as a CSV format via new functionality supporting CR-004 requirements (unknown event rejection, header + one active registration row per record, CSV escaping, automated tests, exclusion of secrets/unrelated user data).

### Affected Requirements & Acceptance Criteria
- `FR-01` / `FR-02` / `FR-03` (Event management and registration)
- `NFR-01` (Architecture: Business rules in Service; API -> Service -> Repository dependency direction)
- `NFR-02` (Verification: Business-rule changes require automated tests)
- `NFR-03` / `NFR-04` (Security & Evidence)
- New Acceptance Criteria introduced by CR-004:
  - `AC-CR004.1`: unknown event is rejected.
  - `AC-CR004.2`: header + one row per active registration.
  - `AC-CR004.3`: fields are correctly CSV-escaped.
  - `AC-CR004.4`: automated tests exist.

### Likely Repository Areas
- `campusflow/domain.py`
- `campusflow/repository.py`
- `campusflow/service.py`
- `campusflow/api.py`
- `tests/`

### Out-of-Scope / Rejected Requests
- Exporting waitlisted or cancelled registrations (CR-004 explicitly specifies "active event registrations").
- Including secrets or unrelated user data.

### Ambiguities & Questions for Product Owner
1. **Authorization / Organizer Role Validation:** CR-004 states "An organizer can export active event registrations as CSV", but `REQUIREMENTS.md` and `SPEC.md` do not define an organizer authentication or authorization role check mechanism (aside from `owner identifier` on event creation in `FR-01`). Should export verify that the caller is the specific event owner/organizer, or is any caller permitted?
2. **CSV Fields / Schema Definition:** What exact column headers and fields constitute a registration row in the CSV output (e.g., registration ID, user ID/username, registration timestamp, status)?
3. **Error Type / Handling:** What specific exception or error response should be returned when an unknown event is rejected during CSV export (referencing AC-CR004.1)?
