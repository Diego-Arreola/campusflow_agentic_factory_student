| Requirement / Acceptance Criterion | Implementation Files | Tests | Verification Evidence | Review / Security Status | Human Gate Decisions |
| :--- | :--- | :--- | :--- | :--- | :--- |
| AC-CR001.1: below capacity active | `campusflow/service.py` | `tests/product/test_service.py` | PASS | APPROVED | PLAN/REV APPROVED |
| AC-CR001.2: full event -> WAITLISTED | `campusflow/repository.py`, `campusflow/service.py` | `tests/product/test_waitlist.py` | PASS | APPROVED | PLAN/REV APPROVED |
| AC-CR001.3: waitlist is FIFO | `campusflow/repository.py` | `tests/product/test_waitlist_edge_cases.py` | PASS | APPROVED | PLAN/REV APPROVED |
| AC-CR001.4: cancellation promotes first | `campusflow/service.py` | `tests/product/test_waitlist.py` | PASS | APPROVED | PLAN/REV APPROVED |
| AC-CR001.5: no regression | `campusflow/` | `tests/product/test_service.py` | PASS | APPROVED | PLAN/REV APPROVED |
