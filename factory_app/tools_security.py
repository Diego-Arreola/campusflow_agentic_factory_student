"""Read-only + deterministic scanner tools for the Security Agent only.

Mirrors factory_app/tools_reviewer.py: scopes reads to an independent
runs/<CR-ID>/ whitelist, blocks secret files (.env, *.key, *.pem), logs
every call to runs/<CR-ID>/tool-calls.jsonl, and writes only a validated
09-security-report.md.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from google.adk.tools.tool_context import ToolContext

from . import artifacts
from .security_report_validation import validate_security_report
from .tools_common import (
    BASE_READABLE_ROOTS,
    REPO_ROOT,
)
from .tools_common import deny as _deny
from .tools_common import load_state as _load_state
from .tools_common import log_tool_call as _log
from .tools_common import validate_change_id as _validate_change_id

VALID_MODES = {"review", "re_review"}
MAX_SEARCH_RESULTS = 50
MAX_DIFF_CHARS = 20_000
ROOT_READABLE_FILES = frozenset({"pyproject.toml"})
_BINARY_SUFFIXES = {".db", ".png", ".jpg", ".jpeg", ".zip", ".pdf", ".pyc"}
_SECRET_SUFFIXES = {".pem", ".key", ".p12", ".pfx", ".jks"}
_SECRET_NAME_TOKENS = ("secret", "credential", "id_rsa", "id_ed25519")

_SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("google_api_key", re.compile(r"AIza[0-9A-Za-z_-]{35}")),
    ("openai_or_sk_key", re.compile(r"\bsk-[A-Za-z0-9]{20,}\b")),
    ("github_token", re.compile(r"\bgh[pousr]_[A-Za-z0-9]{20,}\b")),
    ("private_key_block", re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----")),
    (
        "hardcoded_secret_assignment",
        re.compile(
            r"""(?i)\b(api_key|secret_key|password|passwd|access_token)\b\s*=\s*["'][^"']{6,}["']"""
        ),
    ),
]
_UNSAFE_CODE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("shell_true", re.compile(r"shell\s*=\s*True")),
    ("dynamic_eval_exec", re.compile(r"\b(eval|exec)\s*\(")),
    ("unsafe_pickle", re.compile(r"\bpickle\.(loads|load)\s*\(")),
    ("sql_fstring_execute", re.compile(r"""\.execute\s*\(\s*f["']""")),
]


def _is_secret_path(norm_path: str) -> bool:
    parts = [p.lower() for p in norm_path.split("/") if p]
    if not parts:
        return False
    name = parts[-1]
    if name == ".env" or name.startswith(".env."):
        return True
    if Path(name).suffix.lower() in _SECRET_SUFFIXES:
        return True
    if any(token in name for token in _SECRET_NAME_TOKENS):
        return True
    return False


def _verification_file(mode: str) -> str:
    return artifacts.RE_VERIFICATION if mode == "re_review" else artifacts.VERIFICATION


def _verification_gate_error(repo: Path, change_id: str, mode: str) -> str | None:
    if mode not in VALID_MODES:
        return "unknown mode"
    path = repo / "runs" / change_id / _verification_file(mode)
    if not path.is_file():
        return "verification_gate_failed"
    lines = [line.strip() for line in path.read_text(encoding="utf-8").splitlines() if line.strip()]
    if not lines or lines[-1] != "VERIFY_REPO: PASS":
        return "verification_gate_failed"
    return None


def _safe_under_repo(repo: Path, relative_path: str) -> Path | None:
    if not isinstance(relative_path, str) or not relative_path.strip():
        return None
    if Path(relative_path).is_absolute():
        return None
    candidate = (repo / relative_path).resolve()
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
    agent: str = "security",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("list_repo_files", repo, change_id, error, agent, session_id)

    norm_prefix = prefix.strip().strip("/").replace("\\", "/")
    if norm_prefix and _is_secret_path(norm_prefix):
        return _deny("list_repo_files", repo, change_id, "read_secrets_denied", agent, session_id)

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
            for name in sorted(artifacts.SECURITY_READABLE_RUN_FILES)
            if (run_dir / name).is_file()
        ]
        _log(repo, change_id, "list_repo_files", True, agent, session_id, {"prefix": prefix})
        return {"ok": True, "files": files}

    top = parts[0] if parts else None
    if top is not None and top not in BASE_READABLE_ROOTS:
        return _deny(
            "list_repo_files",
            repo,
            change_id,
            f"read not allowed under {top!r}",
            agent,
            session_id,
        )

    root = _safe_under_repo(repo, norm_prefix) if norm_prefix else repo
    if root is None:
        return _deny(
            "list_repo_files",
            repo,
            change_id,
            "path escapes repository",
            agent,
            session_id,
        )
    if not root.exists():
        return _deny("list_repo_files", repo, change_id, "path does not exist", agent, session_id)

    items: list[str] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(repo).as_posix()
        if not norm_prefix and rel.split("/", 1)[0] not in BASE_READABLE_ROOTS:
            continue
        if any(p.startswith(".") or p == "__pycache__" for p in path.relative_to(repo).parts):
            continue
        if _is_secret_path(rel):
            continue
        items.append(rel)

    _log(repo, change_id, "list_repo_files", True, agent, session_id, {"prefix": prefix})
    return {"ok": True, "files": items[:250]}


def list_repo_files(prefix: str, tool_context: ToolContext) -> dict:
    """List readable repository files for security review without exposing secrets."""
    state = tool_context.state
    return list_repo_files_impl(
        prefix,
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- read_repo_file --------------------------------------------------------


def read_repo_file_impl(
    relative_path: str,
    *,
    change_id: str,
    repo: Path = REPO_ROOT,
    agent: str = "security",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("read_repo_file", repo, change_id, error, agent, session_id)

    norm = relative_path.strip().replace("\\", "/")
    if _is_secret_path(norm):
        return _deny("read_repo_file", repo, change_id, "read_secrets_denied", agent, session_id)

    path = _safe_under_repo(repo, norm)
    if path is None:
        return _deny(
            "read_repo_file",
            repo,
            change_id,
            "path escapes repository",
            agent,
            session_id,
        )
    rel = path.relative_to(repo.resolve()).as_posix()
    if _is_secret_path(rel):
        return _deny("read_repo_file", repo, change_id, "read_secrets_denied", agent, session_id)

    parts = rel.split("/")
    if parts[0] == "runs":
        if (
            len(parts) != 3
            or parts[1] != change_id
            or parts[2] not in artifacts.SECURITY_READABLE_RUN_FILES
        ):
            return _deny(
                "read_repo_file",
                repo,
                change_id,
                "read not allowed for this run artifact",
                agent,
                session_id,
            )
    elif rel not in ROOT_READABLE_FILES and parts[0] not in BASE_READABLE_ROOTS:
        return _deny(
            "read_repo_file",
            repo,
            change_id,
            "read not allowed for this path",
            agent,
            session_id,
        )

    if not path.is_file():
        return _deny("read_repo_file", repo, change_id, "file does not exist", agent, session_id)
    if path.suffix.lower() in _BINARY_SUFFIXES:
        return _deny(
            "read_repo_file", repo, change_id, "binary file not supported", agent, session_id
        )

    text = path.read_text(encoding="utf-8")
    if len(text) > 40_000:
        text = text[:40_000] + "\n...[TRUNCATED]..."
    _log(repo, change_id, "read_repo_file", True, agent, session_id, {"path": rel})
    return {"ok": True, "path": rel, "content": text}


def read_repo_file(relative_path: str, tool_context: ToolContext) -> dict:
    """Read an allowlisted file for security review. Denies secrets and other agents' reports."""
    state = tool_context.state
    return read_repo_file_impl(
        relative_path,
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- search_repo -----------------------------------------------------------


def search_repo_impl(
    query: str,
    *,
    change_id: str,
    repo: Path = REPO_ROOT,
    agent: str = "security",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("search_repo", repo, change_id, error, agent, session_id)

    needle = query.strip().lower()
    if not needle:
        return _deny("search_repo", repo, change_id, "query must not be empty", agent, session_id)

    matches: list[dict[str, object]] = []
    for root_name in sorted(BASE_READABLE_ROOTS):
        root = repo / root_name
        if not root.exists():
            continue
        for path in sorted(root.rglob("*")):
            if not path.is_file() or path.suffix.lower() in _BINARY_SUFFIXES:
                continue
            rel = path.relative_to(repo).as_posix()
            if _is_secret_path(rel):
                continue
            if any(p.startswith(".") or p == "__pycache__" for p in path.relative_to(repo).parts):
                continue
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except UnicodeDecodeError:
                continue
            for lineno, line in enumerate(lines, start=1):
                if needle in line.lower():
                    matches.append({"path": rel, "line": lineno, "text": line.strip()[:200]})
                    if len(matches) >= MAX_SEARCH_RESULTS:
                        _log(
                            repo,
                            change_id,
                            "search_repo",
                            True,
                            agent,
                            session_id,
                            {"query": query, "count": len(matches)},
                        )
                        return {"ok": True, "truncated": True, "matches": matches}

    _log(
        repo,
        change_id,
        "search_repo",
        True,
        agent,
        session_id,
        {"query": query, "count": len(matches)},
    )
    return {"ok": True, "truncated": False, "matches": matches}


def search_repo(query: str, tool_context: ToolContext) -> dict:
    """Search readable repository areas for security-relevant symbols or patterns."""
    state = tool_context.state
    return search_repo_impl(
        query,
        change_id=state.get("change_id", ""),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- inspect_git_diff ------------------------------------------------------


def inspect_git_diff_impl(
    *,
    change_id: str,
    mode: str,
    path: str = "",
    repo: Path = REPO_ROOT,
    agent: str = "security",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("inspect_git_diff", repo, change_id, error, agent, session_id)
    gate_error = _verification_gate_error(repo, change_id, mode)
    if gate_error:
        return _deny("inspect_git_diff", repo, change_id, gate_error, agent, session_id)

    state = _load_state(repo, change_id) or {}
    base_commit = state.get("base_commit")
    if not base_commit:
        return _deny("inspect_git_diff", repo, change_id, "missing base_commit", agent, session_id)

    targets = ["campusflow", "tests/product", "pyproject.toml"]
    if path.strip():
        norm = path.strip().replace("\\", "/")
        if _is_secret_path(norm) or not (
            norm.startswith(("campusflow/", "tests/product/")) or norm == "pyproject.toml"
        ):
            return _deny(
                "inspect_git_diff",
                repo,
                change_id,
                "diff path outside allowed scope",
                agent,
                session_id,
            )
        targets = [norm]

    completed = subprocess.run(
        ["git", "diff", base_commit, "--", *targets],
        cwd=repo,
        text=True,
        capture_output=True,
        check=False,
    )
    if completed.returncode != 0:
        return _deny(
            "inspect_git_diff",
            repo,
            change_id,
            completed.stderr.strip() or "git diff failed",
            agent,
            session_id,
        )

    diff_text = completed.stdout
    truncated = len(diff_text) > MAX_DIFF_CHARS
    if truncated:
        diff_text = diff_text[:MAX_DIFF_CHARS] + "\n...[TRUNCATED]..."
    _log(repo, change_id, "inspect_git_diff", True, agent, session_id, {"path": path})
    return {"ok": True, "diff": diff_text, "truncated": truncated}


def inspect_git_diff(tool_context: ToolContext, path: str = "") -> dict:
    """Inspect git diff since base_commit without exposing commit messages or raw state."""
    state = tool_context.state
    return inspect_git_diff_impl(
        change_id=state.get("change_id", ""),
        mode=state.get("mode", "review"),
        path=path,
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- run_security_scanners -------------------------------------------------

# --- run_security_scanners -------------------------------------------------

SEMGREP_RULES_REL = Path("factory_app") / "security_rules" / "semgrep.yml"


def _to_wsl_path(path: Path) -> str:
    resolved = path.resolve()
    drive = resolved.drive.rstrip(":").lower()
    if drive:
        tail = resolved.as_posix().split(":/", 1)[1]
        return f"/mnt/{drive}/{tail}"
    return resolved.as_posix()


def _run_ruff_sast(repo: Path) -> dict:
    completed = subprocess.run(
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "--select",
            "S",
            "--output-format",
            "json",
            "campusflow",
        ],
        cwd=repo,
        text=True,
        capture_output=True,
        timeout=60,
        check=False,
    )
    if completed.returncode not in (0, 1):
        return {
            "ok": False,
            "error": completed.stderr.strip() or f"ruff SAST exited with {completed.returncode}",
            "findings": [],
        }
    raw = completed.stdout.strip()
    try:
        items = json.loads(raw) if raw else []
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid ruff JSON output: {exc}", "findings": []}

    findings = []
    for item in items:
        filename = str(item.get("filename", ""))
        try:
            rel = Path(filename).resolve().relative_to(repo.resolve()).as_posix()
        except ValueError:
            rel = filename.replace("\\", "/")
        findings.append({
            "rule": item.get("code"),
            "file": rel,
            "line": item.get("location", {}).get("row"),
            "message": item.get("message"),
        })
    return {"ok": True, "tool": "ruff --select S (flake8-bandit)", "findings": findings}


def _run_semgrep_sast(repo: Path) -> dict:
    rules_path = repo / SEMGREP_RULES_REL
    if not rules_path.is_file():
        rules_path = REPO_ROOT / SEMGREP_RULES_REL
    if not rules_path.is_file():
        return {"ok": False, "error": "missing semgrep rules file", "findings": []}

    if os.name == "nt":
        wsl_repo = _to_wsl_path(repo)
        wsl_rules = _to_wsl_path(rules_path)
        cmd = [
            "wsl",
            "bash",
            "-lc",
            (
                'export PATH="$HOME/.local/bin:$PATH"; '
                f'cd "{wsl_repo}" && semgrep scan --config "{wsl_rules}" '
                "--json --metrics=off --quiet campusflow"
            ),
        ]
    else:
        exe = shutil.which("semgrep")
        if not exe:
            return {"ok": False, "error": "semgrep executable not found", "findings": []}
        cmd = [
            exe,
            "scan",
            "--config",
            str(rules_path),
            "--json",
            "--metrics=off",
            "--quiet",
            "campusflow",
        ]

    completed = subprocess.run(
        cmd,
        cwd=repo,
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )
    if completed.returncode not in (0, 1):
        return {
            "ok": False,
            "error": completed.stderr.strip() or f"semgrep exited with {completed.returncode}",
            "findings": [],
        }
    raw = completed.stdout.strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError as exc:
        return {"ok": False, "error": f"invalid semgrep JSON output: {exc}", "findings": []}

    findings = []
    for item in payload.get("results", []):
        findings.append({
            "rule": item.get("check_id"),
            "file": str(item.get("path", "")).replace("\\", "/"),
            "line": item.get("start", {}).get("line"),
            "severity": item.get("extra", {}).get("severity"),
            "message": item.get("extra", {}).get("message"),
        })
    return {"ok": True, "tool": "semgrep", "findings": findings}


def _scan_secrets_and_unsafe_code(repo: Path) -> dict:
    secret_hits: list[dict[str, object]] = []
    unsafe_hits: list[dict[str, object]] = []
    for area in ("campusflow", "tests/product"):
        root = repo / area
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.py")):
            rel = path.relative_to(repo).as_posix()
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except UnicodeDecodeError:
                continue
            for lineno, line in enumerate(lines, start=1):
                for label, pattern in _SECRET_PATTERNS:
                    if pattern.search(line):
                        secret_hits.append({"rule": label, "file": rel, "line": lineno})
                if area == "campusflow":
                    for label, pattern in _UNSAFE_CODE_PATTERNS:
                        if pattern.search(line):
                            unsafe_hits.append({"rule": label, "file": rel, "line": lineno})
    return {
        "ok": True,
        "secret_findings": secret_hits,
        "unsafe_code_findings": unsafe_hits,
    }


def _run_pip_audit_sca(repo: Path, base_commit: str | None) -> dict:
    pyproject = repo / "pyproject.toml"
    manifest_findings: list[str] = []
    pyproject_changed = False
    if pyproject.is_file():
        text = pyproject.read_text(encoding="utf-8")
        if "http://" in text or "git+http://" in text:
            manifest_findings.append("insecure plain HTTP dependency URL found in pyproject.toml")
    if base_commit:
        diff = subprocess.run(
            ["git", "diff", "--name-only", base_commit, "--", "pyproject.toml", "uv.lock"],
            cwd=repo,
            text=True,
            capture_output=True,
            check=False,
        )
        pyproject_changed = bool(diff.stdout.strip())

    completed = subprocess.run(
        [sys.executable, "-m", "pip_audit", "--format", "json", "--progress-spinner", "off"],
        cwd=repo,
        text=True,
        capture_output=True,
        timeout=120,
        check=False,
    )
    if completed.returncode not in (0, 1):
        return {
            "ok": False,
            "error": completed.stderr.strip() or f"pip-audit exited with {completed.returncode}",
            "findings": manifest_findings,
            "vulnerabilities": [],
        }
    raw = completed.stdout.strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError as exc:
        return {
            "ok": False,
            "error": f"invalid pip-audit JSON output: {exc}",
            "findings": manifest_findings,
            "vulnerabilities": [],
        }

    vulns: list[dict[str, object]] = []
    for dep in payload.get("dependencies", []):
        for vuln in dep.get("vulns", []):
            vulns.append({
                "package": dep.get("name"),
                "version": dep.get("version"),
                "id": vuln.get("id"),
                "fix_versions": vuln.get("fix_versions", []),
            })
    return {
        "ok": True,
        "tool": "pip-audit + pyproject.toml manifest check",
        "dependency_files_changed": pyproject_changed,
        "findings": manifest_findings,
        "vulnerabilities": vulns,
    }


def run_security_scanners_impl(
    *,
    change_id: str,
    mode: str,
    repo: Path = REPO_ROOT,
    agent: str = "security",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("run_security_scanners", repo, change_id, error, agent, session_id)
    gate_error = _verification_gate_error(repo, change_id, mode)
    if gate_error:
        return _deny("run_security_scanners", repo, change_id, gate_error, agent, session_id)

    sast = _run_ruff_sast(repo)
    if not sast["ok"]:
        return _deny(
            "run_security_scanners",
            repo,
            change_id,
            f"scanner_execution_failed: {sast['error']}",
            agent,
            session_id,
        )

    semgrep = _run_semgrep_sast(repo)
    if not semgrep["ok"]:
        return _deny(
            "run_security_scanners",
            repo,
            change_id,
            f"scanner_execution_failed: {semgrep['error']}",
            agent,
            session_id,
        )

    patterns = _scan_secrets_and_unsafe_code(repo)
    state = _load_state(repo, change_id) or {}
    sca = _run_pip_audit_sca(repo, state.get("base_commit"))
    if not sca["ok"]:
        return _deny(
            "run_security_scanners",
            repo,
            change_id,
            f"scanner_execution_failed: {sca['error']}",
            agent,
            session_id,
        )

    summary = {
        "sast_count": len(sast["findings"]),
        "semgrep_count": len(semgrep["findings"]),
        "secret_count": len(patterns["secret_findings"]),
        "unsafe_code_count": len(patterns["unsafe_code_findings"]),
        "sca_count": len(sca["findings"]) + len(sca["vulnerabilities"]),
    }
    _log(repo, change_id, "run_security_scanners", True, agent, session_id, summary)
    return {
        "ok": True,
        "sast": sast,
        "semgrep": semgrep,
        "secrets_and_patterns": patterns,
        "sca": sca,
        "summary": summary,
    }


def run_security_scanners(tool_context: ToolContext) -> dict:
    """Run deterministic Semgrep, Ruff SAST, secrets/unsafe-pattern, and pip-audit SCA checks."""
    state = tool_context.state
    return run_security_scanners_impl(
        change_id=state.get("change_id", ""),
        mode=state.get("mode", "review"),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )

# --- write_security_report -------------------------------------------------


def write_security_report_impl(
    content: str,
    *,
    change_id: str,
    mode: str,
    repo: Path = REPO_ROOT,
    agent: str = "security",
    session_id: str | None = None,
) -> dict:
    error = _validate_change_id(change_id)
    if error:
        return _deny("write_security_report", repo, change_id, error, agent, session_id)
    gate_error = _verification_gate_error(repo, change_id, mode)
    if gate_error:
        return _deny("write_security_report", repo, change_id, gate_error, agent, session_id)

    validation = validate_security_report(content, repo=repo)
    if not validation.ok:
        return _deny(
            "write_security_report",
            repo,
            change_id,
            "; ".join(validation.errors),
            agent,
            session_id,
        )

    path = repo / "runs" / change_id / artifacts.SECURITY_REPORT
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(content, encoding="utf-8")
    rel = f"runs/{change_id}/{artifacts.SECURITY_REPORT}"
    _log(repo, change_id, "write_security_report", True, agent, session_id, {"path": rel})
    return {"ok": True, "path": rel}


def write_security_report(content: str, tool_context: ToolContext) -> dict:
    """Write runs/<CR-ID>/09-security-report.md only if it passes deterministic validation."""
    state = tool_context.state
    return write_security_report_impl(
        content,
        change_id=state.get("change_id", ""),
        mode=state.get("mode", "review"),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )