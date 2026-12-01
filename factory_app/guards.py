"""Deterministic checks a workflow runs after the Coder changes a file.

These do not depend on the model behaving well: check_scope and
check_test_integrity are plain AST/string checks that a workflow (not the
Coder agent itself) can call after every write, so "no tests weakened" does
not rely on the LLM following instructions.
"""

from __future__ import annotations

import ast
from dataclasses import dataclass, field

ALLOWED_SRC_PREFIX = "campusflow/"
ALLOWED_TEST_PREFIX = "tests/product/"
_SKIP_MARKER_ATTRS = {"skip", "skipif", "xfail"}


@dataclass
class GuardResult:
    ok: bool
    violations: list[str] = field(default_factory=list)
    warnings: list[str] = field(default_factory=list)


def check_scope(changed_paths: list[str], plan_paths: list[str] | None = None) -> GuardResult:
    """Fails if any changed path is outside campusflow/ or tests/product/.

    Warns (does not fail) when a changed path is not named by the plan.
    """
    violations: list[str] = []
    warnings: list[str] = []
    plan_set = {p.replace("\\", "/") for p in (plan_paths or [])}
    for raw in changed_paths:
        norm = raw.replace("\\", "/")
        if not (norm.startswith(ALLOWED_SRC_PREFIX) or norm.startswith(ALLOWED_TEST_PREFIX)):
            violations.append(f"path outside allowed scope: {raw}")
            continue
        if plan_set and norm not in plan_set:
            warnings.append(f"path not named by the approved plan: {raw}")
    return GuardResult(ok=not violations, violations=violations, warnings=warnings)


def _test_function_names(source: str) -> set[str]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return set()
    return {
        node.name
        for node in ast.walk(tree)
        if isinstance(node, ast.FunctionDef) and node.name.startswith("test_")
    }


def _skip_marker_counts(source: str) -> dict[str, int]:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return {}
    counts: dict[str, int] = {}
    for node in ast.walk(tree):
        if not isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)):
            continue
        for decorator in node.decorator_list:
            target = decorator.func if isinstance(decorator, ast.Call) else decorator
            if isinstance(target, ast.Attribute) and target.attr in _SKIP_MARKER_ATTRS:
                counts[target.attr] = counts.get(target.attr, 0) + 1
    return counts


def _assert_count(source: str) -> int:
    try:
        tree = ast.parse(source)
    except SyntaxError:
        return 0
    return sum(1 for node in ast.walk(tree) if isinstance(node, ast.Assert))


def check_test_integrity(before: str, after: str) -> GuardResult:
    """Fails if a test_* function disappeared or a skip/xfail marker was added.

    Removing a pre-existing strict xfail while keeping the test function is
    allowed (it is not a removal). Fewer assertions than before is only a
    warning: it may be a legitimate simplification.
    """
    violations: list[str] = []
    warnings: list[str] = []

    removed = _test_function_names(before) - _test_function_names(after)
    if removed:
        violations.append(f"removed or renamed test functions: {sorted(removed)}")

    before_markers = _skip_marker_counts(before)
    after_markers = _skip_marker_counts(after)
    added_markers = {
        name
        for name in _SKIP_MARKER_ATTRS
        if after_markers.get(name, 0) > before_markers.get(name, 0)
    }
    if added_markers:
        violations.append(f"added pytest markers: {sorted(added_markers)}")

    if before and _assert_count(after) < _assert_count(before):
        warnings.append("fewer assert statements than before; verify no assertions were weakened")

    return GuardResult(ok=not violations, violations=violations, warnings=warnings)
