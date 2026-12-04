STATUS: HUMAN_CLARIFICATION_REQUIRED

## Context Consulted
- docs/REPO_MAP.md
- docs/REQUIREMENTS.md
- docs/SPEC.md
- change_requests/CR-005-ambiguous-priority.md

## Requested Outcome
Implement priority access for certain users when joining popular events.

## Affected Requirements & Acceptance Criteria
- FR-03 (Registration)
- SPEC.md (Register)

## Likely Repository Areas
- `campusflow/domain.py`
- `campusflow/service.py`
- `campusflow/repository.py`

## Out-of-Scope / Rejected Requests
- None

## Ambiguities & Questions for Product Owner
1. Which specific users or user roles are entitled to priority access?
2. How is a "popular event" defined (e.g., threshold capacity, registration count, or explicit organizer flag)?
3. How is priority calculated or ranked among competing users?
4. How do priority access and ties interact with existing waitlist and capacity rules (FR-03 / AC-03.3)?
