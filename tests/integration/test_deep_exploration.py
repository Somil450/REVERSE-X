"""Deep recursive autonomous exploration integration & resilience test suite."""

import threading
from collections.abc import Iterator
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from typing import Any

from fastapi.testclient import TestClient

from adapters.browser.playwright_driver import PlaywrightBrowserDriver
from adapters.database.session import DatabaseManager
from apps.api.main import create_app
from core.config import Settings
from core.discovery.crawler import DiscoveryEngine
from core.discovery.frontier import ExplorationFrontier, abstract_route_pattern, canonicalize_url
from core.discovery.origin_classifier import OriginTracker, classify_origin
from core.discovery.relationship_graph import build_application_relationship_graph
from core.domain.discovery import DiscoveryConfig
from core.domain.models import ScopePolicy
from core.security.policy import SecurityPolicyEngine


def _start_multiroute_app() -> Iterator[tuple[str, str]]:
    """Spin up a controlled 120-route web app AND a cross-origin API server."""

    class ApiHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            body = '{"service":"cross-origin-catalog","items":[{"id":1,"name":"Alpha"}]}'
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Access-Control-Allow-Origin", "*")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, format: str, *args: object) -> None:
            return

    api_server = ThreadingHTTPServer(("localhost", 0), ApiHandler)
    api_port = api_server.server_address[1]
    api_url = f"http://localhost:{api_port}"
    threading.Thread(target=api_server.serve_forever, daemon=True).start()

    class WebHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            raw_path = self.path
            path = raw_path.split("?")[0]
            if path == "/sitemap.xml":
                xml = (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    "<urlset>"
                    "<url><loc>/section/0</loc></url>"
                    "<url><loc>/section/1</loc></url>"
                    "<url><loc>/dynamic-hub</loc></url>"
                    "</urlset>"
                )
                # Build absolute sitemap locs dynamically using Host header
                host = self.headers.get("Host", "127.0.0.1")
                xml = (
                    '<?xml version="1.0" encoding="UTF-8"?>'
                    "<urlset>"
                    f"<url><loc>http://{host}/section/0</loc></url>"
                    f"<url><loc>http://{host}/section/1</loc></url>"
                    f"<url><loc>http://{host}/dynamic-hub</loc></url>"
                    "</urlset>"
                )
                self._send(200, "application/xml", xml)
                return

            if path == "/broken-404":
                self._send(404, "text/html", "<h1>404 Not Found</h1>")
                return
            if path == "/unavailable-503":
                self._send(503, "text/html", "<h1>Service Unavailable</h1>")
                return

            if path == "/":
                html = f"""<!doctype html><html><head><title>Portal Home</title></head><body>
                  <nav>
                    <a href="/section/0">Section 0</a>
                    <a href="/section/1">Section 1</a>
                    <a href="/section/2">Section 2</a>
                    <a href="/catalog?page=1">Catalog</a>
                    <a href="/dynamic-hub">Dynamic Hub</a>
                    <a href="/cycle-a">Cycle Start</a>
                  </nav>
                  <main>
                    <p>Primary landing portal.</p>
                    <button id="open-dlg"
                      onclick="document.getElementById('nav-dlg').showModal()">More Routes</button>
                    <dialog id="nav-dlg" aria-label="Extra Navigation">
                      <a href="/modal-destination">Modal Target</a>
                    </dialog>
                    <div role="tablist">
                      <button role="tab" id="tab-api"
                        onclick="fetch('{api_url}/v1/catalog').catch(()=>{{}});
                                 document.getElementById('tab-out').innerHTML =
                                   '<a href=/tab-route>Tab Revealed</a>';">API Tab</button>
                    </div>
                    <div id="tab-out"></div>
                  </main>
                  <footer>
                    <a href="/broken-404">Broken Page</a>
                    <a href="/unavailable-503">Down Page</a>
                    <a href="https://about.youtube/">About YouTube External</a>
                    <a href="https://docs.external-partner.invalid/guide">Partner Docs</a>
                  </footer>
                </body></html>"""
                self._send(200, "text/html", html)
                return

            if path.startswith("/section/"):
                sec_id = int(path.split("/")[-1])
                links = "".join(
                    f'<a href="/module/{sec_id}/{m}">Module {sec_id}-{m}</a>\n' for m in range(25)
                )
                next_sec = f'<a href="/section/{sec_id + 1}">Next Section</a>' if sec_id < 4 else ""
                html = (
                    f"<!doctype html><html><head><title>Section {sec_id}</title></head>"
                    f"<body><h1>Section {sec_id}</h1>{links}{next_sec}"
                    f"<a href='/'>Back Home</a></body></html>"
                )
                self._send(200, "text/html", html)
                return

            if path.startswith("/module/"):
                parts = [p for p in path.split("/") if p]
                sec_id = parts[1]
                mod_id = parts[2]
                html = (
                    f"<!doctype html><html><head><title>Module {sec_id}.{mod_id}</title></head>"
                    f"<body><h1>Module {sec_id}-{mod_id}</h1>"
                    f"<p>Nested content for {sec_id}/{mod_id}</p>"
                    f"<a href='/section/{sec_id}'>Parent Section</a></body></html>"
                )
                self._send(200, "text/html", html)
                return

            if path == "/catalog":
                page_num = 1
                if "page=" in raw_path:
                    page_num = int(raw_path.split("page=")[-1].split("&")[0])
                next_pg = (
                    f'<a rel="next" href="/catalog?page={page_num + 1}">Next</a>'
                    if page_num < 30
                    else ""
                )
                html = (
                    f"<!doctype html><html><head><title>Catalog p{page_num}</title></head>"
                    f"<body><h1>Catalog Page {page_num}</h1>{next_pg}</body></html>"
                )
                self._send(200, "text/html", html)
                return

            if path == "/cycle-a":
                self._send(
                    200,
                    "text/html",
                    "<html><head><title>Cycle A</title></head>"
                    "<body><a href='/cycle-b'>B</a></body></html>",
                )
                return
            if path == "/cycle-b":
                self._send(
                    200,
                    "text/html",
                    "<html><head><title>Cycle B</title></head><body>"
                    "<a href='/cycle-a'>Back A</a><a href='/cycle-c'>C</a></body></html>",
                )
                return
            if path == "/cycle-c":
                self._send(
                    200,
                    "text/html",
                    "<html><head><title>Cycle C</title></head>"
                    "<body><a href='/cycle-a'>Loop A</a></body></html>",
                )
                return

            if path in {"/dynamic-hub", "/modal-destination", "/tab-route", "/scroll-target"}:
                extra = (
                    """
                    <div id="lazy" style="margin-top: 2200px;"></div>
                    <script>
                      window.addEventListener('scroll', () => {
                        if (!document.getElementById('scroll-link')) {
                          const a = document.createElement('a');
                          a.id = 'scroll-link';
                          a.href = '/scroll-target';
                          a.textContent = 'Lazy Loaded Target';
                          document.getElementById('lazy').appendChild(a);
                        }
                      });
                    </script>
                    """
                    if path == "/dynamic-hub"
                    else ""
                )
                html = (
                    f"<!doctype html><html><head><title>Route {path}</title></head>"
                    f"<body><h1>{path}</h1>{extra}</body></html>"
                )
                self._send(200, "text/html", html)
                return

            self._send(404, "text/html", "<h1>Unknown</h1>")

        def _send(self, code: int, ctype: str, body: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", f"{ctype}; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, format: str, *args: object) -> None:
            return

    web_server = ThreadingHTTPServer(("127.0.0.1", 0), WebHandler)
    web_port = web_server.server_address[1]
    web_url = f"http://127.0.0.1:{web_port}"
    threading.Thread(target=web_server.serve_forever, daemon=True).start()
    try:
        yield web_url, api_url
    finally:
        web_server.shutdown()
        web_server.server_close()
        api_server.shutdown()
        api_server.server_close()


def test_frontier_canonicalization_and_pagination_cap() -> None:
    c1 = canonicalize_url("HTTPS://Example.COM/items/42/?utm_source=x&b=2&a=1#frag")
    c2 = canonicalize_url("https://example.com/items/42?a=1&b=2&fbclid=zzz")
    assert c1 == c2 == "https://example.com/items/42?a=1&b=2"
    assert abstract_route_pattern("https://example.com/users/99/orders/100?page=7") == (
        "/users/{int}/orders/{int}?page={num}"
    )

    frontier = ExplorationFrontier(strategy="priority", max_depth=5, max_per_route_pattern=3)
    accepted = 0
    capped = 0
    for pg in range(1, 10):
        entry = frontier.enqueue(
            f"https://example.com/catalog?page={pg}", depth=1, discovery_kind="pagination"
        )
        assert entry is not None
        if entry.status == "pending":
            popped = frontier.pop_next()
            assert popped is not None
            frontier.mark_visited(popped.canonical_url)
            accepted += 1
        elif entry.status == "skipped_pattern_cap":
            capped += 1
    assert accepted == 3
    assert capped == 6


def test_origin_classifier_categorizes_domains_and_cdns() -> None:
    assert (
        classify_origin(
            "https://api.example.com/v1/orders",
            target_url="https://app.example.com/",
            relationship="api_backend",
        )
        == "internal_service"
    )
    assert (
        classify_origin(
            "https://about.youtube/",
            target_url="https://www.youtube.com/",
            relationship="frontend_link",
        )
        == "related_website"
    )
    assert (
        classify_origin(
            "https://www.gstatic.com/app.js",
            target_url="https://www.youtube.com/",
            relationship="script_asset",
        )
        == "cdn"
    )

    tracker = OriginTracker("https://www.youtube.com/")
    orig = tracker.record(
        "https://about.youtube/",
        source_url="https://www.youtube.com/",
        relationship="frontend_link",
        authorized=False,
    )
    assert orig is not None
    assert orig.approval_status == "pending_approval"
    assert orig.authorized is False


async def test_deep_exploration_exceeds_old_caps_and_survives_external_and_broken_links() -> None:
    for web_url, api_url in _start_multiroute_app():
        policy = SecurityPolicyEngine(
            ScopePolicy(
                allowed_domains=["127.0.0.1"],
                allow_local_benchmark=True,
                exploration_mode="maximum_coverage",
                crawl_strategy="priority",
                max_pages=160,
                max_actions=300,
                max_depth=10,
                max_requests=2000,
                max_per_route_pattern=150,
                max_scroll_steps=2,
            )
        )
        driver = PlaywrightBrowserDriver(policy, headless=True)
        await driver.start()
        try:
            cfg = DiscoveryConfig(
                mode="maximum_coverage",
                strategy="priority",
                max_depth=10,
                max_pages=160,
                max_actions=300,
                max_requests=2000,
                max_scroll_steps=2,
                max_per_route_pattern=150,
                check_responsive=False,
            )
            engine = DiscoveryEngine(driver, policy, cfg)
            res = await engine.discover(web_url)
        finally:
            await driver.stop()

        # Explored well beyond old 50-page limit (100+ reachable routes across /section & /module)
        assert res.pages_visited >= 80
        routes = {p.route_path for p in res.pages}
        assert "/scroll-target" in routes
        assert "/modal-destination" in routes
        assert "/tab-route" in routes
        assert "/cycle-c" in routes

        # Broken 404/503 pages recorded without crashing crawl
        fail_cats = {fp.category for fp in res.failed_pages}
        assert "broken_link" in fail_cats
        assert "service_unavailable" in fail_cats

        # External link like https://about.youtube/ recorded as pending without failing job
        origins_by_host = {o.host: o for o in res.discovered_origins}
        assert "about.youtube" in origins_by_host
        assert origins_by_host["about.youtube"].approval_status == "pending_approval"
        assert "https://about.youtube/" in res.skipped_out_of_scope
        # Cross-origin backend API fetch observed as unauthorized pending origin
        api_host = api_url.split("://")[1].split(":")[0]
        assert api_host in origins_by_host

        # Unified multi-layer graph builds cleanly with epistemic labels
        app_graph = build_application_relationship_graph(target_url=web_url, discovery=res)
        node_types = {n.node_type for n in app_graph.nodes}
        assert {"domain", "page", "route", "ui_component", "external_dependency"}.issubset(
            node_types
        )


def test_api_batch_origin_authorization_and_resume_workflow(tmp_path: Any) -> None:
    db_path = tmp_path / "deep_explore_test.db"
    cfg = Settings(
        _env_file=None,
        database_url=f"sqlite+aiosqlite:///{db_path.as_posix()}",
        database_sync_url=f"sqlite:///{db_path.as_posix()}",
        llm_provider="mock",
        generated_projects_dir=tmp_path / "generated",
        artifacts_dir=tmp_path / "artifacts",
    )
    db_mgr = DatabaseManager(cfg.database_url)
    app = create_app(cfg, db_manager=db_mgr)

    for web_url, api_url in _start_multiroute_app():
        with TestClient(app) as client:
            proj_res = client.post(
                "/api/v1/projects",
                json={
                    "name": "Deep Portal",
                    "target_url": web_url,
                    "scope_policy": {
                        "allowed_domains": ["127.0.0.1"],
                        "allow_local_benchmark": True,
                        "exploration_mode": "quick_scan",
                        "max_pages": 15,
                        "max_actions": 10,
                    },
                },
            )
            assert proj_res.status_code == 201
            proj = proj_res.json()

            job_res = client.post("/api/v1/jobs", json={"project_id": proj["id"]})
            assert job_res.status_code == 201
            job_id = job_res.json()["id"]

            run_res = client.post(f"/api/v1/jobs/{job_id}/run")
            assert run_res.status_code == 200

            # Poll until COMPLETED (up to 30s)
            import time

            for _ in range(120):
                st = client.get(f"/api/v1/jobs/{job_id}").json()
                if st["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
                    break
                time.sleep(0.25)

            ws = client.get(f"/api/v1/jobs/{job_id}/workspace").json()
            assert ws["job"]["status"] == "COMPLETED"
            assert ws["discovery"]["pages_visited"] >= 1
            pending_hosts = [
                o["host"]
                for o in ws["discovery"]["discovered_origins"]
                if o["approval_status"] == "pending_approval"
            ]
            assert "about.youtube" in pending_hosts

            # Batch approve newly discovered cross-origin localhost API server (resume cleanly)
            api_host = api_url.split("://")[1].split(":")[0]
            auth_res = client.post(
                f"/api/v1/jobs/{job_id}/authorize-origins",
                json={"origins": [api_host, "partner.internal.example"], "resume": True},
            )
            assert auth_res.status_code == 200
            auth_data = auth_res.json()
            assert api_host in auth_data["authorized_domains"]
            assert "partner.internal.example" in auth_data["authorized_domains"]
            assert auth_data["resumed"] is True

            # Verify persisted project scope_policy reflects batch authorization
            updated_proj = client.get(f"/api/v1/projects/{proj['id']}").json()
            assert "partner.internal.example" in updated_proj["scope_policy"]["allowed_domains"]

            # Wait briefly for continuation job to finish cleanly before teardown
            cont_job_id = auth_data["job_id"]
            st2 = {"status": "CREATED"}
            for _ in range(120):
                st2 = client.get(f"/api/v1/jobs/{cont_job_id}").json()
                if st2["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
                    break
                time.sleep(0.25)
            assert st2["status"] == "COMPLETED"


def test_full_website_url_reconstruction_extracts_js_forms_ssr_theme_and_crud(
    tmp_path: Any,
) -> None:
    """Given ONLY a target URL with HTML/SSR/forms/public JS, infer DB, CRUD API & multi-page UI."""
    import subprocess
    import sys

    class PortalHandler(BaseHTTPRequestHandler):
        def do_GET(self) -> None:  # noqa: N802
            path = self.path.split("?")[0]
            if path == "/assets/app.js":
                js = (
                    "export async function loadFeed(){ return fetch('/api/v1/videos'); }\n"
                    "export async function postComment(d){"
                    " return fetch('/api/v1/comments', {method:'POST', body:JSON.stringify(d)}); }"
                )
                self._send(200, "application/javascript", js)
                return
            if path == "/api/v1/videos":
                self._send(
                    200,
                    "application/json",
                    '{"items":[{"id":1,"title":"Intro Video","views":1200}]}',
                )
                return
            if path == "/explore":
                html = (
                    "<!doctype html><html><head><title>Explore Stream</title></head>"
                    "<body style='background:#111827;color:#f9fafb;'>"
                    "<section><h2>Trending Now</h2><p>Featured channels & clips</p></section>"
                    "</body></html>"
                )
                self._send(200, "text/html", html)
                return
            html = """<!doctype html><html><head>
              <title>StreamTube Portal</title>
              <meta name="description" content="Video catalog & community channels" />
              <script type="application/ld+json">
                {"@type": "Channel", "handle": "@creators", "subscribers": 5000}
              </script>
            </head>
            <body style="background:#0b0f19;color:#f1f5f9;">
              <header><nav><a href="/explore">Explore</a></nav></header>
              <main>
                <section><h1>Featured Stream</h1><p>Daily highlights</p></section>
                <form id="search-form" action="/search" method="GET">
                  <input type="search" name="query" placeholder="Search videos" />
                  <select name="category">
                    <option value="music">Music</option>
                    <option value="tech">Tech</option>
                  </select>
                  <button type="submit">Find</button>
                </form>
              </main>
              <script src="/assets/app.js"></script>
            </body></html>"""
            self._send(200, "text/html", html)

        def _send(self, code: int, ctype: str, body: str) -> None:
            self.send_response(code)
            self.send_header("Content-Type", f"{ctype}; charset=utf-8")
            self.end_headers()
            self.wfile.write(body.encode("utf-8"))

        def log_message(self, format: str, *args: object) -> None:
            return

    server = ThreadingHTTPServer(("127.0.0.1", 0), PortalHandler)
    port = server.server_address[1]
    base_url = f"http://127.0.0.1:{port}"
    threading.Thread(target=server.serve_forever, daemon=True).start()

    try:
        db_path = tmp_path / "full_site_recon.db"
        cfg = Settings(
            _env_file=None,
            database_url=f"sqlite+aiosqlite:///{db_path.as_posix()}",
            database_sync_url=f"sqlite:///{db_path.as_posix()}",
            llm_provider="mock",
            generated_projects_dir=tmp_path / "generated",
            artifacts_dir=tmp_path / "artifacts",
        )
        db_mgr = DatabaseManager(cfg.database_url)
        app = create_app(cfg, db_manager=db_mgr)
        with TestClient(app) as client:
            proj = client.post(
                "/api/v1/projects",
                json={
                    "name": "StreamTube",
                    "target_url": base_url,
                    "scope_policy": {
                        "allowed_domains": ["127.0.0.1"],
                        "allow_local_benchmark": True,
                        "exploration_mode": "deep_scan",
                        "max_pages": 15,
                        "max_actions": 10,
                    },
                },
            ).json()
            job_id = client.post("/api/v1/jobs", json={"project_id": proj["id"]}).json()["id"]
            assert client.post(f"/api/v1/jobs/{job_id}/run").status_code == 200

            import time

            for _ in range(120):
                st = client.get(f"/api/v1/jobs/{job_id}").json()
                if st["status"] in {"COMPLETED", "FAILED", "CANCELLED"}:
                    break
                time.sleep(0.25)

            ws = client.get(f"/api/v1/jobs/{job_id}/workspace").json()
            assert ws["job"]["status"] == "COMPLETED"

            # Verify public JS bundle + form + JSON-LD endpoints and DB entities inferred
            ep_sigs = {
                f"{e['method']} {e['path_template']}" for e in ws["network_report"]["endpoints"]
            }
            assert "GET /api/v1/videos" in ep_sigs
            assert "POST /api/v1/comments" in ep_sigs
            assert "GET /search" in ep_sigs

            ent_names = {e["name"] for e in ws["behavioral_ir"]["entities"]}
            assert "Channel" in ent_names
            assert "Search" in ent_names

            gen_files = set(ws["generated_files"])
            assert "frontend/src/data/blueprint.ts" in gen_files
            assert "frontend/src/components/EntityExplorer.tsx" in gen_files

            # Verify reconstructed standalone backend CRUD + search operates cleanly
            from pathlib import Path

            pdir = Path(ws["reconstruction"]["project_dir"])
            proc = subprocess.run(
                [
                    sys.executable,
                    "-c",
                    (
                        "import sys; sys.path.insert(0, r'" + str(pdir / "backend") + "'); "
                        "from fastapi.testclient import TestClient; from main import app; "
                        "c = TestClient(app); c.__enter__(); "
                        "assert c.get('/health').status_code == 200; "
                        "r = c.post('/api/channels', json={'handle':'@new','subscribers':42}); "
                        "assert r.status_code == 201; "
                        "q = c.get('/api/channels?q=new'); "
                        "assert q.status_code == 200 and len(q.json()['items']) >= 1"
                    ),
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            assert proc.returncode == 0, proc.stdout + proc.stderr
    finally:
        server.shutdown()
        server.server_close()
