# Architecture

## Product

```text
FastAPI adapter
      |
      v
CampusFlowService        <- business rules
      |
      v
SQLiteCampusFlowRepository
      |
      v
SQLite
```

Rules: API does not implement business policy; Repository does not decide business policy; Service coordinates behavior.

## Factory

```text
Change Request -> Intake -> Planner -> HUMAN GATE -> Coder -> Verification
                                                   -> Reviewer + Security
                                                   -> HUMAN REVIEW
                                                   -> Fix / Re-review
                                                   -> HUMAN RELEASE
                                                   -> PR Evidence
```

The Reviewer must inspect requirements, architecture, changed code, tests, verification evidence and actual APIs/dependencies. It must not treat the Coder's own claims as proof.

## Factory State Machine (`factory-state.json`)

| Current State | Actor / Gate | Condition to Advance | Next State |
| :--- | :--- | :--- | :--- |
| `INTAKE_PENDING` | `IntakeAgent` | `STATUS: PROCEED` | `PLANNING_PENDING` |
| `INTAKE_PENDING` | `IntakeAgent` | `STATUS: HUMAN_CLARIFICATION_REQUIRED` | `AWAITING_REQUIREMENTS_CLARIFICATION` (STOP) |
| `AWAITING_REQUIREMENTS_CLARIFICATION` | **Human Gate 1 (PO)** | Decision `APPROVED` / `MODIFIED` + policy recorded | `PLANNING_PENDING` |
| `PLANNING_PENDING` | `PlannerAgent` | `STATUS: READY_FOR_HUMAN_APPROVAL` | `AWAITING_PLAN_APPROVAL` (STOP) |
| `PLANNING_PENDING` | `PlannerAgent` | `STATUS: HUMAN_CLARIFICATION_REQUIRED` | `AWAITING_REQUIREMENTS_CLARIFICATION` (STOP) |
| `AWAITING_PLAN_APPROVAL` | **Human Gate 1 (Tech Lead)** | Decision `APPROVED` / `MODIFIED` | `CODING_PENDING` |
| `CODING_PENDING` | `CoderAgent` + `TestAnalystAgent` | Code & tests written on branch | `VERIFICATION_PENDING` |
| `VERIFICATION_PENDING` | Deterministic Gate (`pytest`, `ruff`, `verify_repo`) | Exit code `0` (PASS) | `REVIEW_PENDING` |
| `VERIFICATION_PENDING` | Deterministic Gate | Any FAIL | `CODING_FIX_PENDING` |
| `CODING_FIX_PENDING` | `CoderAgent` | Fixes applied for deterministic verification failure | `VERIFICATION_PENDING` |
| `REVIEW_PENDING` | `ReviewerAgent` + `SecurityAgent` (isolated contexts) | Reports generated | `AWAITING_REVIEW_DECISIONS` (STOP) |
| `AWAITING_REVIEW_DECISIONS` | **Human Gate 2 (Human Reviewer)** | Blocking findings `ACCEPTED` / `MODIFIED` | `FIX_CYCLE_PENDING` |
| `AWAITING_REVIEW_DECISIONS` | **Human Gate 2 (Human Reviewer)** | No blocking findings left | `EVIDENCE_PENDING` |
| `FIX_CYCLE_PENDING` | `CoderAgent` | Authorized Gate 2 findings fixed (`11-fix-report.md`) | `VERIFICATION_PENDING` |
| `EVIDENCE_PENDING` | `EvidenceAgent` | `14-evidence-summary.md`, `traceability.md`, `factory-run.json` created | `AWAITING_RELEASE_DECISION` (STOP) |
| `AWAITING_RELEASE_DECISION` | **Human Gate 3 (Release Manager)** | `APPROVED` (`READY FOR HUMAN MERGE`) | `READY_FOR_HUMAN_MERGE` (Human merges manually) |
| `AWAITING_RELEASE_DECISION` | **Human Gate 3 (Release Manager)** | `MODIFIED` / `DEFERRED` (`NOT READY`) | `FIX_CYCLE_PENDING` (code fix) or `EVIDENCE_PENDING` (evidence fix) |

- Any human gate decision `REJECTED` transitions the run to `REJECTED` (terminal STOP).
- If `CODING_FIX_PENDING` or `FIX_CYCLE_PENDING` exceeds the maximum verification retry limit, the run stops and escalates to the Tech Lead.
