"""Graph-based autonomous software discovery engine (BFS, DFS, Priority)."""

import heapq
from collections import deque
from typing import Any, Literal
from urllib.parse import urljoin, urlparse

import networkx as nx

from core.domain.discovery import (
    AppGraphEdge,
    ControlKind,
    DiscoveredControl,
    DiscoveryConfig,
    DiscoveryResult,
    FrameworkIndicator,
    PageSnapshot,
)
from core.exceptions import PolicyViolationError
from core.interfaces.browser import BrowserDriver
from core.logging import get_logger
from core.security.policy import SecurityPolicyEngine

logger = get_logger(__name__)


def _normalize_url(url: str) -> str:
    parsed = urlparse(url)
    path = parsed.path or "/"
    query = f"?{parsed.query}" if parsed.query else ""
    return f"{parsed.scheme}://{parsed.netloc}{path}{query}"


def _is_same_site(start_url: str, candidate_url: str) -> bool:
    """Keep arbitrary-URL crawls focused on the target host or shared registrable domain."""
    h1 = (urlparse(start_url).hostname or "").lower()
    h2 = (urlparse(candidate_url).hostname or "").lower()
    if not h1 or not h2:
        return False
    if h1 == h2:
        return True
    p1 = h1.split(".")
    p2 = h2.split(".")
    return len(p1) >= 2 and len(p2) >= 2 and p1[-2:] == p2[-2:]


def _control_priority(control: DiscoveredControl) -> int:
    """Lower value = higher exploration priority."""
    order = {
        ControlKind.LINK: 1,
        ControlKind.BUTTON: 2,
        ControlKind.DIALOG: 3,
        ControlKind.SWITCH: 4,
        ControlKind.DROPDOWN: 5,
        ControlKind.FORM: 6,
    }
    return order.get(control.kind, 10)


class DiscoveryEngine:
    """Explores authorized web applications and constructs an evidence-backed app graph."""

    def __init__(
        self,
        browser: BrowserDriver,
        policy_engine: SecurityPolicyEngine,
        config: DiscoveryConfig | None = None,
    ) -> None:
        self._browser = browser
        self._policy = policy_engine
        self._config = config or DiscoveryConfig()

    async def discover(self, start_url: str) -> DiscoveryResult:
        """Run systematic discovery starting from `start_url` within policy and budgets."""
        validated_start = self._policy.validate_url(start_url)
        norm_start = _normalize_url(validated_start)

        graph = nx.DiGraph()
        pages_by_hash: dict[str, PageSnapshot] = {}
        edges: list[AppGraphEdge] = []
        skipped_out_of_scope: list[str] = []
        visited_urls: set[str] = set()
        tech_map: dict[str, FrameworkIndicator] = {}
        actions_attempted = 0

        # Frontier entries: (priority, seq, depth, url)
        seq = 0
        bfs_dfs_queue: deque[tuple[int, str]] = deque([(0, norm_start)])
        pq: list[tuple[int, int, int, str]] = [(0, seq, 0, norm_start)]
        enqueued_urls: set[str] = {norm_start}

        def pop_next() -> tuple[int, str] | None:
            if self._config.strategy == "priority":
                if not pq:
                    return None
                _, _, depth, u = heapq.heappop(pq)
                return depth, u
            if self._config.strategy == "dfs":
                if not bfs_dfs_queue:
                    return None
                return bfs_dfs_queue.pop()
            if not bfs_dfs_queue:
                return None
            return bfs_dfs_queue.popleft()

        def push_url(depth: int, url: str, priority: int) -> None:
            nonlocal seq
            if url in enqueued_urls or depth > self._config.max_depth:
                return
            enqueued_urls.add(url)
            if self._config.strategy == "priority":
                seq += 1
                heapq.heappush(pq, (priority, seq, depth, url))
            else:
                bfs_dfs_queue.append((depth, url))

        while len(visited_urls) < self._config.max_pages:
            item = pop_next()
            if item is None:
                break
            depth, target_url = item
            if target_url in visited_urls:
                continue

            try:
                self._policy.validate_url(target_url)
            except PolicyViolationError:
                skipped_out_of_scope.append(target_url)
                continue

            visited_urls.add(target_url)
            snapshot = await self._browser.navigate(target_url)
            if self._config.check_responsive:
                snapshot.responsive_checks = await self._browser.check_responsive_layouts()

            if snapshot.state_hash not in pages_by_hash:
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

            # Enqueue discovered links within site/domain scope
            for ctrl in snapshot.controls:
                if ctrl.kind == ControlKind.LINK and ctrl.href:
                    resolved = _normalize_url(urljoin(snapshot.url, ctrl.href.split("#")[0]))
                    try:
                        self._policy.validate_url(resolved)
                        if self._policy.policy.allowed_domains or _is_same_site(
                            norm_start, resolved
                        ):
                            push_url(depth + 1, resolved, priority=1)
                        elif resolved not in skipped_out_of_scope:
                            skipped_out_of_scope.append(resolved)
                    except PolicyViolationError:
                        if resolved not in skipped_out_of_scope:
                            skipped_out_of_scope.append(resolved)

            # Explore non-destructive interactive transitions (client-side routes / tabs / modals)
            if self._config.explore_interactive_transitions and depth < self._config.max_depth:
                candidate_ctrls = sorted(
                    [
                        c
                        for c in snapshot.controls
                        if c.visible
                        and not c.disabled
                        and c.kind in {ControlKind.LINK, ControlKind.BUTTON}
                        and not self._policy.is_consequential_action(c.name or c.text)
                    ],
                    key=_control_priority,
                )
                for ctrl in candidate_ctrls:
                    if actions_attempted >= self._config.max_actions:
                        break
                    actions_attempted += 1
                    try:
                        # Re-anchor on current page before probing each transition
                        await self._browser.navigate(target_url)
                        after = await self._browser.click_selector(ctrl.selector)
                    except Exception as exc:
                        logger.debug(
                            "discovery_click_skipped",
                            selector=ctrl.selector,
                            error=str(exc),
                        )
                        continue

                    if after.state_hash != snapshot.state_hash:
                        if after.state_hash not in pages_by_hash:
                            pages_by_hash[after.state_hash] = after
                            graph.add_node(
                                after.state_hash,
                                url=after.url,
                                route_path=after.route_path,
                                title=after.title,
                                controls=len(after.controls),
                            )
                        edge_kind: Literal["navigation_link", "client_route", "ui_action"] = (
                            "navigation_link"
                            if ctrl.kind == ControlKind.LINK and after.url != snapshot.url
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

                        # If clicking navigated to a new URL within policy/site, enqueue it
                        norm_after = _normalize_url(after.url)
                        try:
                            self._policy.validate_url(norm_after)
                            if self._policy.policy.allowed_domains or _is_same_site(
                                norm_start, norm_after
                            ):
                                push_url(depth + 1, norm_after, priority=2)
                            elif norm_after not in skipped_out_of_scope:
                                skipped_out_of_scope.append(norm_after)
                        except PolicyViolationError:
                            if norm_after not in skipped_out_of_scope:
                                skipped_out_of_scope.append(norm_after)

        dependency_metrics = self._compute_graph_metrics(graph)
        return DiscoveryResult(
            target_url=norm_start,
            strategy=self._config.strategy,
            pages=list(pages_by_hash.values()),
            edges=edges,
            unique_state_hashes=list(pages_by_hash.keys()),
            technologies=sorted(tech_map.values(), key=lambda t: t.score, reverse=True),
            dependency_metrics=dependency_metrics,
            skipped_out_of_scope=skipped_out_of_scope,
            pages_visited=len(visited_urls),
            actions_attempted=actions_attempted,
        )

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
