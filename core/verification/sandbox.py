"""Isolated sandbox runners (Docker & scrubbed subprocess) plus safe redirect-checked HTTP."""

import asyncio
import os
import shutil
import socket
import subprocess
import sys
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from pathlib import Path
from typing import Any

import httpx

from core.exceptions import PolicyViolationError
from core.security.code_scanner import scan_directory
from core.security.policy import SecurityPolicyEngine

_SAFE_ENV_KEYS = ("PATH", "SYSTEMROOT", "WINDIR", "TEMP", "TMP", "PYTHONHOME")


def _free_port() -> int:
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as s:
        s.bind(("127.0.0.1", 0))
        return int(s.getsockname()[1])


async def safe_http_request(
    *,
    policy: SecurityPolicyEngine,
    method: str,
    url: str,
    json_body: dict[str, Any] | None = None,
    headers: dict[str, str] | None = None,
    timeout_sec: float = 5.0,
    max_redirects: int = 3,
) -> httpx.Response:
    """Execute HTTP request enforcing URL/DNS SSRF checks and re-validating redirect hops."""
    current_url = policy.validate_url(url)
    validated_method = policy.validate_http_method(method)

    async with httpx.AsyncClient(timeout=timeout_sec, follow_redirects=False) as client:
        for _ in range(max_redirects + 1):
            resp = await client.request(
                validated_method,
                current_url,
                headers=headers,
                json=json_body if validated_method != "GET" else None,
            )
            if resp.status_code in {301, 302, 303, 307, 308}:
                loc = resp.headers.get("location")
                if not loc:
                    return resp
                current_url = policy.validate_redirect(base_url=current_url, location=loc)
                if resp.status_code == 303:
                    validated_method = policy.validate_http_method("GET")
                continue
            return resp
    raise PolicyViolationError(f"Exceeded maximum safe redirect hops ({max_redirects})")


class DockerSandboxRunner:
    """Hardened Docker container runner for untrusted reconstructed code."""

    def __init__(
        self,
        *,
        image: str = "python:3.12-slim",
        memory_limit: str = "256m",
        cpu_limit: str = "0.5",
        pids_limit: int = 64,
        exec_timeout_sec: float = 15.0,
    ) -> None:
        self._image = image
        self._memory = memory_limit
        self._cpus = cpu_limit
        self._pids = pids_limit
        self._timeout = exec_timeout_sec

    @staticmethod
    def is_available() -> bool:
        return shutil.which("docker") is not None

    def build_run_command(self, *, backend_dir: Path, port: int, name: str) -> list[str]:
        """Construct hardened non-root, read-only, network-restricted Docker CLI arguments."""
        return [
            "docker",
            "run",
            "--rm",
            "--name",
            name,
            "--network",
            "none",
            "--read-only",
            "--tmpfs",
            "/tmp:rw,noexec,nosuid,size=64m",
            "--cap-drop=ALL",
            "--security-opt=no-new-privileges:true",
            "--user",
            "65534:65534",
            "--memory",
            self._memory,
            "--cpus",
            self._cpus,
            "--pids-limit",
            str(self._pids),
            "-e",
            "DATABASE_URL=sqlite:////tmp/sandbox.db",
            "-e",
            "PYTHONDONTWRITEBYTECODE=1",
            "-v",
            f"{backend_dir.resolve()}:/app:ro",
            "-w",
            "/app",
            self._image,
            "python",
            "-m",
            "uvicorn",
            "main:app",
            "--host",
            "127.0.0.1",
            "--port",
            str(port),
        ]

    def verify_available_or_raise(self) -> None:
        if not self.is_available():
            raise RuntimeError(
                "Docker daemon/CLI is not installed on this host; cannot launch container sandbox."
            )
        probe = subprocess.run(
            ["docker", "info"], capture_output=True, text=True, timeout=5.0, check=False
        )
        if probe.returncode != 0:
            raise RuntimeError(
                f"Docker daemon is not reachable: {probe.stderr.strip() or 'unavailable'}"
            )

    def stop_container(self, name: str) -> None:
        """Force-terminate and remove an isolated sandbox container."""
        if not self.is_available():
            return
        subprocess.run(["docker", "rm", "-f", name], capture_output=True, check=False)

    def run_isolated_command(
        self,
        *,
        backend_dir: Path,
        command: list[str],
        name: str,
        timeout_sec: float | None = None,
    ) -> dict[str, Any]:
        """Run a short command in hardened Docker container with timeout and forced cleanup."""
        self.verify_available_or_raise()
        scan = scan_directory(backend_dir)
        if not scan.passed:
            raise PolicyViolationError(
                "Generated backend failed static AST safety scan before container launch",
                details={"violations": scan.violations},
            )
        base_cmd = self.build_run_command(backend_dir=backend_dir, port=8001, name=name)
        prefix = base_cmd[:-7]  # strip default uvicorn command trailing args
        full_cmd = [*prefix, *command]
        eff_timeout = timeout_sec if timeout_sec is not None else self._timeout
        try:
            proc = subprocess.run(
                full_cmd, capture_output=True, text=True, timeout=eff_timeout, check=False
            )
            return {
                "returncode": proc.returncode,
                "stdout": proc.stdout,
                "stderr": proc.stderr,
                "timed_out": False,
            }
        except subprocess.TimeoutExpired as exc:
            self.stop_container(name)
            return {
                "returncode": -1,
                "stdout": (exc.stdout or b"").decode("utf-8", errors="replace")
                if isinstance(exc.stdout, bytes)
                else (exc.stdout or ""),
                "stderr": (exc.stderr or b"").decode("utf-8", errors="replace")
                if isinstance(exc.stderr, bytes)
                else (exc.stderr or ""),
                "timed_out": True,
            }
        finally:
            self.stop_container(name)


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
        env["DATABASE_URL"] = f"sqlite:///{db_path.resolve().as_posix()}"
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
            async with httpx.AsyncClient(timeout=2.0, follow_redirects=False) as client:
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
