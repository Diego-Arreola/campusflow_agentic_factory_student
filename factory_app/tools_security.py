"""Read-only + deterministic scanner tools for the Security Agent only.

Mirrors factory_app/tools_reviewer.py: scopes reads to an independent
runs/<CR-ID>/ whitelist, blocks secret files (.env, *.key, *.pem), logs
every call to runs/<CR-ID>/tool-calls.jsonl, persists sanitized scanner
evidence, and writes only a validated 09-security-report.md.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import subprocess
import sys
import tomllib
from pathlib import Path
from urllib.error import HTTPError, URLError
from urllib.parse import quote
from urllib.request import Request, urlopen

from google.adk.tools.tool_context import ToolContext

from . import artifacts
from .security_report_validation import (
    VALID_SEVERITIES,
    validate_security_report,
    validate_security_scan_results,
)
from .security_sanitization import SECRET_PATTERNS, sanitize_security_text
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

_UNSAFE_CODE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    ("shell_true", re.compile(r"shell\s*=\s*True")),
    ("dynamic_eval_exec", re.compile(r"\b(eval|exec)\s*\(")),
    ("unsafe_pickle", re.compile(r"\bpickle\.(loads|load)\s*\(")),
    ("sql_fstring_execute", re.compile(r"""\.execute\s*\(\s*f["']""")),
]
_OSV_API_URL = "https://api.osv.dev/v1/vulns/"
_SEVERITY_RANK = {"LOW": 1, "MEDIUM": 2, "HIGH": 3}


def _sanitize_scanner_text(text: str) -> str:
    return sanitize_security_text(text)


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
    try:
        lines = [
            line.strip()
            for line in path.read_text(encoding="utf-8").splitlines()
            if line.strip()
        ]
    except (OSError, UnicodeDecodeError):
        return "verification_gate_failed"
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


def _load_security_scan_results(repo: Path, change_id: str) -> tuple[dict | None, str | None]:
    path = repo / "runs" / change_id / artifacts.SECURITY_SCAN_RESULTS
    if not path.is_file():
        return None, "missing_security_scan_results"
    try:
        results = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, UnicodeDecodeError, json.JSONDecodeError):
        return None, "security_scan_results_invalid"
    validation = validate_security_scan_results(results)
    if not validation.ok or results.get("change_id") != change_id:
        return None, "security_scan_results_invalid"
    return results, None


def _source_access_error(repo: Path, change_id: str, mode: str) -> str | None:
    if _verification_gate_error(repo, change_id, mode):
        return "verification_gate_failed; source access denied"
    results, error = _load_security_scan_results(repo, change_id)
    if error or results is None:
        return "run_security_scanners_before_source_access"
    if results.get("mode") != mode:
        return "run_security_scanners_for_current_mode_before_source_access"
    if not results["execution_ok"]:
        return "scanner_execution_failed; source access denied"
    if any(finding["scanner"] == "Secret scan" for finding in results["findings"]):
        return "secret_scan_finding_present; source access denied"
    return None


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
    mode: str = "review",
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

    if parts[0] == "campusflow" or parts[:2] == ["tests", "product"]:
        source_error = _source_access_error(repo, change_id, mode)
        if source_error:
            return _deny(
                "read_repo_file", repo, change_id, source_error, agent, session_id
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
        mode=state.get("mode", "review"),
        agent=tool_context.agent_name,
        session_id=tool_context.session.id,
    )


# --- search_repo -----------------------------------------------------------


def search_repo_impl(
    query: str,
    *,
    change_id: str,
    mode: str = "review",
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

    source_error = _source_access_error(repo, change_id, mode)
    if source_error:
        return _deny("search_repo", repo, change_id, source_error, agent, session_id)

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
        mode=state.get("mode", "review"),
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
    source_error = _source_access_error(repo, change_id, mode)
    if source_error:
        return _deny("inspect_git_diff", repo, change_id, source_error, agent, session_id)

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

SEMGREP_RULES_REL = Path("factory_app") / "security_rules" / "semgrep.yml"


def _run_ruff_sast(repo: Path) -> dict:
    try:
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
    except FileNotFoundError:
        return {"ok": False, "error": "ruff executable unavailable", "findings": []}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "ruff SAST timed out", "findings": []}
    except OSError:
        return {"ok": False, "error": "ruff SAST could not start", "findings": []}
    if completed.returncode not in (0, 1):
        return {
            "ok": False,
            "error": f"ruff SAST exited with {completed.returncode}",
            "findings": [],
        }
    raw = completed.stdout.strip()
    try:
        items = json.loads(raw) if raw else []
    except json.JSONDecodeError:
        return {"ok": False, "error": "invalid ruff JSON output", "findings": []}
    if not isinstance(items, list) or any(not isinstance(item, dict) for item in items):
        return {"ok": False, "error": "invalid ruff JSON structure", "findings": []}

    findings = []
    for item in items:
        filename = str(item.get("filename", ""))
        location = item.get("location")
        if not isinstance(location, dict):
            return {"ok": False, "error": "invalid ruff finding structure", "findings": []}
        try:
            rel = Path(filename).resolve().relative_to(repo.resolve()).as_posix()
        except ValueError:
            rel = filename.replace("\\", "/")
        findings.append({
            "rule": item.get("code"),
            "file": rel,
            "line": location.get("row"),
        })
    return {"ok": True, "tool": "ruff --select S (flake8-bandit)", "findings": findings}


def _run_semgrep_sast(repo: Path) -> dict:
    rules_path = repo / SEMGREP_RULES_REL
    if not rules_path.is_file():
        rules_path = REPO_ROOT / SEMGREP_RULES_REL
    if not rules_path.is_file():
        return {"ok": False, "error": "missing semgrep rules file", "findings": []}

    pyproject = repo / "pyproject.toml"
    try:
        config = tomllib.loads(pyproject.read_text(encoding="utf-8"))
        version = config["tool"]["campusflow"]["security"]["semgrep-version"]
    except (OSError, KeyError, TypeError, ValueError):
        return {"ok": False, "error": "missing or invalid pinned Semgrep version", "findings": []}
    if not isinstance(version, str) or not re.fullmatch(r"\d+\.\d+\.\d+", version):
        return {"ok": False, "error": "missing or invalid pinned Semgrep version", "findings": []}

    uvx = shutil.which("uvx")
    if not uvx:
        return {"ok": False, "error": "uvx executable not found", "findings": []}

    cmd = [
        uvx,
        "--python",
        "3.11",
        "--from",
        f"semgrep=={version}",
        "semgrep",
        "scan",
        "--config",
        str(rules_path),
        "--json",
        "--metrics=off",
        "--quiet",
        "campusflow",
    ]
    try:
        completed = subprocess.run(
            cmd,
            cwd=repo,
            text=True,
            capture_output=True,
            timeout=240,
            check=False,
        )
    except FileNotFoundError:
        return {"ok": False, "error": "uvx executable not found", "findings": []}
    except subprocess.TimeoutExpired:
        return {"ok": False, "error": "semgrep timed out", "findings": []}
    except OSError:
        return {"ok": False, "error": "semgrep could not start", "findings": []}
    if completed.returncode not in (0, 1):
        return {
            "ok": False,
            "error": f"semgrep exited with {completed.returncode}",
            "findings": [],
        }
    raw = completed.stdout.strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return {"ok": False, "error": "invalid semgrep JSON output", "findings": []}
    if not isinstance(payload, dict) or not isinstance(payload.get("results", []), list):
        return {"ok": False, "error": "invalid semgrep JSON structure", "findings": []}
    if any(not isinstance(item, dict) for item in payload.get("results", [])):
        return {"ok": False, "error": "invalid semgrep finding structure", "findings": []}

    findings = []
    for item in payload.get("results", []):
        extra = item.get("extra")
        start = item.get("start")
        if not isinstance(extra, dict) or not isinstance(start, dict):
            return {"ok": False, "error": "invalid semgrep finding structure", "findings": []}
        findings.append({
            "rule": item.get("check_id"),
            "file": str(item.get("path", "")).replace("\\", "/"),
            "line": start.get("line"),
            "severity": extra.get("severity"),
            "message": _sanitize_scanner_text(
                str(extra.get("message", ""))
            ),
        })
    return {
        "ok": True,
        "tool": f"semgrep {version}",
        "findings": findings,
    }


def _scan_secrets_and_unsafe_code(repo: Path) -> dict:
    secret_hits: list[dict[str, object]] = []
    unsafe_hits: list[dict[str, object]] = []
    errors: list[str] = []
    for area in ("campusflow", "tests/product"):
        root = repo / area
        if not root.exists():
            continue
        for path in sorted(root.rglob("*.py")):
            rel = path.relative_to(repo).as_posix()
            try:
                lines = path.read_text(encoding="utf-8").splitlines()
            except (OSError, UnicodeDecodeError):
                errors.append(f"secret_scan_read_failed:{rel}")
                continue
            for lineno, line in enumerate(lines, start=1):
                for label, pattern in SECRET_PATTERNS:
                    if pattern.search(line):
                        secret_hits.append({"rule": label, "file": rel, "line": lineno})
                if area == "campusflow":
                    for label, pattern in _UNSAFE_CODE_PATTERNS:
                        if pattern.search(line):
                            unsafe_hits.append({"rule": label, "file": rel, "line": lineno})
    return {
        "ok": not errors,
        "errors": errors,
        "secret_findings": secret_hits,
        "unsafe_code_findings": unsafe_hits,
    }


def _severity_label(value: object) -> str | None:
    if not isinstance(value, str):
        return None
    label = value.strip().upper()
    if label in {"CRITICAL", "HIGH"}:
        return "HIGH"
    if label in {"MODERATE", "MEDIUM"}:
        return "MEDIUM"
    if label in {"LOW", "NONE", "INFORMATIONAL"}:
        return "LOW"
    return None


def _cvss_severity(score: float) -> str:
    if score >= 7.0:
        return "HIGH"
    if score >= 4.0:
        return "MEDIUM"
    return "LOW"


def _severity_from_osv(record: dict) -> tuple[str, str, float | None]:
    candidates: list[tuple[int, str, str, float | None]] = []
    severity_sources = [record]
    affected_records = record.get("affected", [])
    if not isinstance(affected_records, list):
        affected_records = []
    severity_sources.extend(
        affected for affected in affected_records if isinstance(affected, dict)
    )
    for source in severity_sources:
        for field in ("database_specific", "ecosystem_specific"):
            details = source.get(field)
            if not isinstance(details, dict):
                continue
            severity = _severity_label(details.get("severity"))
            if severity:
                candidates.append(
                    (_SEVERITY_RANK[severity], severity, f"OSV {field}.severity", None)
                )

    try:
        from cvss import CVSS2, CVSS3, CVSS4, CVSS2Error, CVSS3Error, CVSS4Error
    except ImportError as exc:
        if not candidates:
            raise ValueError("CVSS severity evaluator unavailable") from exc
    else:
        calculators = {"CVSS_V2": CVSS2, "CVSS_V3": CVSS3, "CVSS_V4": CVSS4}
        severity_entries = record.get("severity", [])
        if not isinstance(severity_entries, list):
            severity_entries = []
        for entry in severity_entries:
            if not isinstance(entry, dict):
                continue
            calculator = calculators.get(entry.get("type"))
            vector = entry.get("score")
            if calculator is None or not isinstance(vector, str):
                continue
            try:
                score = float(calculator(vector).scores()[0])
            except (CVSS2Error, CVSS3Error, CVSS4Error, TypeError, ValueError, IndexError):
                continue
            severity = _cvss_severity(score)
            candidates.append(
                (_SEVERITY_RANK[severity], severity, f"OSV {entry['type']}", score)
            )

    if not candidates:
        raise ValueError("OSV severity evidence unavailable")
    _, severity, source, score = max(candidates, key=lambda item: item[0])
    return severity, source, score


def _lookup_osv_vulnerability(vulnerability_id: str) -> dict:
    if not re.fullmatch(r"[A-Za-z0-9._-]+", vulnerability_id):
        raise ValueError("invalid advisory identifier")
    request = Request(
        f"{_OSV_API_URL}{quote(vulnerability_id, safe='')}",
        headers={"Accept": "application/json", "User-Agent": "campusflow-security-agent"},
    )
    try:
        with urlopen(request, timeout=15) as response:
            payload = json.loads(response.read().decode("utf-8"))
    except HTTPError as exc:
        raise RuntimeError(f"osv_http_{exc.code}:{vulnerability_id}") from None
    except (URLError, TimeoutError, OSError):
        raise RuntimeError(f"osv_lookup_failed:{vulnerability_id}") from None
    except (UnicodeDecodeError, json.JSONDecodeError):
        raise RuntimeError(f"osv_invalid_response:{vulnerability_id}") from None
    if not isinstance(payload, dict):
        raise RuntimeError(f"osv_invalid_response:{vulnerability_id}")
    return payload


def _run_pip_audit_sca(repo: Path, base_commit: str | None) -> dict:
    pyproject = repo / "pyproject.toml"
    manifest_findings: list[str] = []
    pyproject_changed = False
    if pyproject.is_file():
        try:
            text = pyproject.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            return {
                "ok": False,
                "error": "dependency manifest could not be read",
                "findings": manifest_findings,
                "vulnerabilities": [],
            }
        if "http://" in text or "git+http://" in text:
            manifest_findings.append("insecure plain HTTP dependency URL found in pyproject.toml")
    if base_commit:
        try:
            diff = subprocess.run(
                ["git", "diff", "--name-only", base_commit, "--", "pyproject.toml", "uv.lock"],
                cwd=repo,
                text=True,
                capture_output=True,
                timeout=30,
                check=False,
            )
        except (FileNotFoundError, OSError):
            return {
                "ok": False,
                "error": "dependency file diff could not start",
                "findings": manifest_findings,
                "vulnerabilities": [],
            }
        except subprocess.TimeoutExpired:
            return {
                "ok": False,
                "error": "dependency file diff timed out",
                "findings": manifest_findings,
                "vulnerabilities": [],
            }
        if diff.returncode != 0:
            return {
                "ok": False,
                "error": "dependency file diff failed",
                "findings": manifest_findings,
                "vulnerabilities": [],
            }
        pyproject_changed = bool(diff.stdout.strip())

    try:
        completed = subprocess.run(
            [
                sys.executable,
                "-m",
                "pip_audit",
                "--format",
                "json",
                "--progress-spinner",
                "off",
            ],
            cwd=repo,
            text=True,
            capture_output=True,
            timeout=120,
            check=False,
        )
    except FileNotFoundError:
        return {
            "ok": False,
            "error": "pip-audit executable unavailable",
            "findings": manifest_findings,
            "vulnerabilities": [],
        }
    except subprocess.TimeoutExpired:
        return {
            "ok": False,
            "error": "pip-audit timed out",
            "findings": manifest_findings,
            "vulnerabilities": [],
        }
    except OSError:
        return {
            "ok": False,
            "error": "pip-audit could not start",
            "findings": manifest_findings,
            "vulnerabilities": [],
        }
    if completed.returncode not in (0, 1):
        return {
            "ok": False,
            "error": f"pip-audit exited with {completed.returncode}",
            "findings": manifest_findings,
            "vulnerabilities": [],
        }
    raw = completed.stdout.strip()
    try:
        payload = json.loads(raw) if raw else {}
    except json.JSONDecodeError:
        return {
            "ok": False,
            "error": "invalid pip-audit JSON output",
            "findings": manifest_findings,
            "vulnerabilities": [],
        }
    if not isinstance(payload, dict) or not isinstance(payload.get("dependencies", []), list):
        return {
            "ok": False,
            "error": "invalid pip-audit JSON structure",
            "findings": manifest_findings,
            "vulnerabilities": [],
        }
    if any(not isinstance(dep, dict) for dep in payload.get("dependencies", [])):
        return {
            "ok": False,
            "error": "invalid pip-audit dependency structure",
            "findings": manifest_findings,
            "vulnerabilities": [],
        }

    vulns: list[dict[str, object]] = []
    errors: list[str] = []
    for dep in payload.get("dependencies", []):
        dependency_vulns = dep.get("vulns", [])
        if not isinstance(dependency_vulns, list) or any(
            not isinstance(vuln, dict) for vuln in dependency_vulns
        ):
            return {
                "ok": False,
                "error": "invalid pip-audit vulnerability structure",
                "findings": manifest_findings,
                "vulnerabilities": vulns,
            }
        for vuln in dependency_vulns:
            vulnerability_id = vuln.get("id")
            item: dict[str, object] = {
                "package": dep.get("name"),
                "version": dep.get("version"),
                "id": vulnerability_id,
                "fix_versions": vuln.get("fix_versions", []),
            }
            if not isinstance(vulnerability_id, str):
                errors.append("pip_audit_advisory_identifier_missing")
                item["severity"] = None
                vulns.append(item)
                continue
            try:
                osv_record = _lookup_osv_vulnerability(vulnerability_id)
                severity, source, score = _severity_from_osv(osv_record)
                item.update(
                    {
                        "severity": severity,
                        "severity_source": source,
                        "cvss_score": score,
                    }
                )
            except (RuntimeError, ValueError) as exc:
                errors.append(_sanitize_scanner_text(str(exc)))
                item["severity"] = None
            vulns.append(item)
    return {
        "ok": not errors,
        "error": "; ".join(errors) if errors else None,
        "errors": errors,
        "tool": "pip-audit + OSV severity enrichment",
        "dependency_files_changed": pyproject_changed,
        "findings": manifest_findings,
        "vulnerabilities": vulns,
    }


def _scanner_finding_id(
    scanner: str,
    rule: str,
    *,
    file: str = "",
    line: int | None = None,
    vulnerability_id: str = "",
    package: str = "",
    version: str = "",
) -> str:
    identity = "|".join(
        (scanner, rule, file, str(line or ""), vulnerability_id, package, version)
    )
    digest = hashlib.sha256(identity.encode("utf-8")).hexdigest()[:12].upper()
    return f"SEC-{digest}"


def _normalized_scan_findings(
    sast: dict,
    semgrep: dict,
    patterns: dict,
    sca: dict,
    errors: list[str],
) -> list[dict]:
    findings: list[dict] = []

    def add_finding(
        scanner: str,
        rule: str,
        *,
        file: str = "",
        line: int | None = None,
        severity: str | None = None,
        blocking: bool = False,
        vulnerability_id: str = "",
        package: str = "",
        version: str = "",
        fix_versions: list | None = None,
        severity_source: str = "",
        cvss_score: float | None = None,
    ) -> None:
        finding = {
            "finding_id": _scanner_finding_id(
                scanner,
                rule,
                file=file,
                line=line,
                vulnerability_id=vulnerability_id,
                package=package,
                version=version,
            ),
            "scanner": scanner,
            "rule": _sanitize_scanner_text(rule),
            "blocking": blocking,
        }
        if severity:
            finding["severity"] = severity
        if file:
            finding["file"] = _sanitize_scanner_text(file)
        if line is not None:
            finding["line"] = line
        if vulnerability_id:
            finding["vulnerability_id"] = _sanitize_scanner_text(vulnerability_id)
        if package:
            finding["package"] = _sanitize_scanner_text(package)
        if version:
            finding["version"] = _sanitize_scanner_text(version)
        if isinstance(fix_versions, list) and fix_versions:
            finding["fix_versions"] = [
                _sanitize_scanner_text(str(item))
                for item in fix_versions
                if isinstance(item, str)
            ]
        if severity_source:
            finding["severity_source"] = severity_source
        if cvss_score is not None:
            finding["cvss_score"] = cvss_score
        findings.append(finding)

    for item in sast.get("findings", []):
        add_finding(
            "Ruff SAST",
            str(item.get("rule") or "ruff_rule"),
            file=str(item.get("file") or ""),
            line=item.get("line"),
        )

    semgrep_severities = {"ERROR": "HIGH", "WARNING": "MEDIUM", "INFO": "LOW"}
    for item in semgrep.get("findings", []):
        rule = str(item.get("rule") or "semgrep_rule")
        severity = semgrep_severities.get(str(item.get("severity", "")).upper())
        if severity is None:
            errors.append(f"semgrep_severity_unavailable:{rule}")
        add_finding(
            "Semgrep",
            rule,
            file=str(item.get("file") or ""),
            line=item.get("line"),
            severity=severity,
            blocking=severity == "HIGH" or severity is None,
        )

    for item in patterns.get("secret_findings", []):
        add_finding(
            "Secret scan",
            str(item.get("rule") or "secret_pattern"),
            file=str(item.get("file") or ""),
            line=item.get("line"),
            severity="HIGH",
            blocking=True,
        )
    for item in patterns.get("unsafe_code_findings", []):
        add_finding(
            "Unsafe code",
            str(item.get("rule") or "unsafe_code_pattern"),
            file=str(item.get("file") or ""),
            line=item.get("line"),
            severity="HIGH",
            blocking=True,
        )

    for message in sca.get("findings", []):
        add_finding(
            "pip-audit",
            "insecure_dependency_url",
            severity="MEDIUM",
            blocking=False,
        )
        if message:
            findings[-1]["detail"] = _sanitize_scanner_text(str(message))

    for item in sca.get("vulnerabilities", []):
        severity = item.get("severity")
        add_finding(
            "pip-audit",
            "dependency_vulnerability",
            severity=severity if severity in VALID_SEVERITIES else None,
            blocking=severity == "HIGH" or severity is None,
            vulnerability_id=str(item.get("id") or ""),
            package=str(item.get("package") or ""),
            version=str(item.get("version") or ""),
            fix_versions=item.get("fix_versions"),
            severity_source=str(item.get("severity_source") or ""),
            cvss_score=item.get("cvss_score"),
        )
    return findings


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

    scan_results_path = repo / "runs" / change_id / artifacts.SECURITY_SCAN_RESULTS
    if scan_results_path.exists():
        try:
            scan_results_path.unlink()
        except OSError:
            return _deny(
                "run_security_scanners",
                repo,
                change_id,
                "stale_security_scan_results_could_not_be_cleared",
                agent,
                session_id,
            )

    sast = _run_ruff_sast(repo)
    semgrep = _run_semgrep_sast(repo)
    patterns = _scan_secrets_and_unsafe_code(repo)
    state = _load_state(repo, change_id) or {}
    sca = _run_pip_audit_sca(repo, state.get("base_commit"))

    errors: list[str] = []
    for scanner, result in (
        ("ruff_sast", sast),
        ("semgrep", semgrep),
        ("secret_scan", patterns),
        ("pip_audit", sca),
    ):
        if not result.get("ok"):
            result_errors = result.get("errors", [])
            if result_errors:
                errors.extend(
                    f"{scanner}:{_sanitize_scanner_text(str(item))}" for item in result_errors
                )
            else:
                errors.append(
                    f"{scanner}:{_sanitize_scanner_text(str(result.get('error', 'failed')))}"
                )

    findings = _normalized_scan_findings(sast, semgrep, patterns, sca, errors)
    blocking_ids = [item["finding_id"] for item in findings if item["blocking"]]
    execution_ok = not errors
    status = "CLEAR" if execution_ok and not blocking_ids else "BLOCKED"
    scan_results = {
        "change_id": change_id,
        "mode": mode,
        "status": status,
        "execution_ok": execution_ok,
        "findings": findings,
        "blocking_finding_ids": blocking_ids,
        "errors": errors,
    }
    validation = validate_security_scan_results(scan_results)
    if not validation.ok:
        return _deny(
            "run_security_scanners",
            repo,
            change_id,
            "security_scan_results_invalid",
            agent,
            session_id,
        )

    path = scan_results_path
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(scan_results, indent=2) + "\n", encoding="utf-8")
    except OSError:
        return _deny(
            "run_security_scanners",
            repo,
            change_id,
            "security_scan_results_write_failed",
            agent,
            session_id,
        )

    summary = {
        "sast_count": len(sast.get("findings", [])),
        "semgrep_count": len(semgrep.get("findings", [])),
        "secret_count": len(patterns.get("secret_findings", [])),
        "unsafe_code_count": len(patterns.get("unsafe_code_findings", [])),
        "sca_count": len(sca.get("findings", [])) + len(sca.get("vulnerabilities", [])),
        "status": status,
        "error_count": len(errors),
    }
    _log(repo, change_id, "run_security_scanners", execution_ok, agent, session_id, summary)
    return {
        "ok": True,
        "execution_ok": execution_ok,
        "status": status,
        "results_path": f"runs/{change_id}/{artifacts.SECURITY_SCAN_RESULTS}",
        "errors": errors,
        "sast": sast,
        "semgrep": semgrep,
        "secrets_and_patterns": patterns,
        "sca": sca,
        "summary": summary,
    }


def run_security_scanners(tool_context: ToolContext) -> dict:
    """Run isolated SAST, secret, and SCA scanners and persist sanitized evidence."""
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

    scan_results, scan_error = _load_security_scan_results(repo, change_id)
    if scan_error or scan_results is None:
        return _deny(
            "write_security_report",
            repo,
            change_id,
            scan_error or "missing_security_scan_results",
            agent,
            session_id,
        )
    if scan_results.get("mode") != mode:
        return _deny(
            "write_security_report",
            repo,
            change_id,
            "security_scan_results_mode_mismatch",
            agent,
            session_id,
        )

    validation = validate_security_report(
        content,
        repo=repo,
        scan_results=scan_results,
    )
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