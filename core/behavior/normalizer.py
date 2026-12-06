"""Dynamic value normalizer for deterministic behavioral comparison and state learning."""

import re
from typing import Any

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
_ISO_TS_RE = re.compile(r"^\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(\.\d+)?(Z|[+-]\d{2}:\d{2})?$")
_EPHEMERAL_KEYS = {
    "timestamp",
    "created_at",
    "updated_at",
    "request_id",
    "trace_id",
    "session_id",
    "nonce",
    "expires_at",
}


def normalize_dynamic_values(value: Any, *, key_name: str = "") -> Any:
    """Normalize timestamps, UUIDs, and session/request IDs for stable equivalence checks."""
    lowered_key = key_name.lower()
    if lowered_key in _EPHEMERAL_KEYS and isinstance(value, (str, int, float)):
        return f"<DYNAMIC:{lowered_key}>"

    if isinstance(value, dict):
        return {
            str(k): normalize_dynamic_values(v, key_name=str(k))
            for k, v in sorted(value.items(), key=lambda kv: str(kv[0]))
        }
    if isinstance(value, list):
        return [normalize_dynamic_values(item) for item in value]
    if isinstance(value, str):
        if _UUID_RE.match(value):
            return "<UUID>"
        if _ISO_TS_RE.match(value):
            return "<TIMESTAMP>"
    return value
