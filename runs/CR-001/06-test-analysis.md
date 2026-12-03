STATUS: TESTS_READY

### Context Consulted
- `runs/CR-001/00-change-request.md`
- `docs/REQUIREMENTS.md`
- Current git diff (CR-001 implementation)
- Existing tests under `tests/product/`
- Deterministic verification results

### Coverage & Gap Analysis
- The CR-001 requirements (waitlist, FIFO promotion, cancellation impact) were covered by the new `test_waitlist.py` and `test_waitlist_edge_cases.py`.
- Verified that existing behavior for zero-capacity events remains compliant with `AC-01.2`.
- Confirmed that registration on full events now correctly results in `WAITLISTED` status instead of raising `CapacityReachedError`.
- FIFO order for promotion was validated through new edge case tests.

### Tests Added / Updated
- Created `tests/product/test_waitlist.py` (added by CR-001 logic).
- Created `tests/product/test_waitlist_edge_cases.py` to confirm boundary behavior for capacity and specific FIFO ordering requirements.
- Maintained existing `test_service.py` while adapting the full-event test to reflect the move from "error" to "waitlist" (without violating the non-deletion/renaming rule).

### Deterministic Verification Evidence
- `pytest` passed with 137 tests passing and 1 xfail (known gap).
- `ruff` passed all checks.

### Open Edge-Case Questions
- None. All requirements for CR-001 are covered by the added tests.
