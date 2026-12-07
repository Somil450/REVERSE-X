"""Playwright integration tests for Stage 2 DiscoveryEngine across MPA and SPA apps."""

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from adapters.browser.playwright_driver import PlaywrightBrowserDriver
from core.discovery.crawler import DiscoveryEngine
from core.domain.discovery import ControlKind, DiscoveryConfig
from core.domain.models import ScopePolicy
from core.security.policy import SecurityPolicyEngine


def _start_test_server(routes: dict[str, str]) -> Iterator[str]:
    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?")[0]
            body = routes.get(path, routes.get("/", "<h1>Not Found</h1>"))
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Set-Cookie", "session_token=supersecret123; Path=/")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), Handler)
    port = server.server_address[1]
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    try:
        yield f"http://127.0.0.1:{port}"
    finally:
        server.shutdown()
        server.server_close()


MPA_ROUTES = {
    "/": """<!doctype html><html><head><title>Store Home</title></head><body>
      <h1>Controlled MPA</h1>
      <nav>
        <a href="/controls">Controls Page</a>
        <a href="https://blocked-outside-domain.example/">External Link</a>
      </nav>
      <button id="show-dlg"
        onclick="document.getElementById('info-dlg').showModal()">Open Info</button>
      <dialog id="info-dlg" aria-label="Store Notice"><p>Notice</p></dialog>
      <script>localStorage.setItem('api_secret_key', 'raw_secret_value');</script>
    </body></html>""",
    "/controls": """<!doctype html><html><head><title>Controls</title></head><body>
      <form id="prefs-form" action="/save" method="POST">
        <label for="username">Username</label>
        <input id="username" name="username" type="text" placeholder="Enter name" />
        <label for="plan">Plan</label>
        <select id="plan" name="plan">
          <option value="free">Free</option>
          <option value="pro">Pro</option>
        </select>
        <button type="button" role="switch"
          aria-label="Dark Mode" aria-checked="false">Dark</button>
        <label for="limit">Limit</label>
        <input id="limit" type="range" min="0" max="100" step="10" value="50" />
        <button type="submit">Save Preferences</button>
      </form>
    </body></html>""",
}

SPA_ROUTES = {
    "/": """<!doctype html><html><head><title>SPA App</title></head><body>
      <div id="root" data-reactroot="">
        <button id="nav-orders" onclick="
          history.pushState({}, '', '/orders');
          document.getElementById('view').innerHTML =
            '<h2>Orders View</h2><button id=refresh>Refresh</button>';
        ">Orders Tab</button>
        <div id="view"><h2>Dashboard Home</h2></div>
      </div>
      <script>document.getElementById('root').__reactContainer$test = {};</script>
    </body></html>""",
}


@pytest.fixture()
def mpa_url() -> Iterator[str]:
    yield from _start_test_server(MPA_ROUTES)


@pytest.fixture()
def spa_url() -> Iterator[str]:
    yield from _start_test_server(SPA_ROUTES)


async def test_playwright_discovers_mpa_controls_and_redacts_secrets(mpa_url: str) -> None:
    policy = SecurityPolicyEngine(
        ScopePolicy(allowed_domains=["127.0.0.1"], allow_local_benchmark=True, max_pages=10)
    )
    driver = PlaywrightBrowserDriver(policy, headless=True)
    await driver.start()
    try:
        engine = DiscoveryEngine(
            driver,
            policy,
            DiscoveryConfig(strategy="bfs", max_depth=2, max_pages=10, max_actions=20),
        )
        result = await engine.discover(mpa_url)
    finally:
        await driver.stop()

    assert result.pages_visited >= 2
    discovered_routes = {p.route_path for p in result.pages}
    assert "/" in discovered_routes
    assert "/controls" in discovered_routes
    assert any("blocked-outside-domain.example" in u for u in result.skipped_out_of_scope)
    assert len(result.edges) >= 2  # / -> /controls and / -> modal dialog open

    all_controls = [c for p in result.pages for c in p.controls]
    kinds = {c.kind for c in all_controls}
    assert ControlKind.LINK in kinds
    assert ControlKind.BUTTON in kinds
    assert ControlKind.TEXT_INPUT in kinds
    assert ControlKind.DROPDOWN in kinds
    assert ControlKind.SWITCH in kinds
    assert ControlKind.SLIDER in kinds

    # Verify cookies & localStorage keys captured with secrets strictly redacted
    storage_keys = {s.key: s for p in result.pages for s in p.storage_metadata}
    assert "session_token" in storage_keys
    assert "api_secret_key" in storage_keys
    assert storage_keys["session_token"].value_preview == "[REDACTED]"
    assert storage_keys["api_secret_key"].value_preview == "[REDACTED]"

    # Responsive checks populated
    assert any(len(p.responsive_checks) == 2 for p in result.pages)


async def test_playwright_discovers_spa_client_routes_and_react_markers(spa_url: str) -> None:
    policy = SecurityPolicyEngine(
        ScopePolicy(allowed_domains=["127.0.0.1"], allow_local_benchmark=True, max_pages=10)
    )
    driver = PlaywrightBrowserDriver(policy, headless=True)
    await driver.start()
    try:
        engine = DiscoveryEngine(
            driver,
            policy,
            DiscoveryConfig(strategy="priority", max_depth=2, max_pages=10, max_actions=10),
        )
        result = await engine.discover(spa_url)
    finally:
        await driver.stop()

    routes = {p.route_path for p in result.pages}
    assert "/" in routes
    assert "/orders" in routes
    assert any(e.edge_kind == "client_route" for e in result.edges)
    assert any(t.name == "React" for t in result.technologies)


async def test_playwright_snapshot_handles_restricted_storage_security_error() -> None:
    restricted_routes = {
        "/": """<!doctype html><html><head><title>Strict Storage</title></head><body>
          <h1>Restricted Document</h1>
          <button id="ok-btn" type="button">Continue</button>
          <script>
            Object.defineProperty(window, 'localStorage', {
              get() {
                throw new DOMException(
                  "Access is denied for localStorage.",
                  'SecurityError'
                );
              }
            });
            Object.defineProperty(window, 'sessionStorage', {
              get() {
                throw new DOMException(
                  "Access is denied for sessionStorage.",
                  'SecurityError'
                );
              }
            });
          </script>
        </body></html>"""
    }
    for url in _start_test_server(restricted_routes):
        policy = SecurityPolicyEngine(
            ScopePolicy(allowed_domains=["127.0.0.1"], allow_local_benchmark=True, max_pages=5)
        )
        driver = PlaywrightBrowserDriver(policy, headless=True)
        await driver.start()
        try:
            snap = await driver.navigate(url)
            assert snap.title == "Strict Storage"
            assert any(c.text == "Continue" for c in snap.controls)
            assert all(s.storage_type == "cookie" for s in snap.storage_metadata)
        finally:
            await driver.stop()
