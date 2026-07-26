"""Deterministic secret redaction for untrusted repository and context text."""

from __future__ import annotations

import re

_PRIVATE_KEY = re.compile(
    r"-----BEGIN (?:[A-Z0-9 ]+ )?PRIVATE KEY-----.*?"
    r"-----END (?:[A-Z0-9 ]+ )?PRIVATE KEY-----",
    re.DOTALL,
)
_GITHUB_TOKEN = re.compile(
    r"\b(?:gh(?:p|o|u|s|r)_[A-Za-z0-9]{36,}|github_pat_[A-Za-z0-9_]{20,})\b"
)
_AWS_ACCESS_KEY = re.compile(r"\b(?:AKIA|ASIA)[A-Z0-9]{16}\b")
_AUTHORIZATION_BEARER = re.compile(
    r"(?im)(?P<prefix>\bauthorization\s*:\s*bearer[ \t]+)"
    r"(?P<value>[A-Za-z0-9._~+/=-]{8,})"
)
_JWT = re.compile(
    r"\beyJ[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\.[A-Za-z0-9_-]{5,}\b"
)
_PROVIDER_TOKEN = re.compile(
    r"\b(?:"
    r"sk-(?:proj-|live-)?[A-Za-z0-9_-]{12,}"
    r"|xox[baprs]-[A-Za-z0-9-]{10,}"
    r"|glpat-[A-Za-z0-9_-]{12,}"
    r"|AIza[A-Za-z0-9_-]{20,}"
    r")\b"
)
_REDACTED_VALUE = re.compile(r"^\[REDACTED:[A-Z0-9_]+\]$")
_DATABASE_PASSWORD = re.compile(
    r"(?P<prefix>\b(?:postgres(?:ql)?|mysql|mariadb|mongodb(?:\+srv)?|redis)"
    r"://[^:\s/@]+:)(?P<value>[^@\s/]+)(?P<suffix>@)",
    re.IGNORECASE,
)
_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?im)^(?P<prefix>\s*(?:export\s+)?"
    r"(?P<name>(?=[A-Za-z_])[A-Za-z0-9_.-]*)\s*(?::=|=>|=|:)\s*)"
    r"(?P<quote>[\"']?)(?P<value>[^\r\n\"']*)(?P=quote)(?P<suffix>\s*,?\s*)$",
    re.IGNORECASE,
)
_QUOTED_SENSITIVE_ASSIGNMENT = re.compile(
    r"(?im)^(?P<prefix>\s*[\"']"
    r"(?P<name>(?=[A-Za-z_])[A-Za-z0-9_.-]*)[\"']\s*:\s*)"
    r"(?P<quote>[\"'])(?P<value>.*)(?P=quote)(?P<suffix>\s*,?\s*)$",
    re.IGNORECASE,
)
_SENSITIVE_NAME_SUFFIXES = (
    "password",
    "passwd",
    "api_key",
    "apikey",
    "client_secret",
    "secret_access_key",
    "token",
    "access_token",
    "auth_token",
    "bearer_token",
    "github_token",
    "refresh_token",
    "api_token",
)


def _preserve_newlines(placeholder: str, value: str) -> str:
    """Replace a multiline value without changing later line coordinates."""

    return placeholder + ("\n" * value.count("\n"))


def _redact_private_key(match: re.Match[str]) -> str:
    return _preserve_newlines("[REDACTED:PRIVATE_KEY]", match.group(0))


def _normalized_assignment_name(name: str) -> str:
    return re.sub(r"[.-]+", "_", name.casefold())


def _is_sensitive_assignment_name(name: str) -> bool:
    normalized = _normalized_assignment_name(name)
    return any(
        normalized == suffix or normalized.endswith(f"_{suffix}")
        for suffix in _SENSITIVE_NAME_SUFFIXES
    )


def _assignment_type(name: str, value: str) -> str:
    normalized_name = _normalized_assignment_name(name)
    if _GITHUB_TOKEN.search(value):
        return "GITHUB_TOKEN"
    if _AWS_ACCESS_KEY.search(value):
        return "AWS_ACCESS_KEY"
    if "password" in normalized_name or "passwd" in normalized_name:
        return "PASSWORD"
    if "client_secret" in normalized_name or "client-secret" in normalized_name:
        return "CLIENT_SECRET"
    if "secret_access_key" in normalized_name or "secret-access-key" in normalized_name:
        return "AWS_SECRET_ACCESS_KEY"
    if "api_key" in normalized_name or "apikey" in normalized_name:
        return "API_KEY"
    return "TOKEN"


def _redact_assignment(match: re.Match[str]) -> str:
    prefix = match.group("prefix")
    name = match.group("name")
    quote = match.group("quote")
    value = match.group("value")
    suffix = match.group("suffix")
    if not _is_sensitive_assignment_name(name):
        return match.group(0)
    if _REDACTED_VALUE.fullmatch(value):
        return match.group(0)
    placeholder = f"[REDACTED:{_assignment_type(name, value)}]"
    return f"{prefix}{quote}{placeholder}{quote}{suffix}"


def redact_text(text: str) -> str:
    """Return text with supported secret-like values replaced by typed markers.

    The function is pure, deterministic, and preserves the number of newline
    characters so evidence line numbers remain tied to the original byte stream.
    """

    redacted = _PRIVATE_KEY.sub(_redact_private_key, text)
    redacted = _QUOTED_SENSITIVE_ASSIGNMENT.sub(_redact_assignment, redacted)
    redacted = _SENSITIVE_ASSIGNMENT.sub(_redact_assignment, redacted)
    redacted = _DATABASE_PASSWORD.sub(
        lambda match: (
            f"{match.group('prefix')}[REDACTED:PASSWORD]{match.group('suffix')}"
        ),
        redacted,
    )
    redacted = _AUTHORIZATION_BEARER.sub(
        lambda match: f"{match.group('prefix')}[REDACTED:BEARER_TOKEN]",
        redacted,
    )
    redacted = _JWT.sub("[REDACTED:JWT]", redacted)
    redacted = _PROVIDER_TOKEN.sub("[REDACTED:PROVIDER_TOKEN]", redacted)
    redacted = _GITHUB_TOKEN.sub("[REDACTED:GITHUB_TOKEN]", redacted)
    return _AWS_ACCESS_KEY.sub("[REDACTED:AWS_ACCESS_KEY]", redacted)
