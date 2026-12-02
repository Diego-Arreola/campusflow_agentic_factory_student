"""Read-only, role-scoped tools for the Reviewer Agent only.

Mirrors the architecture of factory_app/tools_coder.py: each public tool has
a pure *_impl function (explicit change_id/mode/repo, easy to unit test
without ADK) and a thin ADK-facing wrapper that pulls change_id/mode from
tool_context.state and logs the call to runs/<CR-ID>/tool-calls.jsonl via
factory_app/tools_common.py - the same audit format the Coder uses, so a
log line's agent/session_id is enough to show Coder and Reviewer ran in
separate sessions.

The Reviewer never writes to campusflow/ or tests/, never commits, and
reads a different, narrower whitelist of runs/<CR-ID>/ files than the
Coder (see factory_app.artifacts.REVIEWER_READABLE_RUN_FILES): it must
never see 05-coder-report.md, 06-test-analysis.md, 09-security-report.md,
11-fix-report.md, tool-calls.jsonl, the raw factory-state.json, or any
human-*.json decision file. inspect_git_diff only exposes the diff text,
never `git log`/commit messages, so the Coder's commit message never
reaches the Reviewer either.
"""

from __future__ import annotations

import ast
import subprocess
from pathlib import Path

from google.adk.tools.tool_context import ToolContext

from . import artifacts
from .review_report_validation import validate_review_report
from .tools_common import BASE_READABLE_ROOTS, REPO_ROOT
from .tools_common import deny as _deny
from .tools_common import load_state as _load_state
from .tools_common import log_tool_call as _log
from .tools_common import validate_change_id as _validate_change_id

MAX_SEARCH_RESULTS = 50
MAX_DIFF_CHARS = 20_000
VALID_MODES = {"review", "re_review"}
ROOT_READABLE_FILES = frozenset({"AGENTS.md"})
_BINARY_SUFFIXES = {".db", ".png", ".jpg", ".jpeg", ".zip", ".pdf"}


def _mode_error(mode: str) -> str | None:
    if mode not in VALID_MODES:
        return "unknown mode"
    return None


def _verification_file(mode: str) -> str:
    return artifacts.RE_VERIFICATION if mode == "re_review" else artifacts.VERIFICATION


def _verification_ok(repo: Path, change_id: str, mode: str) -> bool:
    path = repo / "runs" / change_id / _verification_file(mode)
    if not path.is_file():
        return False
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    return bool(lines) and lines[-1] == "VERIFY_REPO: PASS"


def _verification_gate_error(repo: Path, change_id: str, mode: str) -> str | None:
    mode_error = _mode_error(mode)
    if mode_error:
        return mode_error
    if not _verification_ok(repo, change_id, mode):
        return "verification_gate_failed"
    return None


def _report_filename(mode: str) -> str:
    return artifacts.RE_REVIEW_REPORT if mode == "re_review" else artifacts.REVIEW_REPORT


# --- list_repo_files -------------------------------------------------------


def list_repo_files_impl(
    prefix: str = "",
    *,
    change_id: str,
    repo: Path = REPO_ROOT,
    agent: str = "reviewer",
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
            for name in sorted(artifacts.REVIEWER_READABLE_RUN_FILES)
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
    if not norm_prefix:
        items.extend(sorted(name for name in ROOT_READABLE_FILES if (repo / name).is_file()))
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
    """List files under an allowlisted read-only area, scoped to the Reviewer's role."""
    state = tool_context.state
    return list_repo_files_impl(
        prefix,
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- read_repo_file ---------------------------------------------------------


def read_repo_file_impl(
    relative_path: str,
    *,
    change_id: str,
    repo: Path = REPO_ROOT,
    agent: str = "reviewer",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("read_repo_file", repo, change_id, error, agent, session_id)

    escapes = "path escapes repository"
    if not isinstance(relative_path, str) or Path(relative_path).is_absolute():
        return _deny("read_repo_file", repo, change_id, escapes, agent, session_id)
    norm = relative_path.strip().replace("\\", "/")
    if norm.startswith("/") or norm[1:2] == ":" or ".." in Path(norm).parts:
        return _deny("read_repo_file", repo, change_id, escapes, agent, session_id)

    parts = tuple(part for part in norm.split("/") if part)
    if not parts:
        return _deny("read_repo_file", repo, change_id, "path does not exist", agent, session_id)

    not_allowed = "read not allowed for this path"
    if parts[0] == "runs":
        allowed_run_file = len(parts) == 3 and parts[1] == change_id
        allowed_run_file = allowed_run_file and parts[2] in artifacts.REVIEWER_READABLE_RUN_FILES
        if not allowed_run_file:
            return _deny("read_repo_file", repo, change_id, not_allowed, agent, session_id)
    elif len(parts) == 1 and parts[0] in ROOT_READABLE_FILES:
        pass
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
    """Read UTF-8 text from an allowlisted repository area, scoped to the Reviewer's role."""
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
    agent: str = "reviewer",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("search_repo", repo, change_id, error, agent, session_id)
    if not isinstance(query, str) or not query.strip():
        return _deny("search_repo", repo, change_id, "empty query", agent, session_id)

    candidates: list[Path] = []
    for name in ROOT_READABLE_FILES:
        candidate = repo / name
        if candidate.is_file():
            candidates.append(candidate)
    for root_name in BASE_READABLE_ROOTS:
        root = repo / root_name
        if root.exists():
            candidates.extend(sorted(root.rglob("*.py")))
            candidates.extend(sorted(root.rglob("*.md")))
    run_dir = repo / "runs" / change_id
    for name in sorted(artifacts.REVIEWER_READABLE_RUN_FILES):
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
    """Read-only text search within the Reviewer's allowed scope."""
    state = tool_context.state
    return search_repo_impl(
        query,
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- inspect_git_diff --------------------------------------------------------


def inspect_git_diff_impl(
    *,
    change_id: str,
    mode: str,
    path: str | None = None,
    repo: Path = REPO_ROOT,
    agent: str = "reviewer",
    session_id: str | None = None,
) -> dict:
    change_id_error = _validate_change_id(change_id)
    if change_id_error:
        return _deny("inspect_git_diff", repo, change_id, change_id_error, agent, session_id)
    gate_error = _verification_gate_error(repo, change_id, mode)
    if gate_error:
        return _deny("inspect_git_diff", repo, change_id, gate_error, agent, session_id)

    state = _load_state(repo, change_id) or {}
    base_commit = state.get("base_commit")
    if not base_commit:
        return _deny(
            "inspect_git_diff", repo, change_id, "no base_commit recorded", agent, session_id
        )

    diff_scope = ["campusflow", "tests"]
    if path is not None:
        norm = path.strip().replace("\\", "/")
        if not (norm.startswith("campusflow/") or norm.startswith("tests/")):
            return _deny(
                "inspect_git_diff", repo, change_id, "path outside diff scope", agent, session_id
            )
        diff_scope = [norm]

    completed = subprocess.run(
        ["git", "diff", base_commit, "--", *diff_scope],
        cwd=repo,
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    truncated = len(completed.stdout) > MAX_DIFF_CHARS
    diff_text = completed.stdout[-MAX_DIFF_CHARS:]
    ok = completed.returncode == 0
    _log(repo, change_id, "inspect_git_diff", ok, agent, session_id, {"truncated": truncated})
    return {"ok": ok, "diff": diff_text, "truncated": truncated}


def inspect_git_diff(tool_context: ToolContext, path: str = "") -> dict:
    """Read-only diff of campusflow/ and tests/ against base_commit. Denied
    unless the matching verification file states PASS."""
    state = tool_context.state
    return inspect_git_diff_impl(
        change_id=state.get("change_id", ""),
        mode=state.get("mode", ""),
        path=path or None,
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- find_symbol --------------------------------------------------------------


def find_symbol_impl(
    name: str,
    *,
    change_id: str,
    repo: Path = REPO_ROOT,
    agent: str = "reviewer",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("find_symbol", repo, change_id, error, agent, session_id)
    if not isinstance(name, str) or not name.strip():
        return _deny("find_symbol", repo, change_id, "empty symbol name", agent, session_id)

    matches: list[dict] = []
    for root_name in ("campusflow", "tests"):
        root = repo / root_name
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.py")):
            try:
                source = path.read_text(encoding="utf-8")
            except (UnicodeDecodeError, OSError):
                continue
            try:
                tree = ast.parse(source)
            except SyntaxError:
                continue
            for node in ast.walk(tree):
                if (
                    isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef, ast.ClassDef))
                    and node.name == name
                ):
                    rel_path = str(path.relative_to(repo)).replace("\\", "/")
                    matches.append({"path": rel_path, "line": node.lineno})

    _log(repo, change_id, "find_symbol", True, agent, session_id, {"name": name})
    return {"ok": True, "found": bool(matches), "matches": matches}


def find_symbol(name: str, tool_context: ToolContext) -> dict:
    """Confirm via AST (never import/execute) that a function/class exists
    in campusflow/ or tests/, and where."""
    state = tool_context.state
    return find_symbol_impl(
        name,
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- write_review_report -------------------------------------------------------


def write_review_report_impl(
    content: str,
    *,
    change_id: str,
    mode: str,
    repo: Path = REPO_ROOT,
    agent: str = "reviewer",
    session_id: str | None = None,
) -> dict:
    change_id_error = _validate_change_id(change_id)
    if change_id_error:
        return _deny("write_review_report", repo, change_id, change_id_error, agent, session_id)
    gate_error = _verification_gate_error(repo, change_id, mode)
    if gate_error:
        return _deny("write_review_report", repo, change_id, gate_error, agent, session_id)

    if mode == "re_review":
        state = _load_state(repo, change_id) or {}
        gates = state.get("human_gates", {})
        if gates.get("review") not in {"APPROVED", "MODIFIED"}:
            return _deny(
                "write_review_report", repo, change_id, "missing_gate2_approval", agent, session_id
            )
        decisions_path = repo / "runs" / change_id / artifacts.HUMAN_REVIEW_DECISIONS
        if not decisions_path.is_file():
            return _deny(
                "write_review_report",
                repo,
                change_id,
                "missing_human_review_decisions",
                agent,
                session_id,
            )

    filename = _report_filename(mode)
    path = repo / "runs" / change_id / filename
    if path.is_file():
        return _deny(
            "write_review_report", repo, change_id, "report already exists", agent, session_id
        )

    validation = validate_review_report(content, repo=repo, is_re_review=(mode == "re_review"))
    if not validation.ok:
        return _deny(
            "write_review_report", repo, change_id, "; ".join(validation.errors), agent, session_id
        )

    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    rel = f"runs/{change_id}/{filename}"
    _log(repo, change_id, "write_review_report", True, agent, session_id, {"path": rel})
    return {"ok": True, "path": rel}


def write_review_report(content: str, tool_context: ToolContext) -> dict:
    """Write runs/<CR-ID>/08-review-report.md or 13-re-review.md, only if
    verification is PASS, the report doesn't already exist, and it validates."""
    state = tool_context.state
    return write_review_report_impl(
        content,
        change_id=state.get("change_id", ""),
        mode=state.get("mode", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )
