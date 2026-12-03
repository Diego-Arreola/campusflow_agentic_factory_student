STATUS: HUMAN_CLARIFICATION_REQUIRED

### Context Consulted
- `docs/REPO_MAP.md`
- `docs/REQUIREMENTS.md`
- `docs/SPEC.md`

### Requested Outcome
CR-003 — Duplicate Registration Bug requests preventing duplicate user registrations for the same event, ensuring that:
- First registration succeeds (AC-CR003.1).
- Duplicate registration is rejected clearly (AC-CR003.2).
- Different users can still register (AC-CR003.3).
- Regression test demonstrates the defect is fixed (AC-CR003.4).

### Affected Requirements & Acceptance Criteria
- `FR-03` / `AC-03.1`, `AC-03.2`, `AC-03.3` (Registration)
- `SPEC.md` (Register section noting the known starter gap regarding duplicate registration)
- `NFR-02` (Verification: business-rule changes require automated tests)
- `AC-CR003.1`, `AC-CR003.2`, `AC-CR003.3`, `AC-CR003.4` (CR-003 acceptance criteria)

### Likely Repository Areas
- `campusflow/service.py`
- `campusflow/domain.py`
- `campusflow/repository.py`
- `tests/`

### Out-of-Scope / Rejected Requests
- None

### Ambiguities & Questions for Product Owner
1. **Error / Rejection Mechanism**: What exact exception class, status code, or error message should be returned when a duplicate registration is attempted (e.g., `DuplicateRegistrationError`, ValueError, or HTTP 400/409)? SPEC.md mentions other specific error classes like `EventNotFoundError` and `CapacityReachedError`, but does not define the exception name or message format for duplicate registrations.
2. **Interaction with CR-001 Waitlist Behavior**: FR-03 notes that CR-001 introduced a waitlist when full. If an event is full and a user who is already registered attempts to register again, should they be blocked by the duplicate registration check before considering waitlisting, or does the duplicate check apply across all registration states (registered / waitlisted)?
