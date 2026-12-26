"""Structured JSON logging with secret redaction.

No bare ``print()`` calls in application code. Sensitive values (credentials,
tokens, auth headers, DSN passwords) are redacted before emission.
"""

from __future__ import annotations

import json
import logging as std_logging
import re
import sys
from datetime import UTC, datetime
from typing import Any

_SENSITIVE_KEY_RE = re.compile(
    r"(token|secret|password|passwd|api[_-]?key|authorization|credential|dsn)", re.IGNORECASE
)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9._~+/=-]+", re.IGNORECASE)
_SECRET_PAIR_RE = re.compile(
    r"(?i)((?:api[_-]?key|token|secret|password)\s*[=:]\s*)[^\s,;\"']+"
)
_DSN_PASSWORD_RE = re.compile(r"(://[^:/@\s]+:)([^@\s]+)(@)")


def redact_text(text: str) -> str:
    """Redact common secret patterns embedded in free-form text."""
    text = _BEARER_RE.sub(r"\1<redacted>", text)
    text = _SECRET_PAIR_RE.sub(r"\1<redacted>", text)
    text = _DSN_PASSWORD_RE.sub(r"\1<redacted>\3", text)
    return text


def _is_sensitive_key(key: str) -> bool:
    return bool(_SENSITIVE_KEY_RE.search(key))


def redact_value(value: Any) -> Any:
    """Recursively redact sensitive keys and embedded secret patterns."""
    if isinstance(value, dict):
        result: dict[str, Any] = {}
        for key, item in value.items():
            key_str = str(key)
            if _is_sensitive_key(key_str):
                result[key_str] = "<redacted>"
            else:
                result[key_str] = redact_value(item)
        return result
    if isinstance(value, list | tuple):
        return [redact_value(item) for item in value]
    if isinstance(value, str):
        return redact_text(value)
    return value


class JsonFormatter(std_logging.Formatter):
    """Machine-readable single-line JSON log formatter."""

    def format(self, record: std_logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": redact_text(record.getMessage()),
        }
        extra_fields = getattr(record, "extra_fields", None)
        if isinstance(extra_fields, dict):
            payload.update(redact_value(extra_fields))
        if record.exc_info:
            payload["exception"] = redact_text(self.formatException(record.exc_info))
        return json.dumps(payload, ensure_ascii=False, separators=(",", ":"), default=str)


def configure_logging(level: str = "INFO") -> None:
    """Configure the root logger once with JSON output to stderr."""
    handler = std_logging.StreamHandler(sys.stderr)
    handler.setFormatter(JsonFormatter())
    root = std_logging.getLogger()
    root.handlers = [handler]
    root.setLevel(level.upper())
    # httpx logs full URLs at INFO; keep it quieter.
    std_logging.getLogger("httpx").setLevel(std_logging.WARNING)


def get_logger(name: str) -> std_logging.Logger:
    return std_logging.getLogger(name)


def log_event(logger: std_logging.Logger, level: int, message: str, **fields: Any) -> None:
    """Emit a structured log line with safe extra fields."""
    logger.log(level, message, extra={"extra_fields": fields})
