"""Isolated sandbox runner for generated applications with scrubbed environment and limits."""

import asyncio
import os
import socket
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path

import httpx

from core.exceptions import PolicyViolationError
from core.security.code_scanner import scan_directory

_SAFE_ENV_KEYS = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PYTHONHOME")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


class IsolatedSandboxRunner:
    """Runs synthesized FastAPI backends in isolated subprocesses with scrubbed host env."""

    def __init__(self, *, startup_timeout_sec: float = 10.0) -> None:
        self._startup_timeout = startup_timeout_sec

    @staticmethod
    def build_scrubbed_env(*, db_path: Path) -> dict[str, str]:
        """Construct a minimal environment stripping all host API keys and secrets."""
        env: dict[str, str] = {}
        for key in _SAFE_ENV_KEYS:
            if key in os.environ:
                env[key] = os.environ[key]
        env["DATABASE_URL"] = f"sqlite:///{db_path.as_posix()}"
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        env["PYTHONNOUSERSITE"] = "1"
        return env

    @asynccontextmanager
    async def run_backend(self, backend_dir: Path) -> AsyncIterator[str]:
        """Scan generated Python code, launch uvicorn in isolation, yield URL, and tear down."""
        scan = scan_directory(backend_dir)
        if not scan.passed:
            raise PolicyViolationError(
                "Generated backend failed static AST safety scan before sandbox launch",
                details={"violations": scan.violations},
            )

        port = _free_port()
        db_file = backend_dir / "sandbox_isolated.db"
        if db_file.exists():
            db_file.unlink()
        env = self.build_scrubbed_env(db_path=db_file)

        log_file = backend_dir / "sandbox.log"
        log_fh = log_file.open("wb")
        proc = subprocess.Popen(
            [
                sys.executable,
                "-m",
                "uvicorn",
                "main:app",
                "--host",
                "127.0.0.1",
                "--port",
                str(port),
                "--log-level",
                "warning",
            ],
            cwd=str(backend_dir),
            env=env,
            stdout=log_fh,
            stderr=subprocess.STDOUT,
        )
        base_url = f"http://127.0.0.1:{port}"
        try:
            async with httpx.AsyncClient(timeout=2.0) as client:
                deadline = asyncio.get_running_loop().time() + self._startup_timeout
                healthy = False
                while asyncio.get_running_loop().time() < deadline:
                    if proc.poll() is not None:
                        log_fh.flush()
                        stderr = log_file.read_text(encoding="utf-8", errors="ignore")
                        raise RuntimeError(f"Sandbox backend exited prematurely: {stderr[:400]}")
                    try:
                        resp = await client.get(f"{base_url}/health")
                        if resp.status_code == 200:
                            healthy = True
                            break
                    except httpx.HTTPError:
                        await asyncio.sleep(0.15)
                if not healthy:
                    raise TimeoutError("Sandbox backend did not become healthy in time")
            yield base_url
        finally:
            proc.terminate()
            try:
                proc.wait(timeout=4)
            except subprocess.TimeoutExpired:
                proc.kill()
                proc.wait(timeout=2)
            log_fh.close()
