"""Playwright end-to-end tests for Stage 3 interaction & Stage 4 network correlation."""

import json
import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from adapters.browser.playwright_driver import PlaywrightBrowserDriver
from core.browser.interaction_engine import InteractionEngine
from core.domain.models import ScopePolicy
from core.network.correlator import NetworkIntelligenceEngine
from core.security.policy import SecurityPolicyEngine

_APP_HTML = """<!doctype html>
<html>
<head><title>Interactive Control Bench</title></head>
<body>
  <h1>Smart Control Panel</h1>
  <form id="item-form" onsubmit="event.preventDefault(); submitItem();">
    <label for="item-name">Item Name</label>
    <input id="item-name" name="item_name" type="text" />
    <label for="item-tier">Tier</label>
    <select id="item-tier" name="tier">
      <option value="standard">Standard</option>
      <option value="express">Express</option>
    </select>
    <button type="submit" id="add-btn">Create Item</button>
  </form>

  <button type="button" id="mode-switch" role="switch"
    aria-label="Turbo Mode" aria-checked="false" onclick="toggleTurbo()">Turbo</button>

  <label for="threshold">Threshold</label>
  <input id="threshold" type="range" min="0" max="100" step="25" value="25"
    onchange="updateThreshold(this.value)" />

  <button type="button" id="danger-btn" onclick="fetch('/api/danger', {method:'DELETE'})">
    Delete Account
  </button>

  <div id="status">Idle</div>

  <script>
    async function submitItem() {
      const name = document.getElementById('item-name').value;
      const tier = document.getElementById('item-tier').value;
      const res = await fetch('/api/items', {
        method: 'POST',
        headers: {'Content-Type': 'application/json', 'X-Api-Key': 'secret-key-999'},
        body: JSON.stringify({name, tier})
      });
      const data = await res.json();
      document.getElementById('status').innerText = 'Created:' + data.id;
    }
    async function toggleTurbo() {
      const el = document.getElementById('mode-switch');
      const next = el.getAttribute('aria-checked') !== 'true';
      el.setAttribute('aria-checked', String(next));
      await fetch('/api/settings/turbo', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({enabled: next})
      });
      document.getElementById('status').innerText = 'Turbo:' + next;
    }
    async function updateThreshold(val) {
      await fetch('/api/settings/threshold', {
        method: 'POST',
        headers: {'Content-Type': 'application/json'},
        body: JSON.stringify({threshold: Number(val)})
      });
      document.getElementById('status').innerText = 'Threshold:' + val;
    }
  </script>
</body>
</html>"""


@pytest.fixture()
def interactive_server() -> Iterator[str]:
    state: dict[str, object] = {"items": [], "turbo": False, "threshold": 25}

    class Handler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.end_headers()
            self.wfile.write(_APP_HTML.encode("utf-8"))

        def do_POST(self) -> None:  # noqa: N802
            length = int(self.headers.get("Content-Length", "0"))
            body = json.loads(self.rfile.read(length).decode("utf-8") or "{}")
            if self.path == "/api/items":
                items = state["items"]
                assert isinstance(items, list)
                new_id = len(items) + 1
                item = {"id": new_id, **body}
                items.append(item)
                resp = item
                code = 201
            elif self.path == "/api/settings/turbo":
                state["turbo"] = bool(body.get("enabled", False))
                resp = {"turbo": state["turbo"]}
                code = 200
            elif self.path == "/api/settings/threshold":
                state["threshold"] = body.get("threshold", 25)
                resp = {"threshold": state["threshold"]}
                code = 200
            else:
                resp = {"error": "unknown"}
                code = 404
            self.send_response(code)
            self.send_header("Content-Type", "application/json")
            self.end_headers()
            self.wfile.write(json.dumps(resp).encode("utf-8"))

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


async def test_autonomous_interaction_and_action_network_correlation(
    interactive_server: str,
) -> None:
    policy = SecurityPolicyEngine(
        ScopePolicy(
            allowed_domains=["127.0.0.1"],
            allow_local_benchmark=True,
            require_approval_for_destructive=True,
        )
    )
    net_engine = NetworkIntelligenceEngine(policy)

    async def on_net(raw: dict[str, object]) -> None:
        await net_engine.record_raw_http_event(raw)

    driver = PlaywrightBrowserDriver(policy, headless=True, on_network_event=on_net)
    await driver.start()
    try:
        interactor = InteractionEngine(
            driver,
            policy,
            network_event_counter=net_engine.event_count,
            network_event_slice=net_engine.event_ids_since,
        )
        trace = await interactor.run_autonomous_session(interactive_server, max_steps=10)
    finally:
        await driver.stop()

    outcomes = {r.element_identifier: r.execution_outcome for r in trace.actions}
    # Destructive button must be blocked by SecurityPolicyEngine
    assert outcomes.get("#danger-btn") == "blocked_by_policy"
    # Form submit, switch, and slider should execute cleanly
    assert outcomes.get("#add-btn") == "succeeded"
    assert outcomes.get("#mode-switch") == "succeeded"
    assert outcomes.get("#threshold") == "succeeded"

    report = net_engine.analyze(
        title="Smart Control Panel",
        target_url=interactive_server,
        action_records=trace.actions,
    )
    ep_sigs = {f"{e.method} {e.path_template}" for e in report.endpoints}
    assert "POST /api/items" in ep_sigs
    assert "POST /api/settings/turbo" in ep_sigs
    assert "POST /api/settings/threshold" in ep_sigs
    assert "DELETE /api/danger" not in ep_sigs

    # Verify switch -> POST /api/settings/turbo correlation
    corr_map = {c.element_identifier: c.endpoint_signatures for c in report.correlations}
    assert "POST /api/settings/turbo" in corr_map.get("#mode-switch", [])
    assert "POST /api/items" in corr_map.get("#add-btn", [])

    # Verify x-api-key header was redacted
    post_items_evs = [e for e in report.events if e.path == "/api/items"]
    assert post_items_evs
    assert post_items_evs[0].request_headers.get("x-api-key") == "[REDACTED]"
