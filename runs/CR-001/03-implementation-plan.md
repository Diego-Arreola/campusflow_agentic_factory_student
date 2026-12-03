STATUS: READY_FOR_HUMAN_APPROVAL

### Context Consulted
- `docs/ARCHITECTURE.md`
- `docs/SPEC.md`
- `campusflow/domain.py`: `Event`, `Registration`
- `campusflow/repository.py`: `SQLiteCampusFlowRepository` methods
- `campusflow/service.py`: `CampusFlowService` logic
- `tests/product/test_service.py`: Existing registration/cancellation tests

### Scope & Out-of-Scope Boundaries
- **Scope**: Implement waitlist (WAITLISTED state) when capacity is full. Automatic promotion on cancellation.
- **Out-of-Scope**: Changing existing database schema in a way that breaks existing queries. Managing waitlist limits (unlimited waitlist size for now as per requirements). Notifications (not defined).

### Requirements / Acceptance Criteria Covered
- **AC-CR001.1**: Event capacity management maintained.
- **AC-CR001.2**: Capacity reach results in `WAITLISTED` status.
- **AC-CR001.3**: FIFO waitlist enforcement.
- **AC-CR001.4**: Cancellation promotes first-in-line user.
- **AC-CR001.5**: Regression-free existing event/registration flow.

### Affected Files & Planned Changes
- `campusflow/domain.py`: 
    - [NEW] Add `RegistrationStatus` enum (ACTIVE, WAITLISTED).
    - [NEW] Update `Registration` dataclass to include `status: RegistrationStatus`.
- `campusflow/repository.py`:
    - [NEW] Update `_create_schema` to add `status` column to `registrations` table (with default 'ACTIVE').
    - [NEW] Update `add_registration` to accept/persist status.
    - [NEW] Add `get_oldest_waitlisted(event_id)` query.
    - [NEW] Add `promote_waitlisted(user_id, event_id)` update.
    - [NEW] Update existing queries to account for status where appropriate.
- `campusflow/service.py`:
    - Update `register`: Check capacity; if full, set status to `WAITLISTED`, else `ACTIVE`.
    - Update `cancel`: Remove record; query `get_oldest_waitlisted` and update status of that record to `ACTIVE`.

### Test Plan
- **Positive**: Registration succeeds for capacity; registration adds to waitlist when full; cancellation promotes waitlisted to active.
- **Negative**: Cancellation of non-existent registration remains an error.
- **Boundary**: Registration at exact capacity; registration at exact capacity + 1 (waitlist); removal of waitlisted person; multiple promotions (cancellation chain).
- **Regression**: Validate existing `test_create_and_list_event` and registration capacity tests.

### Deterministic Verification Commands
```bash
# Verify repo structure
uv run python scripts/verify_repo.py

# Run functional tests
uv run pytest tests/product/test_service.py

# Run new waitlist tests (to be created)
uv run pytest tests/product/test_waitlist_edge_cases.py
```

### Assumptions & Open Questions for Tech Lead
1. **Waitlist Persistence**: I am assuming adding a `status` column to the existing `registrations` table is the most architecture-compliant way to track waitlist state.
2. **Notification Policy**: Since the requirements don't specify how waitlisted users are notified, the system will silently promote them (status change only).
3. **Waitlist Capacity**: Assuming no hard limit on waitlist size.
