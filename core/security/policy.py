"""Security policy enforcement, SSRF defense, and secret redaction."""

import ipaddress
import re
import socket
from typing import Any
from urllib.parse import urljoin, urlparse

from core.domain.models import ScopePolicy
from core.exceptions import PolicyViolationError

_SENSITIVE_KEY_RE = re.compile(
    r"(token|secret|password|passwd|pwd|auth|session|cookie|jwt|api[_-]?key|credential|ssn|credit)",
    re.IGNORECASE,
)
_BEARER_RE = re.compile(r"(Bearer\s+)[A-Za-z0-9\-._~+/]+=*", re.IGNORECASE)
_JWT_RE = re.compile(r"eyJ[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}\.[A-Za-z0-9_-]{8,}")

_DESTRUCTIVE_KEYWORDS = (
    "delete account",
    "remove account",
    "close account",
    "pay now",
    "confirm payment",
    "place order",
    "checkout",
    "wire transfer",
    "send email",
    "drop table",
)


class SecurityPolicyEngine:
    """Deterministic pre-execution authorization and redaction gate."""

    def __init__(self, policy: ScopePolicy) -> None:
        self.policy = policy

    def validate_url(self, url: str) -> str:
        """Validate URL scheme, host allowlist, SSRF constraints, and blocked path patterns."""
        return self._validate_url_core(url, enforce_domain_allowlist=True)

    def validate_public_asset_url(self, url: str) -> str:
        """Validate SSRF/scheme/path rules for passive static CDN assets outside allowed_domains."""
        return self._validate_url_core(url, enforce_domain_allowlist=False)

    def _validate_url_core(self, url: str, *, enforce_domain_allowlist: bool) -> str:
        """Shared URL validation helper enforcing SSRF and optional domain allowlisting."""
        parsed = urlparse(url.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.hostname:
            raise PolicyViolationError(
                f"Blocked unsupported URL scheme or missing host: {url}",
                details={"url": url},
            )

        host = parsed.hostname.lower()

        # Check blocked path patterns (e.g. benchmark reset endpoints /__bench/)
        full_path = parsed.path or "/"
        for pattern in self.policy.blocked_path_patterns:
            if pattern and pattern in full_path:
                raise PolicyViolationError(
                    f"Blocked path matching restricted pattern '{pattern}': {full_path}",
                    details={"url": url, "pattern": pattern},
                )

        # SSRF / private IP guard (literal IP + DNS resolution defense)
        is_loopback = host in {"localhost", "127.0.0.1", "::1"}
        self._assert_ip_allowed(host, url=url, is_loopback_name=is_loopback)

        # Domain allowlist check
        if enforce_domain_allowlist and self.policy.allowed_domains:
            allowed = {d.lower().strip() for d in self.policy.allowed_domains if d.strip()}
            if host not in allowed and not any(host.endswith(f".{d}") for d in allowed):
                raise PolicyViolationError(
                    f"Target host '{host}' is outside allowed_domains",
                    details={"url": url, "allowed_domains": sorted(allowed)},
                )

        # Resolve DNS for non-literal hostnames to block DNS-rebinding / localtest.me -> 127.0.0.1
        try:
            ipaddress.ip_address(host)
        except ValueError:
            if not is_loopback:
                try:
                    addr_info = socket.getaddrinfo(host, None, type=socket.SOCK_STREAM)
                    for entry in addr_info:
                        resolved_ip = entry[4][0]
                        self._check_ip_obj(
                            ipaddress.ip_address(resolved_ip),
                            url=url,
                            host=f"{host}->{resolved_ip}",
                        )
                except OSError:
                    # Unresolvable synthetic/offline hostname allowed only if domain is allowlisted
                    pass

        return url.strip()

    def _assert_ip_allowed(self, host: str, *, url: str, is_loopback_name: bool) -> None:
        try:
            ip = ipaddress.ip_address(host)
            self._check_ip_obj(ip, url=url, host=host)
        except ValueError:
            if is_loopback_name and not self.policy.allow_local_benchmark:
                raise PolicyViolationError(
                    f"Loopback target '{host}' requires allow_local_benchmark=True",
                    details={"url": url, "host": host},
                ) from None
            if host in {"metadata.google.internal", "169.254.169.254"}:
                raise PolicyViolationError(
                    f"Blocked cloud metadata hostname: {host}",
                    details={"url": url, "host": host},
                ) from None

    def _check_ip_obj(
        self, ip: ipaddress.IPv4Address | ipaddress.IPv6Address, *, url: str, host: str
    ) -> None:
        if ip.is_link_local or ip.is_multicast or ip.is_reserved or ip.is_unspecified:
            raise PolicyViolationError(
                f"Blocked non-routable/metadata IP address: {host}",
                details={"url": url, "host": host},
            )
        if ip.is_private and not (ip.is_loopback and self.policy.allow_local_benchmark):
            raise PolicyViolationError(
                f"Blocked private network IP address: {host}",
                details={"url": url, "host": host},
            )

    def validate_redirect(self, *, base_url: str, location: str) -> str:
        """Resolve and validate an HTTP redirect Location header against SSRF & scope rules."""
        resolved = urljoin(base_url, location)
        return self.validate_url(resolved)

    def validate_http_method(self, method: str) -> str:
        """Ensure HTTP method is explicitly allowed by policy."""
        normalized = method.upper().strip()
        if normalized not in set(self.policy.allowed_methods):
            raise PolicyViolationError(
                f"HTTP method '{normalized}' is not permitted by scope policy",
                details={"method": normalized, "allowed": self.policy.allowed_methods},
            )
        return normalized

    def is_consequential_action(self, label: str, *, method: str | None = None) -> bool:
        """Detect potentially destructive UI/API actions requiring approval."""
        if not self.policy.require_approval_for_destructive:
            return False
        if method and method.upper() == "DELETE":
            return True
        lowered = label.lower().strip()
        return any(kw in lowered for kw in _DESTRUCTIVE_KEYWORDS)

    @staticmethod
    def redact_text(value: str) -> str:
        """Redact Bearer tokens and JWTs from free-form text."""
        redacted = _BEARER_RE.sub(r"\1[REDACTED]", value)
        return _JWT_RE.sub("[REDACTED_JWT]", redacted)

    @staticmethod
    def redact_mapping(data: dict[str, Any]) -> tuple[dict[str, Any], list[str]]:
        """Recursively redact sensitive keys/values, returning (clean_dict, redacted_keys)."""
        redacted_keys: list[str] = []

        def _walk(obj: Any, prefix: str = "") -> Any:
            if isinstance(obj, dict):
                out: dict[str, Any] = {}
                for k, v in obj.items():
                    key_str = str(k)
                    path = f"{prefix}.{key_str}" if prefix else key_str
                    if _SENSITIVE_KEY_RE.search(key_str):
                        out[key_str] = "[REDACTED]"
                        redacted_keys.append(path)
                    else:
                        out[key_str] = _walk(v, path)
                return out
            if isinstance(obj, list):
                return [_walk(item, f"{prefix}[]") for item in obj]
            if isinstance(obj, str):
                return SecurityPolicyEngine.redact_text(obj)
            return obj

        cleaned = _walk(data)
        return cleaned, sorted(set(redacted_keys))
