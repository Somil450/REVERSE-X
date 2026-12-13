"""Live isolated preview launcher for reconstructed full-stack projects."""

import asyncio
import contextlib
import os
import shutil
import subprocess
import sys
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

import httpx

from core.exceptions import PolicyViolationError
from core.logging import get_logger
from core.security.code_scanner import scan_directory
from core.verification.sandbox import IsolatedSandboxRunner, _free_port

logger = get_logger(__name__)

_NODE_ENV_KEYS = (
    "PATH",
    "COMSPEC",
    "PATHEXT",
    "SYSTEMROOT",
    "WINDIR",
    "TEMP",
    "TMP",
    "USERPROFILE",
    "APPDATA",
    "LOCALAPPDATA",
    "ProgramFiles",
    "ProgramFiles(x86)",
)


@dataclass
class PreviewSession:
    """Tracks live backend and Vite frontend preview processes for one reconstructed job."""

    job_id: str
    project_dir: Path
    status: str = "stopped"
    backend_port: int | None = None
    frontend_port: int | None = None
    backend_url: str | None = None
    docs_url: str | None = None
    frontend_url: str | None = None
    error: str | None = None
    backend_proc: subprocess.Popen[bytes] | None = None
    frontend_proc: subprocess.Popen[bytes] | None = None
    architecture_map: list[dict[str, Any]] = field(default_factory=list)
    entities_count: int = 0
    endpoints_count: int = 0
    routes_count: int = 0

    def to_dict(self) -> dict[str, Any]:
        return {
            "job_id": self.job_id,
            "status": self.status,
            "backend_url": self.backend_url,
            "docs_url": self.docs_url,
            "frontend_url": self.frontend_url,
            "error": self.error,
            "entities_count": self.entities_count,
            "endpoints_count": self.endpoints_count,
            "routes_count": self.routes_count,
            "architecture_map": self.architecture_map,
        }


def _terminate_proc(proc: subprocess.Popen[bytes] | None) -> None:
    if proc is None or proc.poll() is not None:
        return
    try:
        if sys.platform == "win32":
            # Kill full process tree on Windows so npm -> node/vite child exits too
            subprocess.run(
                ["taskkill", "/PID", str(proc.pid), "/T", "/F"],
                capture_output=True,
                check=False,
                timeout=5,
            )
        else:
            proc.terminate()
            proc.wait(timeout=3)
    except Exception:
        with contextlib.suppress(Exception):
            proc.kill()


def _build_architecture_map(
    *,
    project_dir: Path,
    frontend_url: str | None,
    backend_url: str | None,
    docs_url: str | None,
) -> list[dict[str, Any]]:
    def existing(rel_paths: list[str]) -> list[str]:
        return [p for p in rel_paths if (project_dir / p).is_file()]

    return [
        {
            "layer": "Frontend UI & Multi-Page Shell",
            "description": (
                "Renders discovered routes, extracted visual theme, interactive controls, "
                "and CRUD EntityExplorer wired to the reconstructed API."
            ),
            "files": existing(
                [
                    "frontend/src/App.tsx",
                    "frontend/src/data/blueprint.ts",
                    "frontend/src/components/EntityExplorer.tsx",
                    "frontend/src/api/client.ts",
                    "frontend/src/styles/theme.css",
                ]
            ),
            "live_url": frontend_url,
        },
        {
            "layer": "Backend API & Inferred Business Logic",
            "description": (
                "Serves reconstructed REST/CRUD routes, Pydantic validation schemas, "
                "and SCARE-inferred business rules/guards."
            ),
            "files": existing(
                [
                    "backend/main.py",
                    "backend/routes.py",
                    "backend/services.py",
                    "backend/schemas.py",
                    "backend/evidence_map.json",
                ]
            ),
            "live_url": docs_url or backend_url,
        },
        {
            "layer": "SQLite Persistence & Synthetic Seed Data",
            "description": (
                "Stores inferred entity tables via SQLAlchemy ORM, initial SQL migrations, "
                "and pre-populated synthetic records."
            ),
            "files": existing(
                [
                    "backend/models.py",
                    "backend/database.py",
                    "backend/seed.py",
                    "backend/migrations/001_initial.sql",
                    "backend/er_diagram.md",
                ]
            ),
            "live_url": None,
        },
    ]


class ReconstructedPreviewManager:
    """Safely starts, monitors, and stops live previews of reconstructed applications."""

    def __init__(self) -> None:
        self._sessions: dict[str, PreviewSession] = {}

    def get_status(self, job_id: str) -> dict[str, Any]:
        sess = self._sessions.get(job_id)
        if sess is None:
            return {
                "job_id": job_id,
                "status": "stopped",
                "backend_url": None,
                "docs_url": None,
                "frontend_url": None,
                "error": None,
                "entities_count": 0,
                "endpoints_count": 0,
                "routes_count": 0,
                "architecture_map": [],
            }
        # Refresh dead process check honestly
        if sess.status in {"running", "backend_only"}:
            if sess.backend_proc is not None and sess.backend_proc.poll() is not None:
                sess.status = "failed"
                sess.error = "Reconstructed backend exited unexpectedly"
            elif (
                sess.status == "running"
                and sess.frontend_proc is not None
                and sess.frontend_proc.poll() is not None
            ):
                sess.status = "backend_only"
                sess.frontend_url = None
                sess.error = "Frontend preview server stopped; backend remains active"
        return sess.to_dict()

    def stop(self, job_id: str) -> dict[str, Any]:
        sess = self._sessions.pop(job_id, None)
        if sess is not None:
            _terminate_proc(sess.frontend_proc)
            _terminate_proc(sess.backend_proc)
        return self.get_status(job_id)

    def stop_all(self) -> None:
        for jid in list(self._sessions.keys()):
            self.stop(jid)

    async def start(
        self,
        *,
        job_id: str,
        project_dir: Path,
        entities_count: int = 0,
        endpoints_count: int = 0,
        routes_count: int = 0,
    ) -> dict[str, Any]:
        project_dir = project_dir.resolve()
        backend_dir = project_dir / "backend"
        frontend_dir = project_dir / "frontend"
        scan = scan_directory(backend_dir)
        if not scan.passed:
            raise PolicyViolationError(
                "Generated backend failed static AST safety scan before preview launch",
                details={"violations": scan.violations},
            )

        # Clean up any prior preview for this job
        self.stop(job_id)

        backend_port = _free_port()
        db_file = (backend_dir / "sandbox_preview.db").resolve()
        env_be = IsolatedSandboxRunner.build_scrubbed_env(db_path=db_file)

        # Seed synthetic records safely so UI EntityExplorer displays sample rows
        seed_script = backend_dir / "seed.py"
        if seed_script.is_file():
            try:
                seed_proc = await asyncio.create_subprocess_exec(
                    sys.executable,
                    "-c",
                    "from seed import seed_synthetic_data; seed_synthetic_data()",
                    cwd=str(backend_dir),
                    env=env_be,
                    stdout=asyncio.subprocess.PIPE,
                    stderr=asyncio.subprocess.PIPE,
                )
                await asyncio.wait_for(seed_proc.communicate(), timeout=15.0)
            except Exception as exc:
                logger.warning("preview_seed_skipped", job_id=job_id, error=str(exc))

        be_log = (backend_dir / "preview_backend.log").open("wb")
        backend_proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(backend_port),
                "--log-level",
                "warning",
            ],
            cwd=str(backend_dir),
            env=env_be,
            stdout=be_log,
            stderr=subprocess.STDOUT,
        )
        be_log.close()

        backend_url = f"http://127.0.0.1:{backend_port}"
        docs_url = f"{backend_url}/docs"
        sess = PreviewSession(
            job_id=job_id,
            project_dir=project_dir,
            status="starting",
            backend_port=backend_port,
            backend_url=backend_url,
            docs_url=docs_url,
            backend_proc=backend_proc,
            entities_count=entities_count,
            endpoints_count=endpoints_count,
            routes_count=routes_count,
        )
        self._sessions[job_id] = sess

        # Wait for reconstructed backend /health == 200
        be_healthy = False
        async with httpx.AsyncClient(timeout=1.5, follow_redirects=False) as client:
            for _ in range(50):
                if backend_proc.poll() is not None:
                    break
                try:
                    r = await client.get(f"{backend_url}/health")
                    if r.status_code == 200:
                        be_healthy = True
                        break
                except httpx.HTTPError:
                    await asyncio.sleep(0.2)

        if not be_healthy:
            err_log = (backend_dir / "preview_backend.log").read_text(
                encoding="utf-8", errors="ignore"
            )
            self.stop(job_id)
            raise RuntimeError(f"Reconstructed backend failed to start: {err_log[:400]}")

        # Start reconstructed Vite React frontend if npm is available
        frontend_url: str | None = None
        frontend_error: str | None = None
        npm_bin = shutil.which("npm.cmd") or shutil.which("npm")
        if npm_bin and (frontend_dir / "package.json").is_file():
            node_env = {k: os.environ[k] for k in _NODE_ENV_KEYS if k in os.environ}
            node_env["VITE_BACKEND_URL"] = backend_url

            if not (frontend_dir / "node_modules").exists():
                try:
                    inst_proc = await asyncio.create_subprocess_exec(
                        npm_bin,
                        "install",
                        "--prefer-offline",
                        "--no-audit",
                        "--no-fund",
                        cwd=str(frontend_dir),
                        env=node_env,
                        stdout=asyncio.subprocess.PIPE,
                        stderr=asyncio.subprocess.PIPE,
                    )
                    _, stderr_b = await asyncio.wait_for(inst_proc.communicate(), timeout=120.0)
                    if inst_proc.returncode != 0:
                        frontend_error = stderr_b.decode("utf-8", errors="ignore")[:300]
                except Exception as exc:
                    frontend_error = f"Frontend dependency install failed: {exc}"

            if frontend_error is None:
                fe_port = _free_port()
                fe_log = (frontend_dir / "preview_frontend.log").open("wb")
                fe_proc = subprocess.Popen(
                    [
                        npm_bin,
                        "run",
                        "dev",
                        "--",
                        "--host",
                        "127.0.0.1",
                        "--port",
                        str(fe_port),
                        "--strictPort",
                    ],
                    cwd=str(frontend_dir),
                    env=node_env,
                    stdout=fe_log,
                    stderr=subprocess.STDOUT,
                )
                fe_log.close()
                sess.frontend_proc = fe_proc
                sess.frontend_port = fe_port
                cand_fe = f"http://127.0.0.1:{fe_port}"

                fe_healthy = False
                async with httpx.AsyncClient(timeout=1.5, follow_redirects=False) as client:
                    for _ in range(70):
                        if fe_proc.poll() is not None:
                            break
                        try:
                            r = await client.get(cand_fe)
                            if r.status_code < 500:
                                fe_healthy = True
                                break
                        except httpx.HTTPError:
                            await asyncio.sleep(0.25)

                if fe_healthy:
                    frontend_url = cand_fe
                else:
                    frontend_error = (frontend_dir / "preview_frontend.log").read_text(
                        encoding="utf-8", errors="ignore"
                    )[:300] or "Vite preview did not respond in time"
                    _terminate_proc(fe_proc)
                    sess.frontend_proc = None
        else:
            frontend_error = "npm binary unavailable; serving reconstructed FastAPI backend only"

        sess.frontend_url = frontend_url
        sess.error = frontend_error
        sess.status = "running" if frontend_url else "backend_only"
        sess.architecture_map = _build_architecture_map(
            project_dir=project_dir,
            frontend_url=frontend_url,
            backend_url=backend_url,
            docs_url=docs_url,
        )
        return sess.to_dict()
