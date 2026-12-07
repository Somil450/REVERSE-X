"""Intelligent URL frontier, canonicalization, route abstraction, and loop prevention."""

import heapq
import re
from collections import defaultdict, deque
from typing import Literal
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

from core.domain.discovery import FrontierEntry

_VOLATILE_QUERY_PREFIXES = ("utm_",)
_VOLATILE_QUERY_KEYS = {
    "fbclid",
    "gclid",
    "mc_eid",
    "mc_cid",
    "jsessionid",
    "phpsessid",
    "sid",
    "sessionid",
    "session_id",
    "_t",
    "_ts",
    "cb",
    "cachebuster",
}
_PAGINATION_QUERY_KEYS = {
    "page",
    "p",
    "pg",
    "offset",
    "limit",
    "start",
    "cursor",
    "year",
    "month",
    "day",
}

_UUID_RE = re.compile(
    r"^[0-9a-f]{8}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{4}-[0-9a-f]{12}$", re.IGNORECASE
)
_HEX_RE = re.compile(r"^[0-9a-f]{16,}$", re.IGNORECASE)
_INT_RE = re.compile(r"^\d+$")
_DATE_RE = re.compile(r"^\d{4}-\d{2}(?:-\d{2})?$")


def canonicalize_url(url: str) -> str:
    """Normalize URL scheme/host/path/query while keeping meaningful SPA hash routes."""
    parsed = urlparse(url.strip())
    scheme = (parsed.scheme or "http").lower()
    host = (parsed.hostname or "").lower()
    port = parsed.port
    if port is None or (scheme == "http" and port == 80) or (scheme == "https" and port == 443):
        netloc = host
    else:
        netloc = f"{host}:{port}"

    path = re.sub(r"/{2,}", "/", parsed.path or "/")
    if len(path) > 1 and path.endswith("/"):
        path = path[:-1]

    kept_params: list[tuple[str, str]] = []
    for k, v in parse_qsl(parsed.query, keep_blank_values=True):
        kl = k.lower()
        if kl in _VOLATILE_QUERY_KEYS or kl.startswith(_VOLATILE_QUERY_PREFIXES):
            continue
        kept_params.append((k, v))
    kept_params.sort(key=lambda pair: (pair[0], pair[1]))
    query = urlencode(kept_params, doseq=True)

    fragment = parsed.fragment if parsed.fragment.startswith("/") else ""
    return urlunparse((scheme, netloc, path, "", query, fragment))


def abstract_route_pattern(url: str) -> str:
    """Convert numeric IDs, UUIDs, dates, and pagination params into a canonical route template."""
    parsed = urlparse(canonicalize_url(url))
    path = parsed.fragment[1:] if parsed.fragment.startswith("/") else (parsed.path or "/")
    segs: list[str] = []
    for seg in path.split("/"):
        if not seg:
            continue
        if _INT_RE.match(seg):
            segs.append("{int}")
        elif _UUID_RE.match(seg):
            segs.append("{uuid}")
        elif _DATE_RE.match(seg):
            segs.append("{date}")
        elif _HEX_RE.match(seg):
            segs.append("{hex}")
        else:
            segs.append(seg)
    norm_path = "/" + "/".join(segs) if segs else "/"

    q_parts: list[str] = []
    for k, v in parse_qsl(parsed.query, keep_blank_values=True):
        kl = k.lower()
        if kl in _PAGINATION_QUERY_KEYS:
            q_parts.append(f"{k}={{num}}")
        elif _INT_RE.match(v):
            q_parts.append(f"{k}={{int}}")
        elif _DATE_RE.match(v):
            q_parts.append(f"{k}={{date}}")
        else:
            q_parts.append(f"{k}=*")
    q_str = "&".join(sorted(q_parts))
    return f"{norm_path}?{q_str}" if q_str else norm_path


class ExplorationFrontier:
    """Persistent frontier scheduler supporting BFS, DFS, priority, and pattern caps."""

    def __init__(
        self,
        *,
        strategy: Literal["bfs", "dfs", "priority"] = "priority",
        max_depth: int = 5,
        max_per_route_pattern: int = 8,
    ) -> None:
        self.strategy = strategy
        self.max_depth = max_depth
        self.max_per_route_pattern = max_per_route_pattern
        self._seq = 0
        self._bfs_dfs: deque[tuple[int, str]] = deque()
        self._pq: list[tuple[int, int, int, str]] = []
        self._entries: dict[str, FrontierEntry] = {}
        self._pattern_counts: dict[str, int] = defaultdict(int)
        self._queued_keys: set[str] = set()

    @property
    def entries(self) -> dict[str, FrontierEntry]:
        return self._entries

    @property
    def pattern_counts(self) -> dict[str, int]:
        return dict(self._pattern_counts)

    def restore(self, entries: list[FrontierEntry]) -> None:
        """Reload persisted frontier entries from a checkpoint for pause/resume."""
        for entry in entries:
            canon = entry.canonical_url or canonicalize_url(entry.url)
            self._entries[canon] = entry
            if entry.status in {"visited", "failed"}:
                self._pattern_counts[entry.route_pattern] += 1
            elif entry.status == "pending":
                self._enqueue_active(canon, entry.depth, entry.priority)

    def _enqueue_active(self, canonical: str, depth: int, priority: int) -> None:
        if canonical in self._queued_keys:
            return
        self._queued_keys.add(canonical)
        if self.strategy == "priority":
            self._seq += 1
            heapq.heappush(self._pq, (priority, self._seq, depth, canonical))
        else:
            self._bfs_dfs.append((depth, canonical))

    def enqueue(
        self,
        url: str,
        *,
        depth: int,
        source_url: str = "",
        discovery_kind: str = "link",
        base_priority: int = 3,
    ) -> FrontierEntry | None:
        """Canonicalize URL, check depth/pattern loop caps, and push to frontier."""
        canonical = canonicalize_url(url)
        if canonical in self._entries:
            return None
        if depth > self.max_depth:
            return None

        pattern = abstract_route_pattern(canonical)
        seen_for_pattern = self._pattern_counts.get(pattern, 0)
        if seen_for_pattern >= self.max_per_route_pattern:
            entry = FrontierEntry(
                url=url,
                canonical_url=canonical,
                route_pattern=pattern,
                depth=depth,
                priority=99,
                source_url=source_url,
                discovery_kind=discovery_kind,
                status="skipped_pattern_cap",
            )
            self._entries[canonical] = entry
            return entry

        # Prioritize unseen route patterns and structured navigation/sitemaps over pagination
        unseen_bonus = -2 if seen_for_pattern == 0 else 2
        kind_weight = {
            "seed": 0,
            "sitemap": 1,
            "nav": 1,
            "client_route": 1,
            "form": 2,
            "dropdown": 2,
            "modal": 2,
            "tab": 2,
            "link": 3,
            "footer": 4,
            "scroll": 5,
            "pagination": 6,
        }.get(discovery_kind, 4)
        score = max(0, base_priority + kind_weight + unseen_bonus + min(depth, 5))

        entry = FrontierEntry(
            url=url,
            canonical_url=canonical,
            route_pattern=pattern,
            depth=depth,
            priority=score,
            source_url=source_url,
            discovery_kind=discovery_kind,
            status="pending",
        )
        self._entries[canonical] = entry
        self._enqueue_active(canonical, depth, score)
        return entry

    def record_pending_origin(
        self,
        url: str,
        *,
        depth: int,
        source_url: str = "",
        discovery_kind: str = "external_link",
        blocked_policy: bool = False,
    ) -> FrontierEntry | None:
        """Track out-of-scope discovered URLs so batch origin approval can schedule them later."""
        canonical = canonicalize_url(url)
        if canonical in self._entries:
            return None
        entry = FrontierEntry(
            url=url,
            canonical_url=canonical,
            route_pattern=abstract_route_pattern(canonical),
            depth=depth,
            priority=8,
            source_url=source_url,
            discovery_kind=discovery_kind,
            status="blocked_policy" if blocked_policy else "pending_origin_approval",
        )
        self._entries[canonical] = entry
        return entry

    def authorize_host(self, host: str) -> int:
        """Promote pending_origin_approval URLs matching `host` into active pending queue."""
        host_l = host.lower().strip()
        promoted = 0
        for canon, entry in list(self._entries.items()):
            eh = (urlparse(canon).hostname or "").lower()
            if entry.status == "pending_origin_approval" and (
                eh == host_l or eh.endswith(f".{host_l}")
            ):
                entry.status = "pending"
                self._enqueue_active(canon, entry.depth, entry.priority)
                promoted += 1
        return promoted

    def pop_next(self) -> FrontierEntry | None:
        """Pop the next pending FrontierEntry according to strategy."""
        while True:
            canonical: str | None = None
            if self.strategy == "priority":
                if not self._pq:
                    return None
                _, _, _, canonical = heapq.heappop(self._pq)
            elif self.strategy == "dfs":
                if not self._bfs_dfs:
                    return None
                _, canonical = self._bfs_dfs.pop()
            else:
                if not self._bfs_dfs:
                    return None
                _, canonical = self._bfs_dfs.popleft()

            entry = self._entries.get(canonical)
            if entry is not None and entry.status == "pending":
                self._pattern_counts[entry.route_pattern] += 1
                return entry

    def mark_visited(self, canonical_url: str) -> None:
        entry = self._entries.get(canonical_url)
        if entry is not None:
            entry.status = "visited"

    def mark_failed(self, canonical_url: str) -> None:
        entry = self._entries.get(canonical_url)
        if entry is not None:
            entry.status = "failed"

    def mark_duplicate(self, canonical_url: str) -> None:
        entry = self._entries.get(canonical_url)
        if entry is not None:
            entry.status = "skipped_duplicate"

    def pending_entries(self) -> list[FrontierEntry]:
        return [e for e in self._entries.values() if e.status == "pending"]

    def all_entries(self) -> list[FrontierEntry]:
        return list(self._entries.values())
