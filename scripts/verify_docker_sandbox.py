"""Stage 5 Docker isolation verification script (executes live checks if daemon present)."""

import json
import os
import tempfile
from pathlib import Path
from typing import Any

from core.verification.sandbox import DockerSandboxRunner


def verify_docker_isolation(output_path: Path) -> dict[str, Any]:
    """Run real Docker container isolation checks or fail closed when Docker is absent."""
    runner = DockerSandboxRunner(
        memory_limit="256m", cpu_limit="0.5", pids_limit=64, exec_timeout_sec=3.0
    )
    os.environ.setdefault("REVERSEX_DUMMY_SECRET_CHECK", "do_not_expose_in_container")

    if not runner.is_available():
        res = {
            "status": "BLOCKED_NO_DOCKER_DAEMON",
            "docker_cli_present": False,
            "public_deployment_allowed": False,
            "reason": "docker binary/daemon is not installed on this host environment",
            "hardened_flags_configured": runner.build_run_command(
                backend_dir=Path("."), port=8001, name="rx_probe"
            ),
        }
        output_path.parent.mkdir(parents=True, exist_ok=True)
        output_path.write_text(json.dumps(res, indent=2), encoding="utf-8")
        print(f"  [{res['status']}] {res['reason']}")
        return res

    checks: list[dict[str, Any]] = []
    with tempfile.TemporaryDirectory(prefix="rx_docker_check_") as td:
        bdir = Path(td)
        (bdir / "main.py").write_text("app = None\n", encoding="utf-8")

        try:
            runner.verify_available_or_raise()
        except Exception as exc:
            res = {
                "status": "BLOCKED_DOCKER_DAEMON_UNREACHABLE",
                "docker_cli_present": True,
                "public_deployment_allowed": False,
                "reason": str(exc),
            }
            output_path.parent.mkdir(parents=True, exist_ok=True)
            output_path.write_text(json.dumps(res, indent=2), encoding="utf-8")
            print(f"  [{res['status']}] {res['reason']}")
            return res

        # 1) Non-root & Capabilities check
        c1 = runner.run_isolated_command(
            backend_dir=bdir,
            name="rx_chk_uid_cap",
            command=[
                "python",
                "-c",
                "import os; status=open('/proc/self/status').read(); "
                "cap=[l for l in status.splitlines() if l.startswith('CapEff:')][0]; "
                "print(os.getuid(), cap)",
            ],
        )
        checks.append({"check": "non_root_and_cap_drop", **c1})

        # 2) Read-only filesystem check
        c2 = runner.run_isolated_command(
            backend_dir=bdir,
            name="rx_chk_ro_fs",
            command=[
                "python",
                "-c",
                "open('/app/write_test.txt', 'w').write('bad')",
            ],
        )
        checks.append({"check": "readonly_filesystem", "blocked": c2["returncode"] != 0, **c2})

        # 3) Network isolation check
        c3 = runner.run_isolated_command(
            backend_dir=bdir,
            name="rx_chk_net_none",
            command=[
                "python",
                "-c",
                "import socket; s=socket.create_connection(('1.1.1.1', 80), timeout=1)",
            ],
        )
        checks.append({"check": "network_disabled", "blocked": c3["returncode"] != 0, **c3})

        # 4) Host credentials check
        c4 = runner.run_isolated_command(
            backend_dir=bdir,
            name="rx_chk_secrets",
            command=[
                "python",
                "-c",
                "import os; print('REVERSEX_DUMMY_SECRET_CHECK' in os.environ)",
            ],
        )
        checks.append({"check": "host_secrets_hidden", "hidden": "False" in c4["stdout"], **c4})

        # 5) Execution time limit & container cleanup check
        c5 = runner.run_isolated_command(
            backend_dir=bdir,
            name="rx_chk_timeout",
            command=["python", "-c", "import time; time.sleep(20)"],
            timeout_sec=1.5,
        )
        checks.append({"check": "execution_timeout_cleanup", **c5})

    all_ok = all(
        [
            checks[0]["returncode"] == 0
            and "65534" in checks[0]["stdout"]
            and "0000000000000000" in checks[0]["stdout"],
            checks[1]["blocked"],
            checks[2]["blocked"],
            checks[3]["hidden"],
            checks[4]["timed_out"],
        ]
    )
    payload = {
        "status": "PASSED" if all_ok else "FAILED",
        "public_deployment_allowed": all_ok,
        "checks": checks,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(payload, indent=2), encoding="utf-8")
    return payload


if __name__ == "__main__":
    verify_docker_isolation(Path("benchmarks/results/docker_isolation_verification.json"))
