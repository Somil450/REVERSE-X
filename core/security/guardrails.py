"""Stage 13 security guardrails: audit logging, rate limiter, and prompt-injection fence."""

import re
import time
from collections import deque
from dataclasses import dataclass, field
from datetime import UTC, datetime
from typing import Any

_INJECTION_PATTERNS = [
    re.compile(r"ignore\s+(all\s+)?previous\s+instructions", re.IGNORECASE),
    re.compile(r"system\s+prompt", re.IGNORECASE),
    re.compile(r"navigate\s+to\s+https?://", re.IGNORECASE),
    re.compile(r"exfiltrate|reveal\s+api\s+key", re.IGNORECASE),
]


@dataclass
class AuditEntry:
    """Immutable security audit log entry."""

    timestamp: datetime
    job_id: str
    actor: str
    action: str
    allowed: bool
    reason: str
    metadata: dict[str, Any] = field(default_factory=dict)


class SecurityAuditLogger:
    """Records all policy checks, blocks, approvals, and cancellations."""

    def __init__(self) -> None:
        self._entries: list[AuditEntry] = []

    def log(
        self,
        *,
        job_id: str,
        actor: str,
        action: str,
        allowed: bool,
        reason: str = "",
        metadata: dict[str, Any] | None = None,
    ) -> AuditEntry:
        entry = AuditEntry(
            timestamp=datetime.now(UTC),
            job_id=job_id,
            actor=actor,
            action=action,
            allowed=allowed,
            reason=reason,
            metadata=dict(metadata or {}),
        )
        self._entries.append(entry)
        return entry

    def list_entries(self, job_id: str | None = None) -> list[AuditEntry]:
        if job_id is None:
            return list(self._entries)
        return [e for e in self._entries if e.job_id == job_id]


class SlidingWindowRateLimiter:
    """Per-job / per-target sliding window request rate limiter."""

    def __init__(self, *, max_requests: int = 30, window_seconds: float = 1.0) -> None:
        self._max_requests = max_requests
        self._window = window_seconds
        self._timestamps: dict[str, deque[float]] = {}

    def allow(self, key: str) -> bool:
        now = time.monotonic()
        bucket = self._timestamps.setdefault(key, deque())
        while bucket and now - bucket[0] > self._window:
            bucket.popleft()
        if len(bucket) >= self._max_requests:
            return False
        bucket.append(now)
        return True


def fence_untrusted_text(raw_text: str, *, max_chars: int = 2000) -> tuple[str, bool]:
    """Wrap untrusted web text in strict delimiters and flag suspected prompt injection."""
    snippet = raw_text[:max_chars]
    suspicious = any(pat.search(snippet) for pat in _INJECTION_PATTERNS)
    fenced = f"<untrusted_observation>\n{snippet}\n</untrusted_observation>"
    return fenced, suspicious
