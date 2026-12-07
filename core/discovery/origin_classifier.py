"""Cross-domain origin discovery, classification, and authorization tracking."""

import ipaddress
from urllib.parse import urlparse

from core.domain.discovery import DiscoveredOrigin, OriginCategory

_CDN_SUFFIXES = (
    "gstatic.com",
    "googleapis.com",
    "ytimg.com",
    "ggpht.com",
    "cloudfront.net",
    "jsdelivr.net",
    "unpkg.com",
    "akamaized.net",
    "fastly.net",
    "cloudflare.com",
    "cdnjs.cloudflare.com",
    "bootstrapcdn.com",
)
_ANALYTICS_SUFFIXES = (
    "google-analytics.com",
    "googletagmanager.com",
    "doubleclick.net",
    "googlesyndication.com",
    "segment.io",
    "segment.com",
    "mixpanel.com",
    "hotjar.com",
    "clarity.ms",
    "sentry.io",
    "datadoghq.com",
)
_INTERNAL_SERVICE_PREFIXES = ("api.", "graphql.", "auth.", "backend.", "gateway.", "ws.", "rpc.")


def _host_matches_suffix(host: str, suffixes: tuple[str, ...]) -> bool:
    return any(host == s or host.endswith(f".{s}") for s in suffixes)


def _same_registrable_domain(h1: str, h2: str) -> bool:
    if not h1 or not h2:
        return False
    if h1 == h2:
        return True
    p1 = h1.split(".")
    p2 = h2.split(".")
    if len(p1) >= 2 and len(p2) >= 2:
        if p1[-2:] == p2[-2:]:
            return True
        # Brand-TLD sister domains (e.g. about.youtube vs www.youtube.com)
        if len(p1) == 2 and len(p2) >= 2 and p1[1] == p2[-2]:
            return True
        if len(p2) == 2 and len(p1) >= 2 and p2[1] == p1[-2]:
            return True
    return False


def classify_origin(url: str, *, target_url: str, relationship: str) -> OriginCategory:
    """Classify a discovered origin based on host relation and observed usage."""
    parsed_u = urlparse(url)
    parsed_t = urlparse(target_url)
    h_u = (parsed_u.hostname or "").lower()
    h_t = (parsed_t.hostname or "").lower()

    if _host_matches_suffix(h_u, _ANALYTICS_SUFFIXES):
        return "analytics_service"
    if _host_matches_suffix(h_u, _CDN_SUFFIXES):
        return "cdn"

    same_root = _same_registrable_domain(h_u, h_t)
    different_port_same_host = h_u == h_t and parsed_u.port != parsed_t.port
    if same_root or different_port_same_host:
        if (
            relationship == "api_backend"
            or h_u.startswith(_INTERNAL_SERVICE_PREFIXES)
            or different_port_same_host
        ):
            return "internal_service"
        return "related_website"

    if relationship in {"api_backend", "script_asset", "stylesheet_asset"}:
        return "external_dependency"
    return "unknown_origin"


def is_ip_or_private_literal(host: str) -> bool:
    """Return True if host is an IP literal outside loopback or a metadata domain."""
    if host in {"metadata.google.internal", "169.254.169.254"}:
        return True
    try:
        ip = ipaddress.ip_address(host)
        return not ip.is_loopback
    except ValueError:
        return False


class OriginTracker:
    """Accumulates unique domains, subdomains, CDNs, and backend origins during discovery."""

    def __init__(self, target_url: str) -> None:
        self._target_url = target_url
        self._origins: dict[str, DiscoveredOrigin] = {}

    def record(
        self,
        url: str,
        *,
        source_url: str,
        relationship: str,
        authorized: bool,
        blocked_policy: bool = False,
    ) -> DiscoveredOrigin | None:
        parsed = urlparse(url.strip())
        if parsed.scheme not in {"http", "https"} or not parsed.netloc or not parsed.hostname:
            return None
        origin = f"{parsed.scheme.lower()}://{parsed.netloc.lower()}"
        host = parsed.hostname.lower()
        existing = self._origins.get(origin)
        category = classify_origin(url, target_url=self._target_url, relationship=relationship)

        if existing is None:
            status = (
                "authorized"
                if authorized
                else (
                    "blocked_policy"
                    if (blocked_policy or is_ip_or_private_literal(host))
                    else "pending_approval"
                )
            )
            entry = DiscoveredOrigin(
                origin=origin,
                host=host,
                sample_urls=[url.strip()],
                source_pages=[source_url] if source_url else [],
                relationship=relationship,
                category=category,
                authorized=authorized,
                approval_status=status,  # type: ignore[arg-type]
                request_count=1,
            )
            self._origins[origin] = entry
            return entry

        existing.request_count += 1
        if len(existing.sample_urls) < 5 and url.strip() not in existing.sample_urls:
            existing.sample_urls.append(url.strip())
        if (
            source_url
            and len(existing.source_pages) < 5
            and source_url not in existing.source_pages
        ):
            existing.source_pages.append(source_url)
        if authorized:
            existing.authorized = True
            existing.approval_status = "authorized"
        return existing

    def mark_authorized(self, hosts: list[str]) -> list[str]:
        """Mark origins matching approved hosts as authorized and return matched origins."""
        approved = {h.lower().strip() for h in hosts if h.strip()}
        matched: list[str] = []
        for orig, entry in self._origins.items():
            if entry.host in approved or any(entry.host.endswith(f".{h}") for h in approved):
                entry.authorized = True
                entry.approval_status = "authorized"
                matched.append(orig)
        return matched

    def list_all(self) -> list[DiscoveredOrigin]:
        return sorted(
            self._origins.values(),
            key=lambda o: (o.authorized, o.request_count, o.origin),
            reverse=True,
        )
