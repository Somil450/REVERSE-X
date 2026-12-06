"""Unit tests for Stage 2 security policy, tech detection, state hashing, and crawler."""

import pytest

from core.discovery.crawler import DiscoveryEngine
from core.discovery.state_hasher import compute_state_hash
from core.discovery.tech_detector import detect_technologies
from core.domain.discovery import ControlKind, DiscoveredControl, DiscoveryConfig, PageSnapshot
from core.domain.models import ScopePolicy
from core.exceptions import PolicyViolationError
from core.security.policy import SecurityPolicyEngine


def test_security_policy_blocks_ssrf_and_out_of_scope() -> None:
    policy = ScopePolicy(
        allowed_domains=["app.example.com"],
        allow_local_benchmark=False,
    )
    engine = SecurityPolicyEngine(policy)

    assert (
        engine.validate_url("https://app.example.com/dashboard")
        == "https://app.example.com/dashboard"
    )

    for bad_url in [
        "http://169.254.169.254/latest/meta-data/",
        "http://10.0.0.5/admin",
        "http://127.0.0.1:8000/",
        "https://other.example.org/",
        "file:///etc/passwd",
        "https://app.example.com/__bench/reset",
    ]:
        with pytest.raises(PolicyViolationError):
            engine.validate_url(bad_url)


def test_security_policy_redacts_secrets() -> None:
    raw = {
        "Authorization": "Bearer secret_token_123",
        "session_cookie": "abc123",
        "nested": {"api_key": "sk-12345", "safe": "ok"},
        "note": "Header Bearer xyz987 token",
    }
    cleaned, redacted = SecurityPolicyEngine.redact_mapping(raw)
    assert cleaned["Authorization"] == "[REDACTED]"
    assert cleaned["session_cookie"] == "[REDACTED]"
    assert cleaned["nested"]["api_key"] == "[REDACTED]"
    assert cleaned["nested"]["safe"] == "ok"
    assert "[REDACTED]" in cleaned["note"]
    assert "Authorization" in redacted


def test_detect_technologies_with_evidence() -> None:
    html = '<div id="root" data-reactroot=""><script id="__NEXT_DATA__">{}</script></div>'
    techs = detect_technologies(
        html_snippet=html,
        scripts=["/_next/static/chunks/main.js", "/assets/react-dom.min.js"],
        stylesheets=["/_next/static/css/tailwind.css"],
        runtime_markers={"has_react_root": True, "has_next_data": True, "tailwind_utility_hits": 6},
    )
    names = {t.name: t for t in techs}
    assert names["React"].confidence == "high"
    assert names["Next.js"].confidence == "high"
    assert names["Tailwind CSS"].confidence == "high"
    assert all(t.evidence for t in techs)


def test_state_hasher_distinguishes_structural_changes() -> None:
    c1 = DiscoveredControl(
        control_id="b1",
        kind=ControlKind.BUTTON,
        tag="button",
        role="button",
        name="Add",
        selector="#add",
    )
    h1 = compute_state_hash(route_path="/", title="Home", controls=[c1], dialogs_open=[])
    h2 = compute_state_hash(route_path="/", title="Home", controls=[c1], dialogs_open=["Confirm"])
    assert h1 != h2


class _FakeBrowser:
    def __init__(self, pages: dict[str, PageSnapshot], clicks: dict[str, PageSnapshot]) -> None:
        self.pages = pages
        self.clicks = clicks
        self.current: PageSnapshot | None = None
        self.visited: list[str] = []

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def navigate(self, url: str, *, timeout_ms: int = 15000) -> PageSnapshot:
        self.visited.append(url)
        self.current = self.pages[url]
        return self.current

    async def snapshot(self) -> PageSnapshot:
        assert self.current is not None
        return self.current

    async def click_selector(self, selector: str, *, timeout_ms: int = 5000) -> PageSnapshot:
        self.current = self.clicks[selector]
        return self.current

    async def fill_selector(
        self, selector: str, value: str, *, timeout_ms: int = 5000
    ) -> PageSnapshot:
        assert self.current is not None
        return self.current

    async def select_option(
        self, selector: str, value: str, *, timeout_ms: int = 5000
    ) -> PageSnapshot:
        assert self.current is not None
        return self.current

    async def set_checkbox_or_switch(
        self, selector: str, checked: bool, *, timeout_ms: int = 5000
    ) -> PageSnapshot:
        assert self.current is not None
        return self.current

    async def set_slider(
        self, selector: str, value: float, *, timeout_ms: int = 5000
    ) -> PageSnapshot:
        assert self.current is not None
        return self.current

    async def check_responsive_layouts(self) -> list:
        return []

    async def evaluate_readonly(self, expression: str) -> None:
        return None


@pytest.mark.parametrize("strategy", ["bfs", "dfs", "priority"])
async def test_discovery_strategies_respect_scope_and_map_graph(strategy: str) -> None:
    pages = {
        "http://127.0.0.1:9999/": PageSnapshot(
            url="http://127.0.0.1:9999/",
            route_path="/",
            title="Home",
            state_hash="h_home",
            controls=[
                DiscoveredControl(
                    control_id="l1",
                    kind=ControlKind.LINK,
                    tag="a",
                    name="Settings",
                    selector="a[href='/settings']",
                    href="/settings",
                ),
                DiscoveredControl(
                    control_id="l_ext",
                    kind=ControlKind.LINK,
                    tag="a",
                    name="External",
                    selector="a[href='https://external.invalid/']",
                    href="https://external.invalid/",
                ),
                DiscoveredControl(
                    control_id="b_modal",
                    kind=ControlKind.BUTTON,
                    tag="button",
                    name="Open Modal",
                    selector="#open-modal",
                ),
            ],
        ),
        "http://127.0.0.1:9999/settings": PageSnapshot(
            url="http://127.0.0.1:9999/settings",
            route_path="/settings",
            title="Settings",
            state_hash="h_settings",
            controls=[],
        ),
    }
    clicks = {
        "a[href='/settings']": pages["http://127.0.0.1:9999/settings"],
        "#open-modal": PageSnapshot(
            url="http://127.0.0.1:9999/",
            route_path="/",
            title="Home",
            state_hash="h_home_modal",
            dialogs_open=["Modal"],
            controls=[],
        ),
    }

    policy = SecurityPolicyEngine(
        ScopePolicy(allowed_domains=["127.0.0.1"], allow_local_benchmark=True)
    )
    engine = DiscoveryEngine(
        _FakeBrowser(pages, clicks),
        policy,
        DiscoveryConfig(strategy=strategy, check_responsive=False),  # type: ignore[arg-type]
    )
    result = await engine.discover("http://127.0.0.1:9999/")

    assert result.pages_visited == 2
    assert set(result.unique_state_hashes) == {"h_home", "h_settings", "h_home_modal"}
    assert "https://external.invalid/" in result.skipped_out_of_scope
    assert result.dependency_metrics["node_count"] == 3
    assert result.dependency_metrics["edge_count"] >= 2
