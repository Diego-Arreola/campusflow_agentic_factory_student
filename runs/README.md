# Factory Run Evidence

Recommended run structure:

Artifact names are centralized in `factory_app/artifacts.py`; this list must
stay in sync with it and with `docs/ARCHITECTURE.md`.

```text
runs/CR-001/
  factory-state.json
  00-change-request.md
  01-intake-report.md
  human-requirements-decision.json
  03-implementation-plan.md
  human-plan-decision.json
  05-coder-report.md
  07-verification.txt
  08-review-report.md
  09-security-scans.json
  09-security-report.md
  human-review-decision.json
  10-human-review-decisions.md
  11-fix-report.md
  12-re-verification.txt
  13-re-review.md
  human-release-decision.json
  14-evidence-summary.md
  traceability.md
  factory-run.json
  tool-calls.jsonl
```
