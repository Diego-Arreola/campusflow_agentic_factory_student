STATUS: PROCEED

### Context Consulted
- docs/REPO_MAP.md
- docs/REQUIREMENTS.md
- docs/SPEC.md

### Requested Outcome
Implement a waitlist mechanism for event registrations. When an event is at capacity, users must be waitlisted instead of rejected. Cancellations should trigger the automatic promotion of the first person on the waitlist to active status.

### Affected Requirements & Acceptance Criteria
- **FR-03 (Registration)**: AC-03.3 will be superseded by the new waitlist logic.
- **FR-04 (Cancellation)**: Needs to be updated to trigger automatic promotion of waitlisted users.
- **CR-001 (New ACs)**:
    - AC-CR001.1: Event capacity management remains active.
    - AC-CR001.2: Event full -> Status set to WAITLISTED.
    - AC-CR001.3: Waitlist FIFO enforcement.
    - AC-CR001.4: Cancellation promotes first waiting user.
    - AC-CR001.5: No regression of baseline event/list behavior.

### Likely Repository Areas
- `campusflow/domain.py`: Needs new `Status` (ACTIVE, WAITLISTED) or waitlist collection.
- `campusflow/service.py`: Business logic for registration and cancellation needs modification.
- `campusflow/repository.py`: Persistence for waitlist state.

### Out-of-Scope / Rejected Requests
- None.

### Ambiguities & Questions for Product Owner
- **Notification**: Should promoted users receive a notification? (Currently silent/not specified).
- **Waitlist Capacity**: Is the waitlist unlimited, or should it have a maximum size?
- **Domain State**: Does the `Registration` entity need an explicit state field, or is presence in a "waitlist" list sufficient?
