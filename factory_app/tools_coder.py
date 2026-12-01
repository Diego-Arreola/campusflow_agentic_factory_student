"""Write-scoped tools for the Coder Agent only.

Deliberately separate from factory_app/tools.py: the shared module's
list_repo_files/read_repo_file let any agent read everything under runs/,
which would let a Reviewer read the Coder's own report and break the
independent-review requirement. These versions scope reads by role and gate
every write behind the human approvals recorded in runs/<CR-ID>/factory-state.json.

Each public tool has a pure *_impl function (explicit change_id/mode/repo,
easy to unit test without ADK) and a thin ADK-facing wrapper that pulls
change_id/mode from tool_context.state and logs the call to
runs/<CR-ID>/tool-calls.jsonl, including which agent and session made it
(ADK exposes both via tool_context.agent_name and tool_context.session.id).
Denials return {"ok": False, "denied": True, "error": ...} and are never
retried with a workaround by design (see the Skill's Boundaries section).
"""

from __future__ import annotations

import json
import re
import subprocess
from datetime import datetime, timezone
from pathlib import Path

from google.adk.tools.tool_context import ToolContext

from . import artifacts, guards
from .coder_report_validation import validate_coder_report

REPO_ROOT = Path(__file__).resolve().parents[1]
BASE_READABLE_ROOTS = {"docs", "change_requests", "campusflow", "tests"}
MAX_WRITE_CHARS = 200_000
MAX_SEARCH_RESULTS = 50
VALID_MODES = {"implement", "verification_fix", "findings_fix"}

_CHANGE_ID_RE = re.compile(r"^CR-\d{3,}$")


def _branch_name(change_id: str) -> str:
    return f"factory/{change_id}"


def _log(
    repo: Path,
    change_id: str,
    tool: str,
    ok: bool,
    agent: str,
    session_id: str | None,
    detail: dict | None = None,
) -> None:
    # change_id is only trusted once it matches _CHANGE_ID_RE, so a malicious
    # value (e.g. "../x") never reaches the filesystem here.
    if not _CHANGE_ID_RE.match(change_id):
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


def _deny(
    tool: str,
    repo: Path,
    change_id: str,
    error: str,
    agent: str,
    session_id: str | None,
    detail: dict | None = None,
) -> dict:
    _log(repo, change_id, tool, False, agent, session_id, {"error": error, **(detail or {})})
    return {"ok": False, "denied": True, "error": error}


def _validate_change_id(change_id: str) -> str | None:
    if not isinstance(change_id, str) or not _CHANGE_ID_RE.match(change_id):
        return "invalid change_id"
    return None


def _load_state(repo: Path, change_id: str) -> dict | None:
    path = repo / "runs" / change_id / artifacts.FACTORY_STATE
    if not path.is_file():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except json.JSONDecodeError:
        return None


def _gate_error(repo: Path, change_id: str, mode: str) -> str | None:
    if mode not in VALID_MODES:
        return "unknown mode"
    state = _load_state(repo, change_id)
    if state is None:
        return "missing_gate1_approval"
    gates = state.get("human_gates", {})
    if (
        gates.get("requirements") not in {"APPROVED", "MODIFIED", "NOT_REQUIRED"}
        or gates.get("plan") not in {"APPROVED", "MODIFIED"}
    ):
        return "missing_gate1_approval"
    if mode == "findings_fix":
        if gates.get("review") not in {"APPROVED", "MODIFIED"}:
            return "missing_gate2_approval"
        decisions_path = repo / "runs" / change_id / artifacts.HUMAN_REVIEW_DECISIONS
        if not decisions_path.is_file():
            return "missing_human_review_decisions"
    return None


def _current_branch(repo: Path) -> str:
    completed = subprocess.run(
        ["git", "rev-parse", "--abbrev-ref", "HEAD"],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )
    return completed.stdout.strip()


def _gate_and_branch_error(repo: Path, change_id: str, mode: str) -> str | None:
    change_id_error = _validate_change_id(change_id)
    if change_id_error:
        return change_id_error
    gate_error = _gate_error(repo, change_id, mode)
    if gate_error:
        return gate_error
    if _current_branch(repo) != _branch_name(change_id):
        return "wrong git branch"
    return None


def _safe_write_path(repo: Path, relative_path: str, allowed_prefix: str) -> Path | None:
    if not isinstance(relative_path, str) or not relative_path:
        return None
    if Path(relative_path).is_absolute():
        return None
    norm = relative_path.strip().replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm):
        return None
    if ".." in Path(norm).parts:
        return None
    if not norm.endswith(".py"):
        return None
    if not norm.startswith(f"{allowed_prefix}/"):
        return None
    candidate = (repo / norm).resolve()
    try:
        candidate.relative_to(repo.resolve())
    except ValueError:
        return None
    return candidate


# --- list_repo_files -------------------------------------------------------


def list_repo_files_impl(
    prefix: str = "",
    *,
    change_id: str,
    repo: Path = REPO_ROOT,
    agent: str = "coder",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("list_repo_files", repo, change_id, error, agent, session_id)

    norm_prefix = prefix.strip().strip("/").replace("\\", "/")
    parts = tuple(part for part in norm_prefix.split("/") if part)

    if parts and parts[0] == "runs":
        if len(parts) != 2 or parts[1] != change_id:
            return _deny(
                "list_repo_files",
                repo,
                change_id,
                "read not allowed outside this change's run folder",
                agent,
                session_id,
            )
        run_dir = repo / "runs" / change_id
        files = [
            f"runs/{change_id}/{name}"
            for name in sorted(artifacts.CODER_READABLE_RUN_FILES)
            if (run_dir / name).is_file()
        ]
        _log(repo, change_id, "list_repo_files", True, agent, session_id, {"prefix": prefix})
        return {"ok": True, "files": files}

    top = parts[0] if parts else None
    if top is not None and top not in BASE_READABLE_ROOTS:
        return _deny(
            "list_repo_files", repo, change_id, f"read not allowed under {top!r}", agent, session_id
        )

    root = (repo / norm_prefix) if norm_prefix else repo
    if not root.exists():
        return _deny("list_repo_files", repo, change_id, "path does not exist", agent, session_id)

    items: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(repo)
        rel_parts = rel.parts
        if not rel_parts or rel_parts[0] == "runs":
            continue
        if not norm_prefix and rel_parts[0] not in BASE_READABLE_ROOTS:
            continue
        if any(part.startswith(".") for part in rel_parts):
            continue
        items.append(str(rel).replace("\\", "/"))

    _log(repo, change_id, "list_repo_files", True, agent, session_id, {"prefix": prefix})
    return {"ok": True, "files": items[:250]}


def list_repo_files(prefix: str, tool_context: ToolContext) -> dict:
    """List files under an allowlisted read-only area, scoped to the Coder's role."""
    state = tool_context.state
    return list_repo_files_impl(
        prefix,
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- read_repo_file ---------------------------------------------------------

_BINARY_SUFFIXES = {".db", ".png", ".jpg", ".jpeg", ".zip", ".pdf"}


def read_repo_file_impl(
    relative_path: str,
    *,
    change_id: str,
    repo: Path = REPO_ROOT,
    agent: str = "coder",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("read_repo_file", repo, change_id, error, agent, session_id)

    escapes = "path escapes repository"
    if not isinstance(relative_path, str) or Path(relative_path).is_absolute():
        return _deny("read_repo_file", repo, change_id, escapes, agent, session_id)
    norm = relative_path.strip().replace("\\", "/")
    if norm.startswith("/") or re.match(r"^[A-Za-z]:", norm) or ".." in Path(norm).parts:
        return _deny("read_repo_file", repo, change_id, escapes, agent, session_id)

    parts = tuple(part for part in norm.split("/") if part)
    if not parts:
        return _deny("read_repo_file", repo, change_id, "path does not exist", agent, session_id)

    not_allowed = "read not allowed for this path"
    if parts[0] == "runs":
        allowed_run_file = len(parts) == 3 and parts[1] == change_id
        allowed_run_file = allowed_run_file and parts[2] in artifacts.CODER_READABLE_RUN_FILES
        if not allowed_run_file:
            return _deny("read_repo_file", repo, change_id, not_allowed, agent, session_id)
    elif parts[0] not in BASE_READABLE_ROOTS:
        return _deny("read_repo_file", repo, change_id, not_allowed, agent, session_id)

    path = (repo / norm).resolve()
    try:
        path.relative_to(repo.resolve())
    except ValueError:
        return _deny("read_repo_file", repo, change_id, escapes, agent, session_id)
    if not path.is_file():
        return _deny("read_repo_file", repo, change_id, "file does not exist", agent, session_id)
    if path.suffix.lower() in _BINARY_SUFFIXES:
        return _deny(
            "read_repo_file", repo, change_id, "binary file not supported", agent, session_id
        )

    text = path.read_text(encoding="utf-8")
    if len(text) > 40_000:
        text = text[:40_000] + "\n...[TRUNCATED]..."
    _log(repo, change_id, "read_repo_file", True, agent, session_id, {"path": norm})
    return {"ok": True, "path": norm, "content": text}


def read_repo_file(relative_path: str, tool_context: ToolContext) -> dict:
    """Read UTF-8 text from an allowlisted repository area, scoped to the Coder's role."""
    state = tool_context.state
    return read_repo_file_impl(
        relative_path,
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- search_repo -------------------------------------------------------------


def search_repo_impl(
    query: str,
    *,
    change_id: str,
    repo: Path = REPO_ROOT,
    max_results: int = MAX_SEARCH_RESULTS,
    agent: str = "coder",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("search_repo", repo, change_id, error, agent, session_id)
    if not isinstance(query, str) or not query.strip():
        return _deny("search_repo", repo, change_id, "empty query", agent, session_id)

    candidates: list[Path] = []
    for root_name in BASE_READABLE_ROOTS:
        root = repo / root_name
        if root.exists():
            candidates.extend(sorted(root.rglob("*.py")))
            candidates.extend(sorted(root.rglob("*.md")))
    run_dir = repo / "runs" / change_id
    for name in sorted(artifacts.CODER_READABLE_RUN_FILES):
        candidate = run_dir / name
        if candidate.is_file():
            candidates.append(candidate)

    needle = query.lower()
    matches: list[str] = []
    for path in candidates:
        if any(part.startswith(".") for part in path.relative_to(repo).parts):
            continue
        try:
            text = path.read_text(encoding="utf-8")
        except (UnicodeDecodeError, OSError):
            continue
        for lineno, line in enumerate(text.splitlines(), start=1):
            if needle in line.lower():
                matches.append(f"{path.relative_to(repo)!s}:{lineno}: {line.strip()[:200]}")
                if len(matches) >= max_results:
                    break
        if len(matches) >= max_results:
            break

    _log(repo, change_id, "search_repo", True, agent, session_id, {"query_len": len(query)})
    return {"ok": True, "matches": matches}


def search_repo(query: str, tool_context: ToolContext) -> dict:
    """Read-only text search within the Coder's allowed scope."""
    state = tool_context.state
    return search_repo_impl(
        query,
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- write_src_file / write_test_file ---------------------------------------


def write_src_file_impl(
    relative_path: str,
    content: str,
    *,
    change_id: str,
    mode: str,
    repo: Path = REPO_ROOT,
    agent: str = "coder",
    session_id: str | None = None,
) -> dict:
    error = _gate_and_branch_error(repo, change_id, mode)
    if error:
        return _deny("write_src_file", repo, change_id, error, agent, session_id)

    path = _safe_write_path(repo, relative_path, "campusflow")
    if path is None:
        return _deny("write_src_file", repo, change_id, "path not allowed", agent, session_id)
    if len(content) > MAX_WRITE_CHARS:
        return _deny("write_src_file", repo, change_id, "content too large", agent, session_id)

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    rel = str(path.relative_to(repo.resolve())).replace("\\", "/")
    detail = {"path": rel, "size": len(content)}
    _log(repo, change_id, "write_src_file", True, agent, session_id, detail)
    return {"ok": True, "path": rel}


def write_src_file(relative_path: str, content: str, tool_context: ToolContext) -> dict:
    """Write a file under campusflow/**/*.py. Denied unless Gate 1 is approved
    and the current branch is factory/<CR-ID>."""
    state = tool_context.state
    return write_src_file_impl(
        relative_path,
        content,
        change_id=state.get("change_id", ""),
        mode=state.get("mode", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


def write_test_file_impl(
    relative_path: str,
    content: str,
    *,
    change_id: str,
    mode: str,
    repo: Path = REPO_ROOT,
    agent: str = "coder",
    session_id: str | None = None,
) -> dict:
    error = _gate_and_branch_error(repo, change_id, mode)
    if error:
        return _deny("write_test_file", repo, change_id, error, agent, session_id)

    path = _safe_write_path(repo, relative_path, "tests/product")
    if path is None or path.name == "conftest.py":
        return _deny("write_test_file", repo, change_id, "path not allowed", agent, session_id)
    if len(content) > MAX_WRITE_CHARS:
        return _deny("write_test_file", repo, change_id, "content too large", agent, session_id)

    before = path.read_text(encoding="utf-8") if path.is_file() else ""
    integrity = guards.check_test_integrity(before, content)
    if not integrity.ok:
        return _deny(
            "write_test_file",
            repo,
            change_id,
            "; ".join(integrity.violations),
            agent,
            session_id,
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    rel = str(path.relative_to(repo.resolve())).replace("\\", "/")
    _log(
        repo,
        change_id,
        "write_test_file",
        True,
        agent,
        session_id,
        {"path": rel, "size": len(content), "warnings": integrity.warnings},
    )
    return {"ok": True, "path": rel, "warnings": integrity.warnings}


def write_test_file(relative_path: str, content: str, tool_context: ToolContext) -> dict:
    """Write a file under tests/product/**/*.py (never conftest.py). Denies
    removing/renaming an existing test_* function or adding skip/xfail."""
    state = tool_context.state
    return write_test_file_impl(
        relative_path,
        content,
        change_id=state.get("change_id", ""),
        mode=state.get("mode", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- inspect_git_diff --------------------------------------------------------


def inspect_git_diff_impl(
    *,
    change_id: str,
    repo: Path = REPO_ROOT,
    agent: str = "coder",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("inspect_git_diff", repo, change_id, error, agent, session_id)

    state = _load_state(repo, change_id) or {}
    base_commit = state.get("base_commit")
    if not base_commit:
        return _deny(
            "inspect_git_diff", repo, change_id, "no base_commit recorded", agent, session_id
        )

    completed = subprocess.run(
        ["git", "diff", base_commit, "--", "campusflow", "tests"],
        cwd=repo,
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    diff_text = completed.stdout[-20_000:]
    ok = completed.returncode == 0
    _log(repo, change_id, "inspect_git_diff", ok, agent, session_id, {})
    return {"ok": ok, "diff": diff_text}


def inspect_git_diff(tool_context: ToolContext) -> dict:
    """Read-only diff of campusflow/ and tests/ against the run's base_commit."""
    state = tool_context.state
    return inspect_git_diff_impl(
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- git_create_branch / git_commit -----------------------------------------


def git_create_branch_impl(
    *,
    change_id: str,
    repo: Path = REPO_ROOT,
    agent: str = "coder",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("git_create_branch", repo, change_id, error, agent, session_id)

    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo, text=True, capture_output=True, check=False
    )
    dirty_non_run = [
        line
        for line in status.stdout.splitlines()
        if line.strip() and not line[3:].strip().replace("\\", "/").startswith("runs/")
    ]
    if dirty_non_run:
        return _deny(
            "git_create_branch", repo, change_id, "working tree not clean", agent, session_id
        )

    base_commit = subprocess.run(
        ["git", "rev-parse", "HEAD"], cwd=repo, text=True, capture_output=True, check=False
    ).stdout.strip()
    branch = _branch_name(change_id)
    created = subprocess.run(
        ["git", "checkout", "-b", branch], cwd=repo, text=True, capture_output=True, check=False
    )
    if created.returncode != 0:
        return _deny(
            "git_create_branch",
            repo,
            change_id,
            created.stderr.strip() or "git checkout failed",
            agent,
            session_id,
        )

    state_path = repo / "runs" / change_id / artifacts.FACTORY_STATE
    state = _load_state(repo, change_id) or {}
    state["base_commit"] = base_commit
    state_path.parent.mkdir(parents=True, exist_ok=True)
    state_path.write_text(json.dumps(state, indent=2), encoding="utf-8")

    _log(repo, change_id, "git_create_branch", True, agent, session_id, {"branch": branch})
    return {"ok": True, "branch": branch, "base_commit": base_commit}


def git_create_branch(tool_context: ToolContext) -> dict:
    """Create the fixed branch factory/<CR-ID> from a clean tree and record base_commit."""
    state = tool_context.state
    return git_create_branch_impl(
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


def git_commit_impl(
    message: str,
    *,
    change_id: str,
    mode: str,
    repo: Path = REPO_ROOT,
    agent: str = "coder",
    session_id: str | None = None,
) -> dict:
    error = _gate_and_branch_error(repo, change_id, mode)
    if error:
        return _deny("git_commit", repo, change_id, error, agent, session_id)

    status = subprocess.run(
        ["git", "status", "--porcelain"], cwd=repo, text=True, capture_output=True, check=False
    )
    changed: list[str] = []
    for line in status.stdout.splitlines():
        entry = line[3:].strip()
        if " -> " in entry:
            entry = entry.split(" -> ")[-1]
        changed.append(entry.replace("\\", "/"))
    stageable = [p for p in changed if p.startswith(("campusflow/", "tests/product/"))]
    if not stageable:
        return _deny(
            "git_commit", repo, change_id, "no allowed changes to commit", agent, session_id
        )

    add = subprocess.run(
        ["git", "add", *stageable], cwd=repo, text=True, capture_output=True, check=False
    )
    if add.returncode != 0:
        return _deny(
            "git_commit", repo, change_id, add.stderr.strip() or "git add failed", agent, session_id
        )
    commit = subprocess.run(
        ["git", "commit", "-m", message], cwd=repo, text=True, capture_output=True, check=False
    )
    if commit.returncode != 0:
        return _deny(
            "git_commit",
            repo,
            change_id,
            commit.stderr.strip() or "git commit failed",
            agent,
            session_id,
        )

    _log(repo, change_id, "git_commit", True, agent, session_id, {"staged": stageable})
    return {"ok": True, "staged": stageable}


def git_commit(message: str, tool_context: ToolContext) -> dict:
    """Commit only campusflow/ and tests/product/ changes on factory/<CR-ID>. Never pushes."""
    state = tool_context.state
    return git_commit_impl(
        message,
        change_id=state.get("change_id", ""),
        mode=state.get("mode", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- write_coder_report -------------------------------------------------------


def write_coder_report_impl(
    content: str,
    *,
    change_id: str,
    mode: str,
    repo: Path = REPO_ROOT,
    agent: str = "coder",
    session_id: str | None = None,
) -> dict:
    error = _gate_and_branch_error(repo, change_id, mode)
    if error:
        return _deny("write_coder_report", repo, change_id, error, agent, session_id)

    is_fix_report = mode == "findings_fix"
    filename = artifacts.FIX_REPORT if is_fix_report else artifacts.CODER_REPORT
    state = _load_state(repo, change_id) or {}
    base_commit = state.get("base_commit")

    validation = validate_coder_report(
        content, repo=repo, base_commit=base_commit, is_fix_report=is_fix_report
    )
    if not validation.ok:
        return _deny(
            "write_coder_report", repo, change_id, "; ".join(validation.errors), agent, session_id
        )

    path = repo / "runs" / change_id / filename
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    rel = f"runs/{change_id}/{filename}"
    _log(repo, change_id, "write_coder_report", True, agent, session_id, {"path": rel})
    return {"ok": True, "path": rel}


def write_coder_report(content: str, tool_context: ToolContext) -> dict:
    """Write runs/<CR-ID>/05-coder-report.md or 11-fix-report.md, only if valid."""
    state = tool_context.state
    return write_coder_report_impl(
        content,
        change_id=state.get("change_id", ""),
        mode=state.get("mode", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )
