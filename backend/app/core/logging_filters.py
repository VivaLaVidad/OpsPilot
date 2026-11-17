"""Small, conservative redaction processors for structured log events."""

import re
from collections.abc import Mapping, MutableMapping
from typing import Any, cast

REDACTED = "[REDACTED]"
SENSITIVE_KEYS = {
    "authorization",
    "proxy_authorization",
    "cookie",
    "set_cookie",
    "password",
    "passwd",
    "secret",
    "api_key",
    "apikey",
    "access_token",
    "accesstoken",
    "refresh_token",
    "refreshtoken",
    "token",
    "database_url",
    "databaseurl",
    "dsn",
}

_USERINFO_URL = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://)([^/@\s]+)@")
_URL_QUERY = re.compile(r"(?i)(\b[a-z][a-z0-9+.-]*://[^\s?#\"']+)\?[^\s#\"']*")
_QUERY_SECRET = re.compile(
    r"(?i)([?&;](?:password|passwd|secret|api[-_]?key|apikey|access[-_]?token|accesstoken|refresh[-_]?token|refreshtoken|token)=)[^&#\s]+"
)
_INLINE_SECRET = re.compile(
    r"(?i)\b(password|passwd|secret|api[-_]?key|apikey|access[-_]?token|accesstoken|refresh[-_]?token|refreshtoken|database[-_]?url|databaseurl|dsn)\s*([=:])\s*([^\s,;&]+)"
)
_BEARER = re.compile(r"(?i)\bBearer\s+[A-Za-z0-9._~+/-]+=*")


def _normalize_key(key: object) -> str:
    value = re.sub(r"([a-z0-9])([A-Z])", r"\1_\2", str(key))
    return re.sub(r"[^a-z0-9]+", "_", value.lower()).strip("_")


def _is_sensitive_key(key: object) -> bool:
    normalized = _normalize_key(key)
    if normalized in SENSITIVE_KEYS:
        return True
    suffixes = (
        "_authorization",
        "_cookie",
        "_password",
        "_passwd",
        "_secret",
        "_api_key",
        "_access_token",
        "_refresh_token",
        "_database_url",
        "_dsn",
    )
    return normalized.endswith(suffixes)


def redact_text(value: str) -> str:
    """Redact credentials in URLs and common key/value representations."""
    value = _USERINFO_URL.sub(rf"\1{REDACTED}@", value)
    value = _URL_QUERY.sub(r"\1", value)
    value = _QUERY_SECRET.sub(rf"\1{REDACTED}", value)
    value = _INLINE_SECRET.sub(rf"\1\2{REDACTED}", value)
    return _BEARER.sub(f"Bearer {REDACTED}", value)


def redact_value(value: Any) -> Any:
    """Recursively redact secret-bearing keys and credential-like strings."""
    if isinstance(value, Mapping):
        result: dict[str, Any] = {}
        for key, nested in value.items():
            if _is_sensitive_key(key):
                result[str(key)] = REDACTED
            else:
                result[str(key)] = redact_value(nested)
        return result
    if isinstance(value, tuple):
        return tuple(redact_value(item) for item in value)
    if isinstance(value, list):
        return [redact_value(item) for item in value]
    if isinstance(value, set):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, bytes):
        return redact_text(value.decode("utf-8", errors="replace"))
    if isinstance(value, BaseException):
        return {"exception_type": type(value).__name__}
    # Never serialize arbitrary object reprs; they can contain credentials.
    return f"<{type(value).__name__}>"


def redact_log_event(
    _: Any, __: str, event_dict: MutableMapping[str, Any]
) -> MutableMapping[str, Any]:
    """structlog processor applied immediately before JSON serialization."""
    return cast(MutableMapping[str, Any], redact_value(event_dict))
