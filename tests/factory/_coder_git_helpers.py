"""Helpers for tests/factory/test_coder_tools.py only.

Not a conftest.py on purpose: these build throwaway git repos under
tmp_path, they are not shared pytest fixtures for the rest of the suite.
"""

from __future__ import annotations

import json
import subprocess
from pathlib import Path

from factory_app import artifacts

DEFAULT_CHANGE_ID = "CR-900"

SAMPLE_SERVICE = '''"""Sample service module used only by Coder tool tests."""


def add(a: int, b: int) -> int:
    return a + b
'''

SAMPLE_TEST = """from campusflow.sample_service import add


def test_add_returns_sum():
    assert add(1, 2) == 3
"""


def _run_git(repo: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run(["git", *args], cwd=repo, text=True, capture_output=True, check=False)


def init_repo(tmp_path: Path) -> Path:
    repo = tmp_path / "repo"
    repo.mkdir()
    _run_git(repo, "init", "-q")
    _run_git(repo, "config", "user.email", "coder-tests@example.com")
    _run_git(repo, "config", "user.name", "Coder Tests")

    (repo / "campusflow").mkdir()
    (repo / "campusflow" / "sample_service.py").write_text(SAMPLE_SERVICE, encoding="utf-8")
    (repo / "tests" / "product").mkdir(parents=True)
    (repo / "tests" / "product" / "test_sample.py").write_text(SAMPLE_TEST, encoding="utf-8")
    (repo / "docs").mkdir()
    (repo / "docs" / "REQUIREMENTS.md").write_text("# Requirements\n", encoding="utf-8")

    _run_git(repo, "add", "-A")
    _run_git(repo, "commit", "-q", "-m", "initial")
    return repo


def write_state(
    repo: Path,
    change_id: str,
    *,
    requirements: str = "APPROVED",
    plan: str = "APPROVED",
    review: str = "PENDING",
    base_commit: str | None = None,
) -> None:
    run_dir = repo / "runs" / change_id
    run_dir.mkdir(parents=True, exist_ok=True)
    state = {
        "change_id": change_id,
        "status": "CODING_PENDING",
        "human_gates": {
            "requirements": requirements,
            "plan": plan,
            "review": review,
            "release": "PENDING",
        },
        "iterations": 0,
    }
    if base_commit:
        state["base_commit"] = base_commit
    (run_dir / artifacts.FACTORY_STATE).write_text(json.dumps(state, indent=2), encoding="utf-8")


def write_plan(repo: Path, change_id: str, content: str = "# Plan\n\nImplement X.\n") -> None:
    run_dir = repo / "runs" / change_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / artifacts.IMPLEMENTATION_PLAN).write_text(content, encoding="utf-8")


def write_run_file(repo: Path, change_id: str, filename: str, content: str = "content\n") -> None:
    run_dir = repo / "runs" / change_id
    run_dir.mkdir(parents=True, exist_ok=True)
    (run_dir / filename).write_text(content, encoding="utf-8")


def checkout_factory_branch(repo: Path, change_id: str) -> str:
    base_commit = _run_git(repo, "rev-parse", "HEAD").stdout.strip()
    _run_git(repo, "checkout", "-q", "-b", f"factory/{change_id}")
    return base_commit


def current_branch(repo: Path) -> str:
    return _run_git(repo, "rev-parse", "--abbrev-ref", "HEAD").stdout.strip()


def commit_all(repo: Path, message: str = "wip") -> None:
    _run_git(repo, "add", "-A")
    _run_git(repo, "commit", "-q", "-m", message)


def git_status(repo: Path) -> str:
    return _run_git(repo, "status", "--porcelain").stdout
