"""Record a genuine end-to-end Chromium demonstration video of REVERSE-X v1.1.

Launches an authorized unseen target FastAPI application, boots the REVERSE-X API +
built React dashboard UI on loopback ports, drives a full reconstruction job through
Chromium with Playwright video capture enabled, and saves `docs/assets/reversex_v11_demo.webm`.
"""

import asyncio
import shutil
import socket
import tempfile
import threading
import time
from pathlib import Path
from typing import Any

import httpx
import uvicorn
from fastapi import FastAPI, HTTPException
from fastapi.responses import HTMLResponse
from fastapi.staticfiles import StaticFiles
from playwright.async_api import async_playwright
from pydantic import BaseModel

from adapters.database.session import DatabaseManager
from apps.api.main import create_app
from core.config import Settings


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


def _demo_target_app() -> FastAPI:
    app = FastAPI(title="DemoVault Portal")
    holds: list[dict[str, Any]] = []

    class QuoteIn(BaseModel):
        subtotal: float = 40.0

    class ReserveIn(BaseModel):
        sku: str = "SKU-1"
        qty: int = 3

    @app.get("/", response_class=HTMLResponse)
    def home() -> str:
        return """<!doctype html><html><body>
        <h1>DemoVault Commerce Portal</h1>
        <button id="q" onclick="quote()">Quote Order</button>
        <button id="r" onclick="reserve()">Reserve Stock</button>
        <script>
          async function quote() {
            await fetch('/api/orders/quote', {
              method: 'POST', headers: {'Content-Type': 'application/json'},
              body: JSON.stringify({subtotal: 40.0})
            });
          }
          async function reserve() {
            await fetch('/api/orders/reserve', {
              method: 'POST', headers: {'Content-Type': 'application/json'},
              body: JSON.stringify({sku: 'SKU-1', qty: 4})
            });
            await fetch('/api/orders/reserve');
          }
        </script></body></html>"""

    @app.get("/api/ping")
    def ping() -> dict[str, str]:
        return {"status": "ok"}

    @app.post("/api/orders/quote")
    def quote_order(p: QuoteIn) -> dict[str, Any]:
        rate = 0.14 if p.subtotal >= 75.0 else 0.0
        disc = round(p.subtotal * rate, 2)
        return {"discount": disc, "total": round(p.subtotal - disc, 2), "eligible": rate > 0}

    @app.post("/api/orders/reserve")
    def reserve_stock(p: ReserveIn) -> dict[str, Any]:
        if p.qty < 2 or p.qty > 6:
            raise HTTPException(status_code=409, detail="Quantity outside [2, 6]")
        rec = {"id": len(holds) + 1, "sku": p.sku, "qty": p.qty}
        holds.append(rec)
        return rec

    @app.get("/api/orders/reserve")
    def list_reserves() -> dict[str, Any]:
        return {"items": list(holds)}

    return app


def _start_uvicorn(app: FastAPI, probe_url_path: str) -> tuple[str, uvicorn.Server]:
    port = _free_port()
    srv = uvicorn.Server(uvicorn.Config(app, host="127.0.0.1", port=port, log_level="warning"))
    th = threading.Thread(target=srv.run, daemon=True)
    th.start()
    url = f"http://127.0.0.1:{port}"
    deadline = time.monotonic() + 12.0
    while time.monotonic() < deadline:
        try:
            if httpx.get(f"{url}{probe_url_path}", timeout=0.5).status_code == 200:
                return url, srv
        except Exception:
            time.sleep(0.1)
    raise RuntimeError(f"Server did not start on {url}")


async def record_demo() -> Path:
    """Execute live UI + API walkthrough and store recorded `.webm` demo artifact."""
    dist_dir = Path("apps/dashboard/dist")
    if not dist_dir.exists():
        raise RuntimeError("apps/dashboard/dist missing; run npm run build first.")

    target_url, target_srv = _start_uvicorn(_demo_target_app(), "/api/ping")
    tmp_dir = Path(tempfile.mkdtemp(prefix="rx_demo_"))
    vid_tmp = tmp_dir / "video"
    vid_tmp.mkdir(parents=True, exist_ok=True)
    db_file = tmp_dir / "demo.db"

    cfg = Settings(
        _env_file=None,
        app_env="test",
        llm_provider="mock",
        database_url=f"sqlite+aiosqlite:///{db_file.as_posix()}",
        database_sync_url=f"sqlite:///{db_file.as_posix()}",
        generated_projects_dir=tmp_dir / "gen",
        artifacts_dir=tmp_dir / "art",
    )
    db_mgr = DatabaseManager(cfg.database_url)
    await db_mgr.create_schema()
    api_app = create_app(cfg, db_manager=db_mgr)
    api_app.mount("/", StaticFiles(directory=str(dist_dir), html=True), name="dashboard")
    dash_url, dash_srv = _start_uvicorn(api_app, "/health/ready")

    out_video = Path("docs/assets/reversex_v11_demo.webm")
    out_video.parent.mkdir(parents=True, exist_ok=True)

    try:
        async with async_playwright() as p:
            browser = await p.chromium.launch(headless=True)
            context = await browser.new_context(
                viewport={"width": 1280, "height": 720},
                record_video_dir=str(vid_tmp),
                record_video_size={"width": 1280, "height": 720},
            )
            page = await context.new_page()
            await page.goto(dash_url, wait_until="networkidle")
            await page.wait_for_timeout(1200)

            # Create authorized project and launch reconstruction job via UI
            await page.get_by_placeholder("CartCore Benchmark").fill("DemoVault Commerce")
            await page.get_by_placeholder("http://127.0.0.1:9001").fill(target_url)
            await page.wait_for_timeout(600)
            await page.locator("form button[type='submit']").first.click()
            await page.wait_for_timeout(1500)

            run_btn = page.get_by_role("button", name="Run").first
            if await run_btn.count() > 0:
                await run_btn.click()

            # Wait up to 45s for reconstruction job completion in UI
            deadline = time.monotonic() + 45.0
            while time.monotonic() < deadline:
                txt = await page.locator("body").inner_text()
                if "COMPLETED" in txt:
                    break
                refresh_btn = page.get_by_role("button", name="Refresh")
                if await refresh_btn.count() > 0:
                    await refresh_btn.click()
                await page.wait_for_timeout(1500)

            # Tour every workspace tab with pause windows for clear video visibility
            for tab_name in (
                "Live Reverse Eng.",
                "SCARE Intelligence",
                "Reconstruction",
                "Verification",
                "Export & Evidence",
            ):
                btn = page.get_by_role("button", name=tab_name).first
                if await btn.count() > 0:
                    await btn.click()
                    await page.wait_for_timeout(1800)

            video_handle = page.video
            await context.close()
            await browser.close()
            if video_handle is not None:
                recorded_path = Path(await video_handle.path())
                shutil.copyfile(recorded_path, out_video)
    finally:
        dash_srv.should_exit = True
        target_srv.should_exit = True
        await db_mgr.dispose()

    return out_video


if __name__ == "__main__":
    dest = asyncio.run(record_demo())
    print(f"DEMO_VIDEO_SAVED: {dest} ({dest.stat().st_size} bytes)")
