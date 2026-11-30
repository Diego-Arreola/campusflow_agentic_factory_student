"""Shared low-level helpers for factory_app/tools_coder.py and
factory_app/tools_reviewer.py.

Both the Coder and the Reviewer need the same plumbing: a safe change_id
check, reading runs/<CR-ID>/factory-state.json, and appending an entry to
runs/<CR-ID>/tool-calls.jsonl. Sharing one copy keeps the audit trail and
change_id escaping identical for both agents - which matters for the
independence evidence - even though their actual gating rules differ (the
Coder gates on human_gates + branch; the Reviewer gates on verification
PASS and never writes to campusflow/ or tests/).
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from . import artifacts

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE_READABLE_ROOTS = frozenset({"docs", "change_requests", "campusflow", "tests"})
CHANGE_ID_RE = re.compile(r"^CR-\d{3,}$")


def validate_change_id(change_id: str) -> str | None:
    if not isinstance(change_id, str) or not CHANGE_ID_RE.match(change_id):
        return "invalid change_id"
    return None


def load_state(repo: Path, change_id: str) -> dict | None:
    path = repo / "runs" / change_id / artifacts.FACTORY_STATE
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def current_branch(repo: Path) -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )
    return completed.stdout.strip()


def log_tool_call(
    repo: Path,
    change_id: str,
    tool: str,
    ok: bool,
    agent: str,
    session_id: str | None,
    detail: dict | None = None,
) -> None:
    # change_id is only trusted once it matches CHANGE_ID_RE, so a malicious
    # value (e.g. "../x") never reaches the filesystem here.
    if not CHANGE_ID_RE.match(change_id):
        return
    folder = repo / "runs" / change_id
    folder.mkdir(parents=True, exist_ok=True)
    entry = {
        "timestamp": datetime.now(timezone.utc).isoformat(),
        "tool": tool,
        "ok": ok,
        "agent": agent,
        "session_id": session_id,
        **(detail or {}),
    }
    with (folder / artifacts.TOOL_CALL_LOG).open("a", encoding="utf-8") as handle:
        handle.write(json.dumps(entry) + "\n")


def deny(
    tool: str,
    repo: Path,
    change_id: str,
    error: str,
    agent: str,
    session_id: str | None,
    detail: dict | None = None,
) -> dict:
    log_tool_call(
        repo, change_id, tool, False, agent, session_id, {"error": error, **(detail or {})}
    )
    return {"ok": False, "denied": True, "error": error}
