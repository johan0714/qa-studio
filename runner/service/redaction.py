"""Redacción de secretos en salidas del runner (sin compartir secretos entre proyectos)."""

import re

_PATTERNS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?i)(authorization\s*:\s*bearer\s+)[^\s\"']+"), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"(?i)(bearer\s+)[A-Za-z0-9._\-]{16,}"), r"\1[REDACTED_TOKEN]"),
    (re.compile(r"\b(ghp|gho|ghu|ghs|ghr)_[A-Za-z0-9]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bgithub_pat_[A-Za-z0-9_]{20,}\b"), "[REDACTED_GH_TOKEN]"),
    (re.compile(r"\bsk-[A-Za-z0-9_\-]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"\bAIza[0-9A-Za-z\-_]{20,}\b"), "[REDACTED_API_KEY]"),
    (re.compile(r"(?i)([a-z][a-z0-9+.\-]*://[^:\s/@]+:)([^@\s/]+)(@)"), r"\1[REDACTED_PASS]\3"),
    (
        re.compile(
            r"(?i)\b(password|passwd|pwd|secret|secret_key|api_key|token|access_token|"
            r"refresh_token|private_key)\s*([=:])\s*([^\s,'\"&;]+)"
        ),
        r"\1\2[REDACTED]",
    ),
)


def redact_runner_output(text: str, extra_secrets: tuple[str, ...] = ()) -> str:
    """Elimina tokens, credenciales y secretos transitorios del trabajo antes de devolver logs."""
    if not text:
        return text
    redacted = text
    for secret in extra_secrets:
        if secret and len(secret) >= 4:
            redacted = redacted.replace(secret, "[REDACTED_SECRET]")
    for pattern, replacement in _PATTERNS:
        redacted = pattern.sub(replacement, redacted)
    return redacted
