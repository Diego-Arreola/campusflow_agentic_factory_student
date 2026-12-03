from __future__ import annotations

import json
import subprocess
from pathlib import Path

import pytest

from factory_app import agents, artifacts, orchestrator, tools, tools_coder


def _write_state(
    repo: Path,
    change_id: str,
    *,
    status: str,
    requirements: str = "PENDING",
    plan: str = "PENDING",
    review: str = "PENDING",
    release: str = "PENDING",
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
            "review": review,
            "release": release,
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
        (tmp_path / "runs" / change_id / filename).write_text(
            "VERIFY_REPO: PASS\n", encoding="utf-8"
        )
        return True, "VERIFY_REPO: PASS"

    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", lambda cid, st: st)
    monkeypatch.setattr(orchestrator, "_run_coder", fake_coder)
    monkeypatch.setattr(orchestrator, "_run_verification", fake_verify)
    monkeypatch.setattr(orchestrator, "_run_test_analyst", lambda cid: "TESTS_READY")
    monkeypatch.setattr(orchestrator, "_run_reviewer", lambda cid, mode: True)
    monkeypatch.setattr(orchestrator, "_run_security", lambda cid, mode: True)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "AWAITING_REVIEW_DECISIONS"
    assert final_state["verification"] == "PASS"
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
        (tmp_path / "runs" / change_id / filename).write_text(
            "VERIFY_REPO: PASS\n", encoding="utf-8"
        )
        return True, "VERIFY_REPO: PASS"

    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", lambda cid, st: st)
    monkeypatch.setattr(orchestrator, "_run_coder", fake_coder)
    monkeypatch.setattr(orchestrator, "_run_verification", fake_verify)
    monkeypatch.setattr(orchestrator, "_run_test_analyst", lambda cid: "TESTS_READY")
    monkeypatch.setattr(orchestrator, "_run_reviewer", lambda cid, mode: True)
    monkeypatch.setattr(orchestrator, "_run_security", lambda cid, mode: True)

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
        text = "VERIFY_REPO: PASS\n" if ok else "VERIFY_REPO: FAIL\n"
        (tmp_path / "runs" / change_id / filename).write_text(text, encoding="utf-8")
        return ok, text.strip()

    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", lambda cid, st: st)
    monkeypatch.setattr(orchestrator, "_run_coder", fake_coder)
    monkeypatch.setattr(orchestrator, "_run_verification", fake_verify)
    monkeypatch.setattr(orchestrator, "_run_test_analyst", lambda cid: "TESTS_READY")
    monkeypatch.setattr(orchestrator, "_run_reviewer", lambda cid, mode: True)
    monkeypatch.setattr(orchestrator, "_run_security", lambda cid, mode: True)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "AWAITING_REVIEW_DECISIONS"
    assert coder_modes == ["verification_fix"]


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

def _populate_base_artifacts(repo: Path, change_id: str) -> None:
    run_dir = repo / "runs" / change_id
    run_dir.mkdir(parents=True, exist_ok=True)
    for name in orchestrator.MANDATORY_BASE_ARTIFACTS:
        content = "VERIFY_REPO: PASS\n" if name == artifacts.VERIFICATION else f"# {name}\n"
        (run_dir / name).write_text(content, encoding="utf-8")


def test_write_run_evidence_restricts_filenames_and_validates_json(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(tools, "REPO_ROOT", tmp_path)

    for forbidden in (
        artifacts.FACTORY_STATE,
        artifacts.human_gate_decision_filename("plan"),
        artifacts.REVIEW_REPORT,
        "../escape.md",
    ):
        res = tools.write_run_evidence("CR-001", forbidden, "tampered")
        assert res["ok"] is False

    bad_id = tools.write_run_evidence("INVALID", artifacts.EVIDENCE_SUMMARY, "x")
    assert bad_id["ok"] is False

    bad_json = tools.write_run_evidence("CR-001", artifacts.FACTORY_RUN, "{not json")
    assert bad_json["ok"] is False

    ok_md = tools.write_run_evidence("CR-001", artifacts.EVIDENCE_SUMMARY, "# Summary\n")
    ok_trace = tools.write_run_evidence("CR-001", artifacts.TRACEABILITY, "# Trace\n")
    ok_json = tools.write_run_evidence(
        "CR-001", artifacts.FACTORY_RUN, json.dumps({"change_id": "CR-001"})
    )
    assert ok_md["ok"] is True
    assert ok_trace["ok"] is True
    assert ok_json["ok"] is True


def test_review_pending_escalates_when_verification_not_pass(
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
    (tmp_path / "runs" / "CR-001" / artifacts.VERIFICATION).write_text(
        "VERIFY_REPO: FAIL\n", encoding="utf-8"
    )

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("Reviewer/Security must not run without VERIFY_REPO: PASS")

    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", lambda cid, st: st)
    monkeypatch.setattr(orchestrator, "_run_reviewer", forbidden)
    monkeypatch.setattr(orchestrator, "_run_security", forbidden)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "HUMAN_ESCALATION_REQUIRED"


def test_gate2_modified_blocks_without_human_review_decisions_md(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(
        tmp_path,
        "CR-001",
        status="AWAITING_REVIEW_DECISIONS",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
        review="MODIFIED",
    )
    _write_gate_decision(tmp_path, "CR-001", "review", "MODIFIED")

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("Coder must not run findings_fix without 10-human-review-decisions.md")

    monkeypatch.setattr(orchestrator, "_run_coder", forbidden)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "AWAITING_REVIEW_DECISIONS"


def test_gate2_approved_runs_evidence_and_stops_at_gate3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _populate_base_artifacts(tmp_path, "CR-001")
    _write_state(
        tmp_path,
        "CR-001",
        status="AWAITING_REVIEW_DECISIONS",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
        review="APPROVED",
    )
    _write_gate_decision(tmp_path, "CR-001", "plan", "APPROVED")
    _write_gate_decision(tmp_path, "CR-001", "review", "APPROVED")

    evidence_called: list[str] = []

    def fake_evidence(change_id: str) -> tuple[bool, list[str]]:
        evidence_called.append(change_id)
        return True, []

    monkeypatch.setattr(orchestrator, "_run_evidence", fake_evidence)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "AWAITING_RELEASE_DECISION"
    assert final_state["human_gates"]["release"] == "PENDING"
    assert evidence_called == ["CR-001"]


def test_gate2_modified_runs_fix_cycle_re_review_and_reaches_gate3(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _populate_base_artifacts(tmp_path, "CR-001")
    run_dir = tmp_path / "runs" / "CR-001"
    (run_dir / artifacts.HUMAN_REVIEW_DECISIONS).write_text(
        "RF-01: ACCEPTED\n", encoding="utf-8"
    )
    _write_state(
        tmp_path,
        "CR-001",
        status="AWAITING_REVIEW_DECISIONS",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
        review="MODIFIED",
    )
    _write_gate_decision(tmp_path, "CR-001", "plan", "APPROVED")
    _write_gate_decision(tmp_path, "CR-001", "review", "MODIFIED")

    calls: list[str] = []

    def fake_coder(change_id: str, mode: str) -> str:
        calls.append(f"coder:{mode}")
        (run_dir / artifacts.FIX_REPORT).write_text("# Fix report\n", encoding="utf-8")
        return "fixed"

    def fake_verify(
        change_id: str, filename: str = artifacts.VERIFICATION
    ) -> tuple[bool, str]:
        calls.append(f"verify:{filename}")
        (run_dir / filename).write_text("VERIFY_REPO: PASS\n", encoding="utf-8")
        return True, "VERIFY_REPO: PASS"

    def fake_reviewer(change_id: str, mode: str) -> bool:
        calls.append(f"reviewer:{mode}")
        (run_dir / artifacts.RE_REVIEW_REPORT).write_text("# Re-review\n", encoding="utf-8")
        return True

    def fake_security(change_id: str, mode: str) -> bool:
        calls.append(f"security:{mode}")
        return True

    def fake_evidence(change_id: str) -> tuple[bool, list[str]]:
        calls.append("evidence")
        return True, []

    monkeypatch.setattr(orchestrator, "_ensure_factory_branch", lambda cid, st: st)
    monkeypatch.setattr(orchestrator, "_run_coder", fake_coder)
    monkeypatch.setattr(orchestrator, "_run_verification", fake_verify)
    monkeypatch.setattr(orchestrator, "_run_reviewer", fake_reviewer)
    monkeypatch.setattr(orchestrator, "_run_security", fake_security)
    monkeypatch.setattr(orchestrator, "_run_evidence", fake_evidence)

    paused_state = orchestrator.advance_run("CR-001")
    assert paused_state["status"] == "AWAITING_REVIEW_DECISIONS"
    assert paused_state["human_gates"]["review"] == "PENDING"
    assert paused_state["review"] == "RE_REVIEWED"
    assert paused_state["security"] == "RE_REVIEWED"
    assert calls == [
        "coder:findings_fix",
        f"verify:{artifacts.RE_VERIFICATION}",
        "reviewer:re_review",
        "security:re_review",
    ]

    # Human verifies re-review and approves Gate 2 -> Evidence -> Gate 3
    paused_state["human_gates"]["review"] = "APPROVED"
    (run_dir / artifacts.FACTORY_STATE).write_text(
        json.dumps(paused_state, indent=2), encoding="utf-8"
    )
    _write_gate_decision(tmp_path, "CR-001", "review", "APPROVED")

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "AWAITING_RELEASE_DECISION"
    assert final_state["human_gates"]["release"] == "PENDING"
    assert calls[-1] == "evidence"


def test_evidence_pending_escalates_when_mandatory_artifacts_missing(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _populate_base_artifacts(tmp_path, "CR-001")
    (tmp_path / "runs" / "CR-001" / artifacts.SECURITY_REPORT).unlink()
    _write_state(
        tmp_path,
        "CR-001",
        status="EVIDENCE_PENDING",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
        review="APPROVED",
    )
    _write_gate_decision(tmp_path, "CR-001", "plan", "APPROVED")
    _write_gate_decision(tmp_path, "CR-001", "review", "APPROVED")

    def forbidden(*args: object, **kwargs: object) -> object:
        raise AssertionError("EvidenceAgent must not run with missing mandatory artifacts")

    monkeypatch.setattr(orchestrator, "_run_evidence", forbidden)

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "HUMAN_ESCALATION_REQUIRED"


def test_gate3_approved_transitions_to_ready_for_human_merge(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    _write_state(
        tmp_path,
        "CR-001",
        status="AWAITING_RELEASE_DECISION",
        requirements="NOT_REQUIRED",
        plan="APPROVED",
        review="APPROVED",
        release="APPROVED",
    )
    _write_gate_decision(
        tmp_path,
        "CR-001",
        "release",
        "APPROVED",
        recorded_by="David Torres / Release Manager",
    )

    final_state = orchestrator.advance_run("CR-001")
    assert final_state["status"] == "READY_FOR_HUMAN_MERGE"
    assert any("Release Manager" in h["note"] for h in final_state["history"])

def test_commit_test_analyst_files_commits_only_product_tests_on_factory_branch(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    def _git(*args: str) -> subprocess.CompletedProcess[str]:
        return subprocess.run(
            ["git", *args],
            cwd=tmp_path,
            capture_output=True,
            text=True,
            check=True,
        )

    _git("init", "-b", "main")
    _git("config", "user.name", "Test Bot")
    _git("config", "user.email", "bot@example.com")
    (tmp_path / "tests" / "product").mkdir(parents=True)
    (tmp_path / "README.md").write_text("base\n", encoding="utf-8")
    _git("add", "README.md")
    _git("commit", "-m", "initial")

    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)

    edge_test = tmp_path / "tests" / "product" / "test_edge.py"
    edge_test.write_text("def test_ok():\n    assert True\n", encoding="utf-8")
    outside_file = tmp_path / "README.md"
    outside_file.write_text("modified outside scope\n", encoding="utf-8")

    # En main no debe commitear nada
    assert orchestrator._commit_test_analyst_files("CR-003") == []

    # En factory/CR-003 debe commitear solo tests/product/
    _git("checkout", "-b", "factory/CR-003")
    committed = orchestrator._commit_test_analyst_files("CR-003")
    assert committed == ["tests/product/test_edge.py"]

    committed_in_head = _git(
        "show", "--pretty=", "--name-only", "HEAD"
    ).stdout.splitlines()
    assert committed_in_head == ["tests/product/test_edge.py"]
    assert "README.md" in _git("status", "--porcelain").stdout


def test_intake_has_open_ambiguities_distinguishes_none_from_real_questions() -> None:
    clean_report = (
        "STATUS: PROCEED\n\n"
        "## Ambiguities & Questions for Product Owner\n"
        "- None.\n"
    )
    ambiguous_report = (
        "STATUS: PROCEED\n\n"
        "## Ambiguities & Questions for Product Owner\n"
        "- **Role Identification:** Administrator role is not modeled in domain.py.\n"
    )
    assert orchestrator._intake_has_open_ambiguities(clean_report) is False
    assert orchestrator._intake_has_open_ambiguities(ambiguous_report) is True


def test_run_intake_forces_clarification_when_proceed_lists_ambiguities(
    tmp_path: Path, monkeypatch: pytest.MonkeyPatch
) -> None:
    run_dir = tmp_path / "runs" / "CR-002"
    run_dir.mkdir(parents=True)
    (run_dir / artifacts.CHANGE_REQUEST).write_text("# CR-002\n", encoding="utf-8")

    monkeypatch.setattr(orchestrator, "REPO_ROOT", tmp_path)
    monkeypatch.setattr(
        orchestrator,
        "run_agent_with_retry",
        lambda *_args, **_kwargs: (
            "STATUS: PROCEED\n\n"
            "## Ambiguities & Questions for Product Owner\n"
            "- Administrator role model is undefined.\n"
        ),
    )

    assert orchestrator._run_intake("CR-002") == "AWAITING_REQUIREMENTS_CLARIFICATION"

def test_pace_model_request_enforces_min_interval(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    agents.reset_model_rate_limiter()
    monkeypatch.setenv("GEMINI_MIN_REQUEST_INTERVAL_S", "4.5")

    clock = [100.0]
    sleeps: list[float] = []

    def fake_monotonic() -> float:
        return clock[0]

    def fake_sleep(seconds: float) -> None:
        sleeps.append(seconds)
        clock[0] += seconds

    monkeypatch.setattr(agents.time, "monotonic", fake_monotonic)
    monkeypatch.setattr(agents.time, "sleep", fake_sleep)

    agents.pace_model_request(callback_context=None, llm_request=None)
    assert sleeps == []

    clock[0] += 1.0
    agents.pace_model_request(callback_context=None, llm_request=None)
    assert sleeps == [pytest.approx(3.5)]

    clock[0] += 5.0
    agents.pace_model_request(callback_context=None, llm_request=None)
    assert len(sleeps) == 1
    agents.reset_model_rate_limiter()


def test_run_agent_with_retry_flushes_rpm_window_on_429(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []
    attempts = {"count": 0}

    async def fake_run_single_agent(*_args, **_kwargs) -> str:
        attempts["count"] += 1
        if attempts["count"] == 1:
            raise RuntimeError(
                "429 RESOURCE_EXHAUSTED: limit 15 RPM. retryDelay: '19s'"
            )
        return "OK"

    monkeypatch.setattr(orchestrator, "_run_single_agent", fake_run_single_agent)
    monkeypatch.setattr(orchestrator.time, "sleep", sleeps.append)

    class _DummyAgent:
        name = "CoderAgent"

    result = orchestrator.run_agent_with_retry(_DummyAgent(), "prompt")
    assert result == "OK"
    assert sleeps == [orchestrator.RPM_COOLDOWN_FLOOR_S]


def test_run_agent_with_retry_fails_fast_on_daily_quota(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    sleeps: list[float] = []

    async def fake_run_single_agent(*_args, **_kwargs) -> str:
        raise RuntimeError(
            "429 RESOURCE_EXHAUSTED: GenerateRequestsPerDayPerProjectPerModel-FreeTier"
        )

    monkeypatch.setattr(orchestrator, "_run_single_agent", fake_run_single_agent)
    monkeypatch.setattr(orchestrator.time, "sleep", sleeps.append)

    class _DummyAgent:
        name = "CoderAgent"

    with pytest.raises(RuntimeError, match="RequestsPerDay"):
        orchestrator.run_agent_with_retry(_DummyAgent(), "prompt")
    assert sleeps == []