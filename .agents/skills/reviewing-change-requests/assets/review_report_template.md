# Independent Review Report - <CR-ID>

## Review Context

Change ID: <CR-ID>
Mode: review
Base commit:
Reviewer agent: ReviewerAgent

## Review Contract

- Requirements / AC in scope: AC-XX.X
- Expected dependency flow: API -> Service -> Repository
- Business-rule location: campusflow/service.py
- Protected boundaries: campusflow/api.py only delegates

## Requirements Reviewed

- AC-XX.X: what the diff is expected to satisfy.

## Verification Evidence Reviewed

- `runs/<CR-ID>/07-verification.txt`: PASS.

## Findings

### RF-01 - MUST FIX

Category: example
Requirement / AC: AC-XX.X
File / Line: `campusflow/service.py:1`
Evidence: one-sentence quote or description of the exact diff/code.
Problem: what is wrong, concretely.
Risk: what breaks if this ships as-is.
Recommended next step: what the Coder should do in `findings_fix` mode.

## Missing Evidence / Open Questions

- None, or what still needs to be inspected before a finding can be raised.

## Summary

MUST FIX count: 1
SHOULD FIX count: 0
OPTIONAL count: 0

Human decision required: YES
