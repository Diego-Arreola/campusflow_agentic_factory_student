from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from factory_app import artifacts, orchestrator, tools_coder


def _write_state(
    repo: Path,
    change_id: str,
    *,
    status: str,
    requirements: str = "PENDING",
    plan: str = "PENDING",
    iterations: int = 0,
) -> Path:
    run_dir = repo / "runs" / change_id
    run_dir.mkdir(parents=True, exist_ok=True)
    state = {
        "change_id": change_id,
        "status": status,
        "human_gates": {
            "requirements": requirements,
            "plan": plan,
            "review": "PENDING",
            "release": "PENDING",
        },
        "verification": "NOT_RUN",
        "review": "NOT_RUN",
        "security": "NOT_RUN",
        "iterations": iterations,
        "history": [],
    }
    path = run_dir / artifacts.FACTORY_STATE
    path.write_text(json.dumps(state, indent=2), encoding="utf-8")
    return path


def _write_gate_decision(
    repo: Path,
    change_id: str,
    gate: str,
    decision: str,
    recorded_by: str = "David Torres / Tech Lead",
    reason: str = "Approved in unit test",
) -> Path:
    run_dir = repo / "runs" / change_id
    run_dir.mkdir(parents=True, exist_ok=True)
    payload = {
        "change_id": change_id,
        "gate": gate,
        "decision": decision,
        "reason": reason,
        "recorded_by": recorded_by,
    }
    path = run_dir / artifacts.human_gate_decision_filename(gate)
    path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return path


def _mock_review_stage(
    monkeypatch: pytest.MonkeyPatch,
    *,
    security_result: dict | None = None,
) -> None:
    monkeypatch.setattr(orchestrator, "_run_reviewer", lambda change_id: True)
    monkeypatch.setattr(
        orchestrator,
        "_run_security",
        lambda change_id: security_result
        or {
            "status": "CLEAR",
            "execution_ok": True,
            "gitleaks_completed": True,
            "findings": [],
            "report_written": True,
            "blocking_finding_ids": [],
            "errors": [],
        },
    )


def _init_git_repo(repo: Path) -> None:
    repo.mkdir(parents=True, exist_ok=True)
    (repo / "README.md").write_text("# test repo\n", encoding="utf-8")
    (repo / "campusflow").mkdir(exist_ok=True)
    (repo / "campusflow" / "service.py").write_text("x = 1\n", encoding="utf-8")
    for cmd in (
        ["git", "init"],
        ["git", "config", "user.email", "test@example.com"],
        ["git", "config", "user.name", "Factory Test"],
        ["git", "config", "commit.gpgsign", "false"],
        ["git", "add", "."],
        ["git", "commit", "-m", "initial"],
    ):
        subprocess.run(cmd, cwd=repo, check=True, capture_output=True, text=True)


def test_gate1_blocks_coder_when_plan_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(tmp_path, "CR-001", status="AWAITING_PLAN_APPROVAL", plan="PENDING")

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("Coder/branch must never run before Gate 1 approval")

    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", forbidden)
    monkeypatch.setattr(orchestrator, "_run_coder", forbidden)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "AWAITING_PLAN_APPROVAL"


def test_gate1_blocks_when_decision_json_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(tmp_path, "CR-001", status="AWAITING_PLAN_APPROVAL", plan="APPROVED")

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("Coder must not run without human-plan-decision.json")

    monkeypatch.setattr(orchestrator, "_run_coder", forbidden)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "AWAITING_PLAN_APPROVAL"


def test_gate1_rejected_stops_in_terminal_rejected_state(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(tmp_path, "CR-001", status="AWAITING_PLAN_APPROVAL", plan="REJECTED")
    _write_gate_decision(tmp_path, "CR-001", "plan", "REJECTED")

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("Coder must not run after REJECTED gate decision")

    monkeypatch.setattr(orchestrator, "_run_coder", forbidden)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "REJECTED"


def test_gate1_approved_advances_through_coder_and_test_analyst_to_review_pending(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(tmp_path, "CR-001", status="AWAITING_PLAN_APPROVAL", plan="APPROVED")
    _write_gate_decision(
        tmp_path,
        "CR-001",
        "plan",
        "APPROVED",
        recorded_by="David Torres / Tech Lead",
    )

    coder_modes: list[str] = []

    def fake_coder(change_id: str, mode: str) -> str:
        coder_modes.append(mode)
        report_path = tmp_path / "runs" / change_id / artifacts.CODER_REPORT
        report_path.write_text("# Coder report\n", encoding="utf-8")
        return "done"

    def fake_verify(
        change_id: str, filename: str = artifacts.VERIFICATION
    ) -> tuple[bool, str]:
        return True, "VERIFY_REPO: PASS"

    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", lambda cid, st: st)
    monkeypatch.setattr(orchestrator, "_run_coder", fake_coder)
    monkeypatch.setattr(orchestrator, "_run_verification", fake_verify)
    monkeypatch.setattr(orchestrator, "_run_test_analyst", lambda cid: "TESTS_READY")
    _mock_review_stage(monkeypatch)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "AWAITING_REVIEW_DECISIONS"
    assert final_state["verification"] == "PASS"
    assert final_state["security"] == "PASS"
    assert final_state["human_gates"]["requirements"] == "NOT_REQUIRED"
    assert coder_modes == ["implement"]
    assert any("David Torres / Tech Lead" in h["note"] for h in final_state["history"])


def test_verification_failure_retries_and_escalates_after_max_iterations(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(
        tmp_path,
        "CR-001",
        status="CODING_PENDING",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
    )

    coder_modes: list[str] = []

    def fake_coder(change_id: str, mode: str) -> str:
        coder_modes.append(mode)
        report_path = tmp_path / "runs" / change_id / artifacts.CODER_REPORT
        report_path.write_text("# Coder report\n", encoding="utf-8")
        return "attempted"

    def fake_verify(
        change_id: str, filename: str = artifacts.VERIFICATION
    ) -> tuple[bool, str]:
        return False, "VERIFY_REPO: FAIL"

    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", lambda cid, st: st)
    monkeypatch.setattr(orchestrator, "_run_coder", fake_coder)
    monkeypatch.setattr(orchestrator, "_run_verification", fake_verify)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "HUMAN_ESCALATION_REQUIRED"
    assert final_state["iterations"] == orchestrator.MAX_CODING_ITERATIONS
    assert coder_modes == ["implement", "verification_fix", "verification_fix"]


def test_missing_coder_report_triggers_fix_loop_even_if_verification_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(
        tmp_path,
        "CR-001",
        status="CODING_PENDING",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
    )

    coder_modes: list[str] = []

    def fake_coder(change_id: str, mode: str) -> str:
        coder_modes.append(mode)
        if mode == "verification_fix":
            report_path = tmp_path / "runs" / change_id / artifacts.CODER_REPORT
            report_path.write_text("# Coder report\n", encoding="utf-8")
        return "ok"

    def fake_verify(
        change_id: str, filename: str = artifacts.VERIFICATION
    ) -> tuple[bool, str]:
        return True, "VERIFY_REPO: PASS"

    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", lambda cid, st: st)
    monkeypatch.setattr(orchestrator, "_run_coder", fake_coder)
    monkeypatch.setattr(orchestrator, "_run_verification", fake_verify)
    monkeypatch.setattr(orchestrator, "_run_test_analyst", lambda cid: "TESTS_READY")
    _mock_review_stage(monkeypatch)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "AWAITING_REVIEW_DECISIONS"
    assert coder_modes == ["implement", "verification_fix"]


def test_test_analyst_failure_returns_to_coder_fix_then_passes(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(
        tmp_path,
        "CR-001",
        status="TEST_ANALYSIS_PENDING",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
    )

    coder_modes: list[str] = []
    outcomes = iter([False, True, True])

    def fake_coder(change_id: str, mode: str) -> str:
        coder_modes.append(mode)
        report_path = tmp_path / "runs" / change_id / artifacts.CODER_REPORT
        report_path.write_text("# Coder report\n", encoding="utf-8")
        return "fixed"

    def fake_verify(
        change_id: str, filename: str = artifacts.VERIFICATION
    ) -> tuple[bool, str]:
        ok = next(outcomes)
        return ok, "VERIFY_REPO: PASS" if ok else "VERIFY_REPO: FAIL"

    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", lambda cid, st: st)
    monkeypatch.setattr(orchestrator, "_run_coder", fake_coder)
    monkeypatch.setattr(orchestrator, "_run_verification", fake_verify)
    monkeypatch.setattr(orchestrator, "_run_test_analyst", lambda cid: "TESTS_READY")
    _mock_review_stage(monkeypatch)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "AWAITING_REVIEW_DECISIONS"
    assert coder_modes == ["verification_fix"]


def test_blocking_security_findings_prevent_gate2_approval(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(
        tmp_path,
        "CR-001",
        status="AWAITING_REVIEW_DECISIONS",
    )
    state_path = tmp_path / "runs" / "CR-001" / artifacts.FACTORY_STATE
    state = json.loads(state_path.read_text(encoding="utf-8"))
    state["security"] = "BLOCKED"
    state_path.write_text(json.dumps(state), encoding="utf-8")
    _write_gate_decision(tmp_path, "CR-001", "review", "APPROVED")

    final_state = orchestrator.advance_run("CR-001")

    assert final_state["status"] == "AWAITING_REVIEW_DECISIONS"


def test_security_scanner_failure_escalates_instead_of_advancing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(
        tmp_path,
        "CR-001",
        status="REVIEW_PENDING",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
    )
    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", lambda cid, st: st)

    def forbidden_reviewer(change_id: str) -> bool:
        raise AssertionError("Reviewer must not run when Gitleaks is unavailable")

    monkeypatch.setattr(orchestrator, "_run_reviewer", forbidden_reviewer)
    monkeypatch.setattr(
        orchestrator,
        "_run_security",
        lambda cid: {
            "status": "BLOCKED",
            "execution_ok": False,
            "gitleaks_completed": False,
            "findings": [],
            "report_written": True,
            "blocking_finding_ids": [],
            "errors": ["gitleaks_unavailable"],
        },
    )

    final_state = orchestrator.advance_run("CR-001")

    assert final_state["status"] == "HUMAN_ESCALATION_REQUIRED"
    assert final_state["security"] == "BLOCKED"


def test_secret_finding_prevents_reviewer_from_reading_the_diff(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(
        tmp_path,
        "CR-001",
        status="REVIEW_PENDING",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
    )
    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", lambda cid, st: st)
    monkeypatch.setattr(
        orchestrator,
        "_run_security",
        lambda cid: {
            "status": "BLOCKED",
            "execution_ok": True,
            "report_written": True,
            "gitleaks_completed": True,
            "findings": [{"scanner": "Gitleaks", "finding_id": "SEC-SECRET-abc"}],
            "blocking_finding_ids": ["SEC-SECRET-abc"],
            "errors": [],
        },
    )

    def forbidden_reviewer(change_id: str) -> bool:
        raise AssertionError("Reviewer must not receive source containing a secret")

    monkeypatch.setattr(orchestrator, "_run_reviewer", forbidden_reviewer)

    final_state = orchestrator.advance_run("CR-001")

    assert final_state["status"] == "HUMAN_ESCALATION_REQUIRED"
    assert final_state["security"] == "BLOCKED"
    assert final_state["review"] == "REPORT_MISSING"


def test_test_analyst_clarification_pauses_at_requirements_gate(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(
        tmp_path,
        "CR-001",
        status="TEST_ANALYSIS_PENDING",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
    )

    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", lambda cid, st: st)
    monkeypatch.setattr(
        orchestrator,
        "_run_test_analyst",
        lambda cid: "HUMAN_CLARIFICATION_REQUIRED",
    )

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "AWAITING_REQUIREMENTS_CLARIFICATION"
    assert final_state["human_gates"]["requirements"] == "PENDING"


def test_parse_status_fail_closed() -> None:
    allowed = {"PROCEED", "HUMAN_CLARIFICATION_REQUIRED"}
    assert orchestrator.parse_status("STATUS: PROCEED\n## Next", allowed) == "PROCEED"
    assert (
        orchestrator.parse_status("**STATUS: HUMAN_CLARIFICATION_REQUIRED**", allowed)
        == "HUMAN_CLARIFICATION_REQUIRED"
    )
    assert orchestrator.parse_status("STATUS: APPROVED_BY_AI", allowed) is None
    assert orchestrator.parse_status("No status header here", allowed) is None


def test_git_create_branch_ignores_untracked_runs_but_blocks_dirty_code(
    tmp_path: Path,
) -> None:
    repo_ok = tmp_path / "repo_ok"
    _init_git_repo(repo_ok)
    _write_state(
        repo_ok,
        "CR-001",
        status="CODING_PENDING",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
    )
    (repo_ok / "runs" / "CR-001" / artifacts.IMPLEMENTATION_PLAN).write_text(
        "plan\n", encoding="utf-8"
    )

    created = tools_coder.git_create_branch_impl(change_id="CR-001", repo=repo_ok)
    assert created["ok"] is True
    assert created["branch"] == "factory/CR-001"
    saved_state = json.loads(
        (repo_ok / "runs" / "CR-001" / artifacts.FACTORY_STATE).read_text(encoding="utf-8")
    )
    assert saved_state["base_commit"] == created["base_commit"]

    repo_dirty = tmp_path / "repo_dirty"
    _init_git_repo(repo_dirty)
    (repo_dirty / "campusflow" / "service.py").write_text("x = 2\n", encoding="utf-8")

    denied = tools_coder.git_create_branch_impl(change_id="CR-002", repo=repo_dirty)
    assert denied["denied"] is True
    assert denied["error"] == "working tree not clean"


def test_coder_gate_accepts_not_required_and_modified_but_rejects_pending(
    tmp_path: Path,
) -> None:
    _write_state(
        tmp_path,
        "CR-001",
        status="CODING_PENDING",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
    )
    assert tools_coder._gate_error(tmp_path, "CR-001", "implement") is None

    _write_state(
        tmp_path,
        "CR-001",
        status="CODING_PENDING",
        requirements="NOT_REQUIRED",
        plan="MODIFIED",
    )
    assert tools_coder._gate_error(tmp_path, "CR-001", "implement") is None

    _write_state(
        tmp_path,
        "CR-001",
        status="CODING_PENDING",
        requirements="PENDING",
        plan="APPROVED",
    )
    assert (
        tools_coder._gate_error(tmp_path, "CR-001", "implement")
        == "missing_gate1_approval"
    )