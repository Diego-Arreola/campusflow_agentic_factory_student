"""Shared secret-pattern detection and redaction for Security Agent evidence."""

from __future__ import annotations

import re

SECRET_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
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


def sanitize_security_text(text: str) -> str:
    for _, pattern in SECRET_PATTERNS:
        text = pattern.sub("[REDACTED]", text)
    return text


def contains_secret_material(text: str) -> bool:
    return any(pattern.search(text) for _, pattern in SECRET_PATTERNS)
