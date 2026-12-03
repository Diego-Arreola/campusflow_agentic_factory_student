SECURITY_STATUS: CLEAR

## Security Review Context
The change request implements a waitlist mechanism for event registrations. When an event reaches capacity, new registrations are marked as `WAITLISTED`. When an active registration is cancelled, the oldest `WAITLISTED` registration is promoted to `ACTIVE`.

## Deterministic Scanner Outputs
- SAST (ruff/bandit): No findings.
- SCA (pip-audit): No findings.
- Secrets/Patterns (gitleaks): No findings.
- Semgrep: No findings.

## Findings
None. The implementation correctly uses parameterized queries in `SQLiteCampusFlowRepository` to prevent SQL injection, and the logic in `CampusFlowService` correctly handles the state transitions.

## Prompt-Injection & Permission Check
No evidence of prompt injection or unauthorized access patterns. The changes are confined to domain logic and database interactions within the existing service architecture.

## Summary
HIGH count: 0
MEDIUM count: 0
LOW count: 0
Human decision required: YES
