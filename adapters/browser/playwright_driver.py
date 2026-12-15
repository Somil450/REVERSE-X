"""Playwright + CDP browser driver for autonomous UI/state discovery and interaction."""

import contextlib
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal
from urllib.parse import urlparse

from playwright.async_api import (
    Browser,
    BrowserContext,
    CDPSession,
    Page,
    Playwright,
    Route,
    async_playwright,
)
from playwright.async_api import (
    Request as PWRequest,
)
from playwright.async_api import (
    Response as PWResponse,
)

from core.discovery.asset_analyzer import extract_endpoints_from_js
from core.discovery.state_hasher import compute_dom_structure_hash, compute_state_hash
from core.discovery.tech_detector import detect_technologies
from core.domain.discovery import (
    ControlKind,
    DiscoveredControl,
    DiscoveredForm,
    PageSnapshot,
    ResponsiveLayoutCheck,
    StorageKeyMetadata,
)
from core.exceptions import PolicyViolationError
from core.logging import get_logger
from core.security.policy import SecurityPolicyEngine
from core.synthesis.html_sanitizer import sanitize_captured_css, sanitize_captured_html

logger = get_logger(__name__)

_DOM_EXTRACTION_JS = Path(__file__).with_name("dom_extract.js").read_text(encoding="utf-8")

NetworkHook = Callable[[dict[str, Any]], Awaitable[None]]
OriginHook = Callable[[str, str, str, bool], Awaitable[None]]


class PlaywrightBrowserDriver:
    """Async Playwright + CDP driver enforcing scope policy and secret redaction."""

    def __init__(
        self,
        policy_engine: SecurityPolicyEngine,
        *,
        headless: bool = True,
        on_network_event: NetworkHook | None = None,
        on_origin_observed: OriginHook | None = None,
    ) -> None:
        self._policy = policy_engine
        self._headless = headless
        self._on_network_event = on_network_event
        self._on_origin_observed = on_origin_observed
        self._playwright: Playwright | None = None
        self._browser: Browser | None = None
        self._context: BrowserContext | None = None
        self._page: Page | None = None
        self._cdp: CDPSession | None = None
        self._pending_requests: dict[int, dict[str, Any]] = {}
        self._last_http_status: int | None = None
        self._last_redirected_from: str | None = None
        self._request_count: int = 0

    async def start(self) -> None:
        """Start Playwright Chromium browser and attach CDP & policy route interception."""
        self._playwright = await async_playwright().start()
        self._browser = await self._playwright.chromium.launch(headless=self._headless)
        self._context = await self._browser.new_context(viewport={"width": 1280, "height": 800})
        self._page = await self._context.new_page()
        self._cdp = await self._context.new_cdp_session(self._page)

        await self._page.route("**/*", self._handle_route)
        self._page.on("request", self._on_request)
        self._page.on("response", self._on_response)

    async def stop(self) -> None:
        """Cleanly close browser, context, and Playwright runtime."""
        if self._context is not None:
            await self._context.close()
        if self._browser is not None:
            await self._browser.close()
        if self._playwright is not None:
            await self._playwright.stop()
        self._context = None
        self._browser = None
        self._playwright = None
        self._page = None
        self._cdp = None

    @property
    def request_count(self) -> int:
        return self._request_count

    def set_origin_hook(self, hook: OriginHook | None) -> None:
        """Attach or update callback invoked when subresources/redirects observe an origin."""
        self._on_origin_observed = hook

    async def _handle_route(self, route: Route) -> None:
        url = route.request.url
        if url.startswith("data:") or url.startswith("blob:"):
            await route.continue_()
            return
        self._request_count += 1
        rtype = route.request.resource_type
        rel = (
            "api_backend"
            if rtype in {"xhr", "fetch"}
            else f"{rtype}_asset"
            if rtype in {"script", "stylesheet"}
            else "navigation_request"
        )
        source_url = self._page.url if self._page is not None else ""
        is_passive_asset = rtype in {
            "stylesheet",
            "image",
            "font",
            "media",
            "manifest",
        } or (rtype == "script" and route.request.method == "GET")
        try:
            self._policy.validate_url(url)
            self._policy.validate_http_method(route.request.method)
            if self._on_origin_observed is not None:
                await self._on_origin_observed(url, source_url, rel, True)
            await route.continue_()
        except PolicyViolationError as exc:
            if is_passive_asset:
                try:
                    self._policy.validate_public_asset_url(url)
                    if self._on_origin_observed is not None:
                        await self._on_origin_observed(url, source_url, rel, False)
                    await route.continue_()
                    return
                except PolicyViolationError:
                    pass
            if self._on_origin_observed is not None:
                await self._on_origin_observed(url, source_url, rel, False)
            logger.warning("playwright_blocked_request", url=url, reason=exc.message)
            await route.abort("blockedbyclient")

    def _on_request(self, request: PWRequest) -> None:
        self._pending_requests[id(request)] = {
            "url": request.url,
            "method": request.method,
            "resource_type": request.resource_type,
            "headers": dict(request.headers),
            "post_data": request.post_data,
        }

    async def _on_response(self, response: PWResponse) -> None:
        if self._on_network_event is None:
            return
        req_info = self._pending_requests.pop(id(response.request), None) or {
            "url": response.request.url,
            "method": response.request.method,
            "resource_type": response.request.resource_type,
            "headers": dict(response.request.headers),
            "post_data": response.request.post_data,
        }
        body_text: str | None = None
        ctype = response.headers.get("content-type", "")
        if "json" in ctype or "text" in ctype or "graphql" in ctype:
            try:
                body_text = (await response.text())[:16384]
            except Exception:
                body_text = None
        await self._on_network_event(
            {
                **req_info,
                "status": response.status,
                "response_headers": dict(response.headers),
                "content_type": ctype,
                "response_body": body_text,
            }
        )

    def _require_page(self) -> Page:
        if self._page is None:
            raise RuntimeError("PlaywrightBrowserDriver has not been started")
        return self._page

    async def _validate_current_page_origin(self, source_url: str) -> None:
        page = self._require_page()
        final_url = page.url
        if final_url and not final_url.startswith(("about:", "chrome-error:")):
            try:
                self._policy.validate_url(final_url)
            except PolicyViolationError:
                if self._on_origin_observed is not None:
                    await self._on_origin_observed(final_url, source_url, "redirect_target", False)
                raise

    async def navigate(self, url: str, *, timeout_ms: int = 15000) -> PageSnapshot:
        """Navigate safely to an authorized URL and capture a full PageSnapshot."""
        validated = self._policy.validate_url(url)
        page = self._require_page()
        resp = await page.goto(validated, wait_until="domcontentloaded", timeout=timeout_ms)
        await page.wait_for_timeout(150)
        # Wait briefly for networkidle/hydration only when DOM looks like an unmounted CSR/SPA shell
        for _ in range(5):
            needs_hydration = await page.evaluate(
                """() => {
                    const scripts = document.querySelectorAll('script').length;
                    if (scripts === 0) return false;
                    const interactive = document.querySelectorAll(
                        'a[href], button, input, select, [role="button"]'
                    ).length;
                    const rawTxt = document.body ? document.body.innerText || '' : '';
                    const txtLen = rawTxt.trim().length;
                    return interactive < 2 && txtLen < 80;
                }"""
            )
            if not needs_hydration:
                break
            with contextlib.suppress(Exception):
                await page.wait_for_load_state("networkidle", timeout=400)
            await page.wait_for_timeout(180)
        # Brief lazy-hydration scroll so below-the-fold feeds, cards, and thumbnails populate
        with contextlib.suppress(Exception):
            await page.evaluate("() => window.scrollTo(0, 720)")
            await page.wait_for_timeout(320)
            await page.evaluate("() => window.scrollTo(0, 0)")
            await page.wait_for_timeout(200)
        self._last_http_status = resp.status if resp is not None else None
        final_url = page.url
        self._last_redirected_from = validated if final_url != validated else None
        await self._validate_current_page_origin(validated)
        return await self.snapshot()

    async def scroll_page(self, *, steps: int = 1, wait_ms: int = 250) -> PageSnapshot:
        """Scroll downward in bounded steps to trigger lazy loading / infinite scroll."""
        page = self._require_page()
        for _ in range(max(1, steps)):
            prev_h = await page.evaluate(
                "() => document.documentElement ? document.documentElement.scrollHeight : 0"
            )
            await page.evaluate("() => window.scrollBy(0, Math.max(window.innerHeight, 600))")
            await page.wait_for_timeout(wait_ms)
            new_h = await page.evaluate(
                "() => document.documentElement ? document.documentElement.scrollHeight : 0"
            )
            if new_h == prev_h:
                break
        return await self.snapshot()

    async def click_selector(self, selector: str, *, timeout_ms: int = 5000) -> PageSnapshot:
        page = self._require_page()
        before_url = page.url
        await page.locator(selector).first.click(timeout=timeout_ms)
        await page.wait_for_timeout(150)
        await self._validate_current_page_origin(before_url)
        return await self.snapshot()

    async def fill_selector(
        self, selector: str, value: str, *, timeout_ms: int = 5000, submit: bool = False
    ) -> PageSnapshot:
        page = self._require_page()
        loc = page.locator(selector).first
        await loc.fill(value, timeout=timeout_ms)
        if submit:
            before_url = page.url
            await loc.press("Enter", timeout=timeout_ms)
            with contextlib.suppress(Exception):
                await page.wait_for_load_state("networkidle", timeout=1000)
            await page.wait_for_timeout(250)
            await self._validate_current_page_origin(before_url)
        else:
            await page.wait_for_timeout(100)
        return await self.snapshot()

    async def select_option(
        self, selector: str, value: str, *, timeout_ms: int = 5000
    ) -> PageSnapshot:
        page = self._require_page()
        before_url = page.url
        await page.locator(selector).first.select_option(value, timeout=timeout_ms)
        await page.wait_for_timeout(100)
        await self._validate_current_page_origin(before_url)
        return await self.snapshot()

    async def set_checkbox_or_switch(
        self, selector: str, checked: bool, *, timeout_ms: int = 5000
    ) -> PageSnapshot:
        page = self._require_page()
        loc = page.locator(selector).first
        role = (await loc.get_attribute("role")) or ""
        if role.lower() == "switch":
            current = (await loc.get_attribute("aria-checked")) == "true"
            if current != checked:
                await loc.click(timeout=timeout_ms)
        else:
            await loc.set_checked(checked, timeout=timeout_ms)
        await page.wait_for_timeout(100)
        return await self.snapshot()

    async def set_slider(
        self, selector: str, value: float, *, timeout_ms: int = 5000
    ) -> PageSnapshot:
        page = self._require_page()
        loc = page.locator(selector).first
        await loc.evaluate(
            """(el, val) => {
                el.value = String(val);
                el.dispatchEvent(new Event('input', { bubbles: true }));
                el.dispatchEvent(new Event('change', { bubbles: true }));
            }""",
            value,
            timeout=timeout_ms,
        )
        await page.wait_for_timeout(100)
        return await self.snapshot()

    async def check_responsive_layouts(self) -> list[ResponsiveLayoutCheck]:
        """Measure desktop and mobile layout behavior without mutating page state."""
        page = self._require_page()
        checks: list[ResponsiveLayoutCheck] = []
        original_viewport = page.viewport_size or {"width": 1280, "height": 800}

        viewports: tuple[tuple[Literal["desktop", "mobile"], int, int], ...] = (
            ("desktop", 1280, 800),
            ("mobile", 390, 844),
        )
        try:
            for name, width, height in viewports:
                await page.set_viewport_size({"width": width, "height": height})
                metrics = await page.evaluate(
                    """() => ({
                        scrollWidth: document.documentElement
                            ? document.documentElement.scrollWidth
                            : window.innerWidth,
                        visibleControls: Array.from(
                            document.querySelectorAll('a,button,input,select')
                        ).filter(el => {
                                const r = el.getBoundingClientRect();
                                return r.width > 0 && r.height > 0;
                            }).length
                    })"""
                )
                checks.append(
                    ResponsiveLayoutCheck(
                        viewport_name=name,
                        width=width,
                        height=height,
                        scroll_width=int(metrics["scrollWidth"]),
                        has_horizontal_overflow=int(metrics["scrollWidth"]) > width,
                        visible_controls_count=int(metrics["visibleControls"]),
                    )
                )
        finally:
            await page.set_viewport_size(original_viewport)
        return checks

    async def evaluate_readonly(self, expression: str) -> Any:
        page = self._require_page()
        return await page.evaluate(expression)

    async def snapshot(self) -> PageSnapshot:
        """Extract DOM controls, forms, ARIA summary, technologies, and redacted storage."""
        page = self._require_page()
        raw: dict[str, Any] | None = None
        for attempt in range(3):
            try:
                raw = await page.evaluate(_DOM_EXTRACTION_JS)
                break
            except Exception as exc:
                msg = str(exc)
                transient = "Execution context was destroyed" in msg or "Cannot find context" in msg
                if transient and attempt < 2:
                    await page.wait_for_timeout(200)
                    continue
                raise
        assert raw is not None
        url = page.url
        parsed = urlparse(url)
        route_path = parsed.path or "/"
        if parsed.fragment and parsed.fragment.startswith("/"):
            route_path = parsed.fragment

        controls = [
            DiscoveredControl(
                control_id=c["control_id"],
                kind=ControlKind(c["kind"]),
                tag=c["tag"],
                role=c["role"],
                name=c["name"],
                text=c["text"],
                selector=c["selector"],
                fallback_selectors=c["fallback_selectors"],
                input_type=c["input_type"],
                value=c["value"],
                placeholder=c["placeholder"],
                options=c["options"],
                min_value=c["min_value"],
                max_value=c["max_value"],
                step_value=c["step_value"],
                checked=c["checked"],
                disabled=c["disabled"],
                visible=c["visible"],
                href=c["href"],
                form_id=c["form_id"],
                computed_style=c["computed_style"],
                attributes=c["attributes"],
            )
            for c in raw["controls"]
        ]
        forms = [DiscoveredForm(**f) for f in raw["forms"]]
        technologies = detect_technologies(
            html_snippet=raw["html_snippet"],
            scripts=raw["scripts"],
            stylesheets=raw["stylesheets"],
            runtime_markers=raw["runtime_markers"],
        )

        # Redacted cookies and browser storage metadata
        storage_meta: list[StorageKeyMetadata] = []
        if self._context is not None:
            try:
                cookies = await self._context.cookies([url])
            except Exception:
                cookies = []
            for cookie in cookies:
                storage_meta.append(
                    StorageKeyMetadata(
                        storage_type="cookie",
                        key=cookie["name"],
                        value_redacted=True,
                        value_preview="[REDACTED]",
                        value_length=len(cookie.get("value", "")),
                        attributes={
                            "domain": cookie.get("domain"),
                            "httpOnly": cookie.get("httpOnly"),
                            "secure": cookie.get("secure"),
                            "sameSite": cookie.get("sameSite"),
                        },
                    )
                )
        for item in raw.get("local_keys", []):
            storage_meta.append(
                StorageKeyMetadata(
                    storage_type="local_storage",
                    key=item["key"],
                    value_redacted=True,
                    value_preview="[REDACTED]",
                    value_length=int(item["length"]),
                )
            )
        for item in raw.get("session_keys", []):
            storage_meta.append(
                StorageKeyMetadata(
                    storage_type="session_storage",
                    key=item["key"],
                    value_redacted=True,
                    value_preview="[REDACTED]",
                    value_length=int(item["length"]),
                )
            )

        # Accessibility summary from discovered roles + names
        a11y_summary = [
            {
                "role": c.role or c.tag,
                "name": c.name,
                "kind": c.kind.value,
                "disabled": c.disabled,
            }
            for c in controls
            if c.visible
        ][:100]

        state_hash = compute_state_hash(
            route_path=route_path,
            title=raw["title"],
            controls=controls,
            dialogs_open=raw["dialogs_open"],
            text_excerpt=raw["text_excerpt"],
        )
        dom_structure_hash = compute_dom_structure_hash(
            structure_tokens=list(raw.get("structure_tokens", [])),
            controls=controls,
            forms=forms,
        )

        redacted_structured: list[dict[str, Any]] = []
        for sp in list(raw.get("structured_payloads", []))[:6]:
            if isinstance(sp, dict):
                cleaned_sp, _ = self._policy.redact_mapping(sp)
                redacted_structured.append(cleaned_sp)
        parsed_u = urlparse(url)
        page_origin = (
            f"{parsed_u.scheme}://{parsed_u.netloc}" if parsed_u.scheme and parsed_u.netloc else ""
        )
        inline_hints = extract_endpoints_from_js(
            raw.get("html_snippet", ""), source_url=url, base_origin=page_origin
        )
        if inline_hints:
            redacted_structured.append({"source": "inline_js", "endpoints": inline_hints})

        return PageSnapshot(
            url=url,
            final_url=url,
            redirected_from=self._last_redirected_from,
            http_status=self._last_http_status,
            route_path=route_path,
            title=raw["title"],
            state_hash=state_hash,
            dom_structure_hash=dom_structure_hash,
            dom_depth=raw["dom_depth"],
            dom_node_count=raw["dom_node_count"],
            accessibility_summary=a11y_summary,
            controls=controls,
            forms=forms,
            dialogs_open=raw["dialogs_open"],
            scripts=raw["scripts"],
            stylesheets=raw["stylesheets"],
            technologies=technologies,
            storage_metadata=storage_meta,
            theme_tokens={
                str(k): str(v) for k, v in dict(raw.get("theme_tokens") or {}).items() if v
            },
            sections=list(raw.get("sections") or [])[:24],
            structured_payloads=redacted_structured,
            text_excerpt=raw["text_excerpt"],
            captured_html=sanitize_captured_html(str(raw.get("captured_html") or "")),
            captured_css=sanitize_captured_css(str(raw.get("captured_css") or "")),
            stylesheet_links=[
                str(u)
                for u in list(raw.get("stylesheet_links") or [])[:20]
                if isinstance(u, str) and u.startswith(("http://", "https://"))
            ],
        )
