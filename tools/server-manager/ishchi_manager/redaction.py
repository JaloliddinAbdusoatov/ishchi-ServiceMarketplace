"""Sanitization and redaction helpers for logs, command output, and UI display."""
import re

_PATTERNS = (
    (re.compile(r"(?i)(Bearer\s+)[A-Za-z0-9._\-]+"), r"\1[REDACTED]"),
    (re.compile(r"(?i)\b(password|passwd|secret|token|authorization|cookie|api[_-]?key|bot[_-]?token)\s*([:=])\s*[^\s,;\"']+"), r"\1\2[REDACTED]"),
    (re.compile(r"\b[0-9a-f]{48}\.invalid\b", re.IGNORECASE), "[REDACTED_CONNECTOR_HOST]"),
    (re.compile(r"\+\d{9,15}"), "[REDACTED_PHONE]"),
    (re.compile(r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"), "[REDACTED_EMAIL]"),
)


def redact_text(text: str) -> str:
    """Redact credentials, tokens, private connector hostnames, and personal identifiers."""
    out = str(text)
    for pattern, repl in _PATTERNS:
        out = pattern.sub(repl, out)
    return out
