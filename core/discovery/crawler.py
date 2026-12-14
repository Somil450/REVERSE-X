"""Graph-based recursive autonomous software discovery engine."""

import asyncio
import re
import sys
import time
from collections.abc import Awaitable, Callable
from typing import Any, Literal
from urllib.parse import urljoin, urlparse

import networkx as nx

from core.discovery.asset_analyzer import analyze_public_assets
from core.discovery.frontier import ExplorationFrontier, canonicalize_url
from core.discovery.origin_classifier import (
    OriginTracker,
    _same_registrable_domain,
    is_ip_or_private_literal,
)
from core.domain.discovery import (
    AppGraphEdge,
    ControlKind,
    DiscoveredControl,
    DiscoveryConfig,
    DiscoveryResult,
    ExplorationTelemetry,
    FailureCategory,
    FrameworkIndicator,
    PageFailureRecord,
    PageSnapshot,
)
from core.exceptions import PolicyViolationError
from core.interfaces.browser import BrowserDriver
from core.logging import get_logger
from core.security.policy import SecurityPolicyEngine
from core.verification.sandbox import safe_http_request

logger = get_logger(__name__)

_SITEMAP_LOC_RE = re.compile(r"<loc>\s*(https?://[^<\s]+)\s*</loc>", re.IGNORECASE)
_ROBOTS_SITEMAP_RE = re.compile(r"^Sitemap:\s*(https?://\S+)", re.IGNORECASE | re.MULTILINE)
_ANTIBOT_MARKERS = ("g-recaptcha", "h-captcha", "cf-turnstile", "verify you are human", "captcha")

ControlCheckHook = Callable[[], Awaitable[Literal["continue", "pause", "cancel"]]]
ProgressHook = Callable[[DiscoveryResult], Awaitable[None]]


def _current_memory_mb() -> float:
    """Measure resident process memory in MB using stdlib / OS APIs."""
    if sys.platform == "win32":
        try:
            import ctypes
            from ctypes import wintypes

            class _MemCounters(ctypes.Structure):
                _fields_ = [
                    ("cb", wintypes.DWORD),
                    ("PageFaultCount", wintypes.DWORD),
                    ("PeakWorkingSetSize", ctypes.c_size_t),
                    ("WorkingSetSize", ctypes.c_size_t),
                    ("QuotaPeakPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaPeakNonPagedPoolUsage", ctypes.c_size_t),
                    ("QuotaNonPagedPoolUsage", ctypes.c_size_t),
                    ("PagefileUsage", ctypes.c_size_t),
                    ("PeakPagefileUsage", ctypes.c_size_t),
                ]

            counters = _MemCounters()
            counters.cb = ctypes.sizeof(counters)
            handle = ctypes.windll.kernel32.GetCurrentProcess()
            if ctypes.windll.psapi.GetProcessMemoryInfo(
                handle, ctypes.byref(counters), counters.cb
            ):
                return round(float(counters.WorkingSetSize) / (1024.0 * 1024.0), 2)
        except Exception:
            return 0.0
    else:
        try:
            import resource

            rss_kb = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
            return round(float(rss_kb) / 1024.0, 2)
        except Exception:
            return 0.0
    return 0.0


def _is_same_site(start_url: str, candidate_url: str) -> bool:
    """Return True if two URLs share the same host or registrable domain."""
    h1 = (urlparse(start_url).hostname or "").lower()
    h2 = (urlparse(candidate_url).hostname or "").lower()
    return _same_registrable_domain(h1, h2)


def _control_priority(control: DiscoveredControl) -> int:
    """Lower value = higher exploration priority."""
    order = {
        ControlKind.TAB: 1,
        ControlKind.SEARCH: 2,
        ControlKind.MENU_ITEM: 3,
        ControlKind.LINK: 4,
        ControlKind.BUTTON: 5,
        ControlKind.DROPDOWN: 6,
        ControlKind.DIALOG: 7,
        ControlKind.SWITCH: 8,
        ControlKind.FORM: 9,
    }
    return order.get(control.kind, 10)


def _classify_navigation_error(exc: Exception) -> tuple[FailureCategory, bool]:
    msg = str(exc).lower()
    if isinstance(exc, PolicyViolationError):
        if "redirect" in msg or "outside" in msg:
            return ("redirect_blocked" if "redirect" in msg else "out_of_scope"), False
        return "out_of_scope", False
    if "err_blocked_by_client" in msg:
        return "redirect_blocked", False
    if "timeout" in msg or isinstance(exc, TimeoutError | asyncio.TimeoutError):
        return "timeout", True
    if any(
        tok in msg
        for tok in ("err_name_not_resolved", "err_connection_refused", "name or service not known")
    ):
        return "broken_link", False
    if "503" in msg or "502" in msg or "504" in msg or "unavailable" in msg:
        return "service_unavailable", True
    if "429" in msg or "rate limit" in msg:
        return "rate_limited", True
    return "network_error", True


def _classify_http_status(status: int) -> tuple[FailureCategory, bool]:
    if status in {401, 403}:
        return "auth_required", False
    if status in {404, 410}:
        return "broken_link", False
    if status == 429:
        return "rate_limited", True
    if status in {502, 503, 504}:
        return "service_unavailable", True
    return "http_error", status >= 500


class DiscoveryEngine:
    """Explores authorized web applications recursively with resilient bounded budgets."""

    def __init__(
        self,
        browser: BrowserDriver,
        policy_engine: SecurityPolicyEngine,
        config: DiscoveryConfig | None = None,
    ) -> None:
        self._browser = browser
        self._policy = policy_engine
        self._config = config or DiscoveryConfig()
        self._origins: OriginTracker | None = None

    def record_external_origin(
        self,
        url: str,
        *,
        source_url: str,
        relationship: str,
        authorized: bool,
    ) -> None:
        """Record an origin observed out-of-band (e.g. network route interception)."""
        if self._origins is not None:
            parsed = urlparse(url)
            host = (parsed.hostname or "").lower()
            self._origins.record(
                url,
                source_url=source_url,
                relationship=relationship,
                authorized=authorized,
                blocked_policy=(not authorized and is_ip_or_private_literal(host)),
            )

    def _effective_settings(self) -> tuple[int, int, int, int, bool, bool]:
        """Compute mode-adjusted bounds while always honoring explicit DiscoveryConfig caps."""
        cfg = self._config
        if cfg.mode == "quick_scan":
            return (
                min(cfg.max_pages, 15),
                min(cfg.max_actions, 30),
                min(cfg.max_depth, 2),
                0,
                False,
                cfg.explore_interactive_transitions,
            )
        if cfg.mode == "maximum_coverage":
            return (
                cfg.max_pages,
                cfg.max_actions,
                cfg.max_depth,
                cfg.max_scroll_steps,
                cfg.enable_sitemap,
                cfg.explore_interactive_transitions,
            )
        # deep_scan
        return (
            cfg.max_pages,
            cfg.max_actions,
            cfg.max_depth,
            cfg.max_scroll_steps,
            cfg.enable_sitemap,
            cfg.explore_interactive_transitions,
        )

    async def discover(
        self,
        start_url: str,
        *,
        resume_from: DiscoveryResult | None = None,
        control_check: ControlCheckHook | None = None,
        progress_callback: ProgressHook | None = None,
        extra_authorized_hosts: list[str] | None = None,
    ) -> DiscoveryResult:
        """Run recursive discovery from `start_url` (or resume a checkpoint) safely."""
        validated_start = self._policy.validate_url(start_url)
        norm_start = canonicalize_url(validated_start)
        t_start = time.monotonic()

        max_pages, max_actions, max_depth, max_scrolls, enable_sitemap, explore_actions = (
            self._effective_settings()
        )
        strategy = self._config.strategy

        frontier = ExplorationFrontier(
            strategy=strategy,
            max_depth=max_depth,
            max_per_route_pattern=self._config.max_per_route_pattern,
        )
        origins = OriginTracker(norm_start)
        self._origins = origins
        origins.record(norm_start, source_url="", relationship="seed_target", authorized=True)
        if hasattr(self._browser, "set_origin_hook"):

            async def _on_drv_origin(
                url: str, source_url: str, relationship: str, authorized: bool
            ) -> None:
                self.record_external_origin(
                    url,
                    source_url=source_url,
                    relationship=relationship,
                    authorized=authorized,
                )

            self._browser.set_origin_hook(_on_drv_origin)  # type: ignore[attr-defined]

        graph = nx.DiGraph()
        pages_by_hash: dict[str, PageSnapshot] = {}
        edges: list[AppGraphEdge] = []
        skipped_out_of_scope: list[str] = []
        failed_pages: list[PageFailureRecord] = []
        visited_urls: set[str] = set()
        seen_state_hashes: set[str] = set()
        tech_map: dict[str, FrameworkIndicator] = {}
        actions_attempted = 0
        internal_requests = 0
        max_depth_reached = 0
        stop_reason = "frontier_exhausted"

        if resume_from is not None:
            frontier.restore(resume_from.frontier)
            for p in resume_from.pages:
                pages_by_hash[p.state_hash] = p
                seen_state_hashes.add(p.state_hash)
                visited_urls.add(canonicalize_url(p.url))
                graph.add_node(
                    p.state_hash,
                    url=p.url,
                    route_path=p.route_path,
                    title=p.title,
                    controls=len(p.controls),
                )
            edges.extend(resume_from.edges)
            skipped_out_of_scope.extend(resume_from.skipped_out_of_scope)
            failed_pages.extend(resume_from.failed_pages)
            for orig in resume_from.discovered_origins:
                origins.record(
                    orig.origin,
                    source_url=orig.source_pages[0] if orig.source_pages else "",
                    relationship=orig.relationship,
                    authorized=orig.authorized,
                    blocked_policy=orig.approval_status == "blocked_policy",
                )
            for t in resume_from.technologies:
                tech_map[t.name] = t
            actions_attempted = resume_from.actions_attempted
            if extra_authorized_hosts:
                origins.mark_authorized(extra_authorized_hosts)
                for h in extra_authorized_hosts:
                    frontier.authorize_host(h)
        else:
            frontier.enqueue(norm_start, depth=0, source_url="", discovery_kind="seed")

        def _total_requests() -> int:
            drv_reqs = int(getattr(self._browser, "request_count", 0))
            return max(drv_reqs, internal_requests)

        def _check_resource_budgets() -> str | None:
            if len(visited_urls) >= max_pages:
                return "budget_pages"
            if _total_requests() >= self._config.max_requests:
                return "budget_requests"
            if (time.monotonic() - t_start) >= float(self._config.max_duration_sec):
                return "budget_duration"
            mem = _current_memory_mb()
            if mem > 0 and mem >= float(self._config.max_memory_mb):
                return "budget_memory"
            return None

        def _record_origin_and_enqueue(
            raw_url: str,
            *,
            depth: int,
            source_url: str,
            discovery_kind: str,
            relationship: str = "frontend_link",
        ) -> None:
            cleaned = raw_url.strip()
            if not cleaned or cleaned.startswith(("javascript:", "mailto:", "tel:", "data:", "#")):
                # Keep SPA hash route `#/...` cleanly
                if cleaned.startswith("#/"):
                    cleaned = f"{source_url.split('#')[0]}{cleaned}"
                else:
                    return
            resolved = canonicalize_url(urljoin(source_url, cleaned))
            if discovery_kind != "asset" and urlparse(resolved).path.lower().endswith(
                (
                    ".xml",
                    ".xml.gz",
                    ".gz",
                    ".rss",
                    ".atom",
                    ".json",
                    ".txt",
                    ".pdf",
                    ".zip",
                    ".svg",
                    ".png",
                    ".jpg",
                    ".jpeg",
                    ".gif",
                    ".webp",
                    ".ico",
                )
            ):
                return
            try:
                self._policy.validate_url(resolved)
                origins.record(
                    resolved,
                    source_url=source_url,
                    relationship=relationship,
                    authorized=True,
                )
                frontier.enqueue(
                    resolved,
                    depth=depth,
                    source_url=source_url,
                    discovery_kind=discovery_kind,
                )
            except PolicyViolationError:
                host = (urlparse(resolved).hostname or "").lower()
                blocked_lit = is_ip_or_private_literal(host)
                origins.record(
                    resolved,
                    source_url=source_url,
                    relationship=relationship,
                    authorized=False,
                    blocked_policy=blocked_lit,
                )
                frontier.record_pending_origin(
                    resolved,
                    depth=depth,
                    source_url=source_url,
                    discovery_kind=discovery_kind,
                    blocked_policy=blocked_lit,
                )
                if resolved not in skipped_out_of_scope:
                    skipped_out_of_scope.append(resolved)

        async def _seed_sitemaps() -> None:
            nonlocal internal_requests
            if not enable_sitemap or not hasattr(self._browser, "scroll_page"):
                return
            parsed = urlparse(norm_start)
            base_origin = f"{parsed.scheme}://{parsed.netloc}"
            sitemap_candidates = [f"{base_origin}/sitemap.xml"]
            try:
                internal_requests += 1
                robots_resp = await safe_http_request(
                    policy=self._policy,
                    method="GET",
                    url=f"{base_origin}/robots.txt",
                    timeout_sec=2.0,
                )
                if robots_resp.status_code < 400:
                    for sm_url in _ROBOTS_SITEMAP_RE.findall(robots_resp.text):
                        if sm_url not in sitemap_candidates:
                            sitemap_candidates.append(sm_url)
            except Exception:
                pass

            seen_sitemaps: set[str] = set()
            enqueued_from_sm = 0
            idx = 0
            while idx < len(sitemap_candidates) and idx < 4 and enqueued_from_sm < 40:
                sm_url = sitemap_candidates[idx]
                idx += 1
                if sm_url in seen_sitemaps:
                    continue
                seen_sitemaps.add(sm_url)
                try:
                    self._policy.validate_url(sm_url)
                    internal_requests += 1
                    sm_resp = await safe_http_request(
                        policy=self._policy,
                        method="GET",
                        url=sm_url,
                        timeout_sec=2.5,
                    )
                    if sm_resp.status_code < 400:
                        for loc in _SITEMAP_LOC_RE.findall(sm_resp.text)[:200]:
                            loc_path = urlparse(loc.strip()).path.lower()
                            if loc_path.endswith((".xml", ".xml.gz")):
                                if (
                                    len(sitemap_candidates) < 6
                                    and loc.strip() not in sitemap_candidates
                                ):
                                    sitemap_candidates.append(loc.strip())
                                continue
                            _record_origin_and_enqueue(
                                loc,
                                depth=1,
                                source_url=sm_url,
                                discovery_kind="sitemap",
                                relationship="sitemap",
                            )
                            enqueued_from_sm += 1
                except Exception:
                    continue

        def _ingest_snapshot_links(snap: PageSnapshot, depth: int) -> None:
            # 1. Links with href (nav, footer, pagination, dialog, dynamic)
            for ctrl in snap.controls:
                if ctrl.kind in {ControlKind.LINK, ControlKind.MENU_ITEM} and ctrl.href:
                    zone = ctrl.attributes.get("zone", "main")
                    dkind = zone if zone in {"nav", "footer", "pagination", "dialog"} else "link"
                    _record_origin_and_enqueue(
                        ctrl.href,
                        depth=depth + 1,
                        source_url=snap.url,
                        discovery_kind=dkind,
                        relationship="frontend_link",
                    )
            # 2. External script / stylesheet origins for full dependency mapping
            for asset_url in snap.scripts:
                if asset_url.startswith(("http://", "https://")):
                    _record_origin_and_enqueue_passive(
                        origins, self._policy, asset_url, snap.url, "script_asset"
                    )
            for css_url in snap.stylesheets:
                if css_url.startswith(("http://", "https://")):
                    _record_origin_and_enqueue_passive(
                        origins, self._policy, css_url, snap.url, "stylesheet_asset"
                    )

        def _build_snapshot_result(reason: str) -> DiscoveryResult:
            mem_mb = _current_memory_mb()
            dep_metrics = self._compute_graph_metrics(graph)
            all_entries = frontier.all_entries()
            pending = frontier.pending_entries()
            interactive_count = sum(len(p.controls) for p in pages_by_hash.values())
            telemetry = ExplorationTelemetry(
                mode=self._config.mode,
                strategy=strategy,
                discovered_urls_count=len(all_entries),
                pages_explored_count=len(visited_urls),
                pending_queue_count=len(pending),
                failed_pages_count=len(failed_pages),
                max_depth_reached=max_depth_reached,
                unique_states_count=len(pages_by_hash),
                unique_route_patterns_count=len(frontier.pattern_counts),
                interactive_elements_count=interactive_count,
                actions_executed_count=actions_attempted,
                requests_count=_total_requests(),
                elapsed_seconds=round(time.monotonic() - t_start, 2),
                memory_mb=mem_mb,
                worker_concurrency=self._config.worker_concurrency,
                stop_reason=reason,
            )
            return DiscoveryResult(
                target_url=norm_start,
                strategy=strategy,
                pages=list(pages_by_hash.values()),
                edges=edges,
                unique_state_hashes=list(pages_by_hash.keys()),
                technologies=sorted(tech_map.values(), key=lambda t: t.score, reverse=True),
                dependency_metrics=dep_metrics,
                skipped_out_of_scope=skipped_out_of_scope,
                pages_visited=len(visited_urls),
                actions_attempted=actions_attempted,
                frontier=all_entries,
                pending_frontier=pending,
                discovered_origins=origins.list_all(),
                failed_pages=failed_pages,
                route_patterns=frontier.pattern_counts,
                inferred_endpoints=[],
                telemetry=telemetry,
            )

        if resume_from is None:
            await _seed_sitemaps()

        while True:
            if control_check is not None:
                signal = await control_check()
                if signal in {"pause", "cancel"}:
                    stop_reason = "paused" if signal == "pause" else "cancelled"
                    break

            budget_hit = _check_resource_budgets()
            if budget_hit is not None:
                stop_reason = budget_hit
                break

            item = frontier.pop_next()
            if item is None:
                stop_reason = "frontier_exhausted"
                break

            depth = item.depth
            target_url = item.url
            canon_url = item.canonical_url
            if canon_url in visited_urls:
                continue

            try:
                self._policy.validate_url(target_url)
            except PolicyViolationError as exc:
                origins.record(
                    target_url,
                    source_url=item.source_url,
                    relationship="frontend_link",
                    authorized=False,
                    blocked_policy=is_ip_or_private_literal(
                        (urlparse(target_url).hostname or "").lower()
                    ),
                )
                if target_url not in skipped_out_of_scope:
                    skipped_out_of_scope.append(target_url)
                failed_pages.append(
                    PageFailureRecord(
                        url=target_url,
                        source_url=item.source_url,
                        category="out_of_scope",
                        message=exc.message,
                    )
                )
                frontier.mark_failed(canon_url)
                continue

            visited_urls.add(canon_url)
            max_depth_reached = max(max_depth_reached, depth)
            internal_requests += 1

            try:
                snapshot = await self._browser.navigate(target_url)
            except Exception as exc:
                cat, retryable = _classify_navigation_error(exc)
                failed_pages.append(
                    PageFailureRecord(
                        url=target_url,
                        source_url=item.source_url,
                        category=cat,
                        message=str(exc)[:300],
                        retryable=retryable,
                    )
                )
                frontier.mark_failed(canon_url)
                logger.warning(
                    "discovery_page_failed", url=target_url, category=cat, error=str(exc)
                )
                continue

            # Check HTTP status errors (404/401/403/429/5xx) without terminating crawl
            if snapshot.http_status is not None and snapshot.http_status >= 400:
                cat, retryable = _classify_http_status(snapshot.http_status)
                failed_pages.append(
                    PageFailureRecord(
                        url=target_url,
                        source_url=item.source_url,
                        category=cat,
                        status_code=snapshot.http_status,
                        message=f"HTTP {snapshot.http_status} returned for {target_url}",
                        retryable=retryable,
                    )
                )
                frontier.mark_failed(canon_url)
                continue

            # Check anti-bot / CAPTCHA gates without attempting bypass
            lowered_body = f"{snapshot.title} {snapshot.text_excerpt}".lower()
            if any(m in lowered_body for m in _ANTIBOT_MARKERS):
                failed_pages.append(
                    PageFailureRecord(
                        url=target_url,
                        source_url=item.source_url,
                        category="unsupported_component",
                        message="CAPTCHA/anti-bot gate detected; exploration stopped on this page",
                    )
                )
                frontier.mark_failed(canon_url)
                continue

            # Record redirect if navigation landed on another authorized URL
            if snapshot.redirected_from and snapshot.final_url:
                final_canon = canonicalize_url(snapshot.final_url)
                visited_urls.add(final_canon)
                origins.record(
                    snapshot.final_url,
                    source_url=target_url,
                    relationship="redirect_target",
                    authorized=True,
                )

            # Bounded scroll to discover lazy-loaded elements/links
            if max_scrolls > 0 and hasattr(self._browser, "scroll_page"):
                try:
                    scrolled = await self._browser.scroll_page(steps=max_scrolls)  # type: ignore[attr-defined]
                    if len(scrolled.controls) > len(snapshot.controls):
                        snapshot = scrolled
                except Exception as exc:
                    logger.debug("discovery_scroll_skipped", url=target_url, error=str(exc))

            if self._config.check_responsive:
                try:
                    snapshot.responsive_checks = await self._browser.check_responsive_layouts()
                except Exception as exc:
                    logger.debug("responsive_check_skipped", url=target_url, error=str(exc))

            frontier.mark_visited(canon_url)

            # Duplicate state detection
            is_duplicate_state = snapshot.state_hash in seen_state_hashes
            if is_duplicate_state:
                frontier.mark_duplicate(canon_url)
            else:
                seen_state_hashes.add(snapshot.state_hash)
                pages_by_hash[snapshot.state_hash] = snapshot
                graph.add_node(
                    snapshot.state_hash,
                    url=snapshot.url,
                    route_path=snapshot.route_path,
                    title=snapshot.title,
                    controls=len(snapshot.controls),
                )

            for tech in snapshot.technologies:
                existing = tech_map.get(tech.name)
                if existing is None or tech.score > existing.score:
                    tech_map[tech.name] = tech

            _ingest_snapshot_links(snapshot, depth)

            # Explore safe interactive transitions (tabs, modals, menus, buttons, dropdowns)
            if explore_actions and depth < max_depth and not is_duplicate_state:
                candidate_ctrls = sorted(
                    [
                        c
                        for c in snapshot.controls
                        if c.visible
                        and not c.disabled
                        and c.kind
                        in {
                            ControlKind.LINK,
                            ControlKind.BUTTON,
                            ControlKind.TAB,
                            ControlKind.MENU_ITEM,
                            ControlKind.DROPDOWN,
                            ControlKind.SEARCH,
                        }
                        and (c.name or c.text or "").strip().lower()
                        not in {"skip navigation", "skip to content", "back"}
                        and not self._policy.is_consequential_action(c.name or c.text)
                    ],
                    key=_control_priority,
                )
                for ctrl in candidate_ctrls:
                    if actions_attempted >= max_actions:
                        break
                    if control_check is not None:
                        sig = await control_check()
                        if sig in {"pause", "cancel"}:
                            stop_reason = "paused" if sig == "pause" else "cancelled"
                            break
                    if ctrl.kind == ControlKind.LINK and ctrl.href:
                        href_cand = canonicalize_url(urljoin(snapshot.url, ctrl.href))
                        try:
                            self._policy.validate_url(href_cand)
                        except PolicyViolationError:
                            # Already recorded as pending_origin_approval; skip futile click
                            continue
                    actions_attempted += 1
                    try:
                        await self._browser.navigate(target_url)
                        if ctrl.kind == ControlKind.SEARCH and hasattr(
                            self._browser, "fill_selector"
                        ):
                            try:
                                after = await self._browser.fill_selector(  # type: ignore[call-arg]
                                    ctrl.selector, "tutorial", submit=True
                                )
                            except TypeError:
                                after = await self._browser.fill_selector(ctrl.selector, "tutorial")
                        elif ctrl.kind == ControlKind.DROPDOWN and ctrl.options:
                            opt = next((o for o in ctrl.options if o.strip()), ctrl.options[0])
                            after = await self._browser.select_option(ctrl.selector, opt)
                        else:
                            after = await self._browser.click_selector(ctrl.selector)
                    except PolicyViolationError as exc:
                        failed_pages.append(
                            PageFailureRecord(
                                url=target_url,
                                source_url=target_url,
                                category="redirect_blocked",
                                message=exc.message,
                            )
                        )
                        continue
                    except Exception as exc:
                        logger.debug(
                            "discovery_click_skipped",
                            selector=ctrl.selector,
                            error=str(exc),
                        )
                        continue

                    if after.state_hash != snapshot.state_hash:
                        if after.state_hash not in pages_by_hash:
                            seen_state_hashes.add(after.state_hash)
                            pages_by_hash[after.state_hash] = after
                            graph.add_node(
                                after.state_hash,
                                url=after.url,
                                route_path=after.route_path,
                                title=after.title,
                                controls=len(after.controls),
                            )
                            _ingest_snapshot_links(after, depth)
                        edge_kind: Literal["navigation_link", "client_route", "ui_action"] = (
                            "navigation_link"
                            if ctrl.kind in {ControlKind.LINK, ControlKind.MENU_ITEM}
                            and after.url != snapshot.url
                            else (
                                "client_route"
                                if after.route_path != snapshot.route_path
                                else "ui_action"
                            )
                        )
                        edge = AppGraphEdge(
                            source_hash=snapshot.state_hash,
                            target_hash=after.state_hash,
                            source_url=snapshot.url,
                            target_url=after.url,
                            edge_kind=edge_kind,
                            trigger_selector=ctrl.selector,
                            trigger_label=ctrl.name or ctrl.text or ctrl.selector,
                        )
                        edges.append(edge)
                        graph.add_edge(
                            snapshot.state_hash,
                            after.state_hash,
                            kind=edge_kind,
                            trigger=edge.trigger_label,
                        )

                        _record_origin_and_enqueue(
                            after.url,
                            depth=depth + 1,
                            source_url=snapshot.url,
                            discovery_kind=(
                                "modal"
                                if after.dialogs_open
                                else (
                                    "tab"
                                    if ctrl.kind == ControlKind.TAB
                                    else (
                                        "dropdown"
                                        if ctrl.kind == ControlKind.DROPDOWN
                                        else "client_route"
                                    )
                                )
                            ),
                            relationship="frontend_link",
                        )

            if progress_callback is not None:
                await progress_callback(_build_snapshot_result("in_progress"))
            if stop_reason in {"paused", "cancelled"}:
                break

        final_res = _build_snapshot_result(stop_reason)
        if final_res.pages:
            final_res.inferred_endpoints = await analyze_public_assets(
                final_res.pages,
                self._policy,
                fetch_bundles=hasattr(self._browser, "scroll_page"),
            )
        return final_res

    @staticmethod
    def _compute_graph_metrics(graph: nx.DiGraph) -> dict[str, Any]:
        node_count = graph.number_of_nodes()
        edge_count = graph.number_of_edges()
        sccs = [list(c) for c in nx.strongly_connected_components(graph)] if node_count else []
        entry_nodes = [n for n, deg in graph.in_degree() if deg == 0]
        sink_nodes = [n for n, deg in graph.out_degree() if deg == 0]
        return {
            "node_count": node_count,
            "edge_count": edge_count,
            "strongly_connected_components": len(sccs),
            "entry_nodes": entry_nodes,
            "sink_nodes": sink_nodes,
            "density": round(nx.density(graph), 4) if node_count > 1 else 0.0,
        }


def _record_origin_and_enqueue_passive(
    origins: OriginTracker,
    policy: SecurityPolicyEngine,
    asset_url: str,
    source_url: str,
    relationship: str,
) -> None:
    try:
        policy.validate_url(asset_url)
        origins.record(
            asset_url,
            source_url=source_url,
            relationship=relationship,
            authorized=True,
        )
    except PolicyViolationError:
        host = (urlparse(asset_url).hostname or "").lower()
        origins.record(
            asset_url,
            source_url=source_url,
            relationship=relationship,
            authorized=False,
            blocked_policy=is_ip_or_private_literal(host),
        )
