# Implementation Rules

## Layers (NFR-01)

Dependency direction is fixed: `API -> Service -> Repository`.

- `campusflow/api.py` only adapts HTTP to the Service. It never decides a
  business rule itself (duplicate checks, capacity limits, authorization).
- `campusflow/service.py` is where business rules live. Any new rule from
  a Change Request's AC belongs here.
- `campusflow/repository.py` only persists. It never decides policy; it
  stores and retrieves what the Service tells it to.
- `campusflow/domain.py` holds entities and value objects, not behavior
  that depends on external state.

A plan that asks for business logic in the API or Repository layer is a
plan to flag, not to implement as written; stop with
`change_outside_approved_scope` and escalate rather than silently
relocating it.

## Change discipline

- Touch only the files the approved plan names, plus the tests for the AC
  it covers. Reading or editing outside that scope is scope drift, even if
  it looks like a related improvement.
- `verification_fix` mode touches only what `07-verification.txt` names.
  `findings_fix` mode touches only findings marked ACCEPTED or MODIFIED in
  `10-human-review-decisions.md`. Neither mode is an invitation to also
  refactor nearby code.
- Never add a dependency. If the plan appears to need one, stop with
  `needs_forbidden_path_or_dependency`.
- Keep `ruff check` clean at line-length 100 for every file touched.

## Test rules (NFR-02)

- Every AC in the plan needs at least one test under
  `tests/product/**/*.py` (never `conftest.py`).
- Never delete or rename an existing `test_*` function, and never add
  `@pytest.mark.skip`, `skipif`, or `xfail` to make a failure go away -
  `write_test_file` denies both outright.
- Removing a pre-existing strict `xfail` is allowed only when the plan
  explicitly targets that defect (its own test function stays; only the
  marker goes).
- A test that passes without exercising the AC it claims to cover is a
  defect in the report, not a shortcut: say so in Known Limitations rather
  than claiming coverage you do not have.

## Honesty in the report

- "Files Changed" must match the real `git diff` against the run's
  `base_commit` - the validator checks this, but write it accurately the
  first time.
- "Verification Result" states the actual exit codes/output of the last
  run, not an assumption that it would pass.
- "Assumptions" and "Known Limitations" are required, not optional
  boilerplate: if nothing applies, say so explicitly rather than omitting
  the section.
- The report is evidence for a human and for the Reviewer, who will never
  see this Skill's instructions or the Coder's reasoning - only the facts
  in the report and the real diff. Do not write anything here you would
  not want checked against the code.
