from __future__ import annotations

import json
import re
import subprocess
import sys
from pathlib import Path

from . import artifacts

REPO_ROOT = Path(__file__).resolve().parents[1]
READABLE_ROOTS = {"docs", "change_requests", "campusflow", "tests", "runs"}
_CHANGE_ID_RE = re.compile(r"^CR-\d{3,}$")


def _safe_repo_path(relative_path: str) -> Path:
    candidate = (REPO_ROOT / relative_path).resolve()
    if REPO_ROOT not in candidate.parents and candidate != REPO_ROOT:
        return None
    return candidate


def list_repo_files(prefix: str = "") -> dict:
    """List files under an allowlisted read-only area."""
    prefix = prefix.strip().strip("/")
    if prefix:
        top = prefix.split("/", 1)[0]
        if top not in READABLE_ROOTS:
            return {"ok": False, "error": f"read not allowed under {top!r}"}
        root = _safe_repo_path(prefix)
        if root is None:
            return {"ok": False, "error": "path escapes repository"}
    else:
        root = REPO_ROOT
    if not root.exists():
        return {"ok": False, "error": "path does not exist"}
    items = []
    for path in sorted(root.rglob("*")):
        if not path.is_file():
            continue
        rel = path.relative_to(REPO_ROOT)
        if not prefix and rel.parts[0] not in READABLE_ROOTS:
            continue
        if any(part.startswith(".") for part in rel.parts):
            continue
        items.append(str(rel))
    return {"ok": True, "files": items[:250]}


def read_repo_file(relative_path: str) -> dict:
    """Read UTF-8 text from an allowlisted repository area."""
    path = _safe_repo_path(relative_path)
    if path is None:
        return {"ok": False, "error": "path escapes repository"}
    rel = path.relative_to(REPO_ROOT)
    if not rel.parts or rel.parts[0] not in READABLE_ROOTS:
        return {"ok": False, "error": "read not allowed for this path"}
    if not path.is_file():
        return {"ok": False, "error": "file does not exist"}
    if path.suffix.lower() in {".db", ".png", ".jpg", ".jpeg", ".zip", ".pdf"}:
        return {"ok": False, "error": "binary file not supported"}
    text = path.read_text(encoding="utf-8")
    if len(text) > 40_000:
        text = text[:40_000] + "\n...[TRUNCATED]..."
    return {"ok": True, "path": str(rel), "content": text}

def search_repo(query: str, prefix: str = "") -> dict:
    needle = query.strip().lower()
    if not needle:
        return {"ok": False, "error": "query must not be empty"}
    prefix = prefix.strip().strip("/")
    if prefix:
        top = prefix.split("/", 1)[0]
        if top not in READABLE_ROOTS:
            return {"ok": False, "error": f"search not allowed under {top!r}"}
        root = _safe_repo_path(prefix)
        if root is None:
            return {"ok": False, "error": "path escapes repository"}
    else:
        root = REPO_ROOT
    if not root.exists():
        return {"ok": False, "error": "path does not exist"}

    binary_suffixes = {".db", ".png", ".jpg", ".jpeg", ".zip", ".pdf", ".pyc"}
    matches: list[dict[str, object]] = []
    for path in sorted(root.rglob("*")):
        if not path.is_file() or path.suffix.lower() in binary_suffixes:
            continue
        rel = path.relative_to(REPO_ROOT)
        if not prefix and rel.parts[0] not in READABLE_ROOTS:
            continue
        if any(part.startswith(".") or part == "__pycache__" for part in rel.parts):
            continue
        try:
            lines = path.read_text(encoding="utf-8").splitlines()
        except UnicodeDecodeError:
            continue
        for lineno, line in enumerate(lines, start=1):
            if needle in line.lower():
                matches.append({
                    "path": str(rel),
                    "line": lineno,
                    "text": line.strip()[:200],
                })
                if len(matches) >= 50:
                    return {"ok": True, "truncated": True, "matches": matches}
    return {"ok": True, "truncated": False, "matches": matches}


def run_baseline_verification() -> dict:
    """Run an allowlisted deterministic baseline. No arbitrary shell input."""
    commands = [
        [sys.executable, "-m", "pytest", "-q"],
        [
            sys.executable,
            "-m",
            "ruff",
            "check",
            "campusflow",
            "tests",
            "factory_app",
            "scripts",
        ],
    ]
    results = []
    all_ok = True
    for command in commands:
        completed = subprocess.run(
            command, cwd=REPO_ROOT, text=True, capture_output=True, timeout=120, check=False
        )
        all_ok = all_ok and completed.returncode == 0
        results.append({
            "command": " ".join(command),
            "returncode": completed.returncode,
            "stdout": completed.stdout[-6000:],
            "stderr": completed.stderr[-3000:],
        })
    return {"ok": all_ok, "results": results}


def write_run_evidence(change_id: str, filename: str, content: str) -> dict:
    """Write only allowlisted EvidenceAgent files under runs/<CR-ID>/."""
    if not isinstance(change_id, str) or not _CHANGE_ID_RE.match(change_id):
        return {"ok": False, "error": "invalid change_id (expected CR-XXX)"}
    if filename not in artifacts.EVIDENCE_WRITABLE_FILES:
        allowed = ", ".join(sorted(artifacts.EVIDENCE_WRITABLE_FILES))
        return {
            "ok": False,
            "error": f"file {filename!r} is not writable (allowed: {allowed})",
        }
    if filename == artifacts.FACTORY_RUN:
        try:
            json.loads(content)
        except json.JSONDecodeError as exc:
            return {"ok": False, "error": f"invalid JSON for {filename}: {exc}"}
    folder = REPO_ROOT / "runs" / change_id
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / filename
    path.write_text(content, encoding="utf-8")
    return {"ok": True, "path": path.relative_to(REPO_ROOT).as_posix()}