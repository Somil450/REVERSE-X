"""Unified full-stack reconstruction orchestrator and artifact exporter."""

import json
import shutil
from pathlib import Path
from typing import Any

from core.domain.behavior import BehavioralIR
from core.domain.discovery import DiscoveryResult
from core.domain.network import NetworkIntelligenceReport
from core.interfaces.synthesis import BackendGenerator, FrontendGenerator
from core.security.code_scanner import scan_directory
from core.synthesis.backend_generator import FastAPIBackendGenerator
from core.synthesis.frontend_generator import ReactFrontendGenerator


class ReconstructionFactory:
    """Factory selecting backend and frontend generators by target framework name."""

    @staticmethod
    def create_backend(framework: str = "fastapi") -> BackendGenerator:
        if framework == "fastapi":
            return FastAPIBackendGenerator()
        raise ValueError(f"Unsupported backend target framework: {framework}")

    @staticmethod
    def create_frontend(framework: str = "react-typescript") -> FrontendGenerator:
        if framework == "react-typescript":
            return ReactFrontendGenerator()
        raise ValueError(f"Unsupported frontend target framework: {framework}")


class ArtifactExporter:
    """Generates standalone full-stack projects, docs, evidence reports, and zip archives."""

    def __init__(
        self,
        *,
        generated_root: Path,
        artifacts_root: Path,
        backend_framework: str = "fastapi",
        frontend_framework: str = "react-typescript",
    ) -> None:
        self._generated_root = generated_root
        self._artifacts_root = artifacts_root
        self._backend_gen = ReconstructionFactory.create_backend(backend_framework)
        self._frontend_gen = ReconstructionFactory.create_frontend(frontend_framework)

    def reconstruct_and_export(
        self,
        *,
        ir: BehavioralIR,
        discovery: DiscoveryResult,
        network_report: NetworkIntelligenceReport,
    ) -> dict[str, Any]:
        """Generate standalone backend, DB, frontend, docs, evidence report, and zip archive."""
        project_dir = self._generated_root / ir.project_id
        if project_dir.exists():
            shutil.rmtree(project_dir)
        backend_dir = project_dir / "backend"
        frontend_dir = project_dir / "frontend"

        if isinstance(self._backend_gen, FastAPIBackendGenerator):
            backend_meta = self._backend_gen.generate(
                output_dir=backend_dir,
                ir=ir,
                network_report=network_report,
                discovery=discovery,
            )
        else:
            backend_meta = self._backend_gen.generate(
                output_dir=backend_dir, ir=ir, network_report=network_report
            )
        frontend_meta = self._frontend_gen.generate(
            output_dir=frontend_dir, ir=ir, discovery=discovery, network_report=network_report
        )

        # Static AST safety scan of generated Python code
        scan = scan_directory(backend_dir)

        # Export Behavioral IR, Draft OpenAPI, Docker Compose, Evidence & Limitations Reports
        (project_dir / "behavioral_ir.json").write_text(
            ir.model_dump_json(indent=2), encoding="utf-8"
        )
        (project_dir / "openapi.json").write_text(
            json.dumps(network_report.draft_openapi, indent=2), encoding="utf-8"
        )

        docker_compose = """services:
  backend:
    image: python:3.12-slim
    working_dir: /app
    volumes:
      - ./backend:/app
    command: >
      sh -c "pip install fastapi uvicorn sqlalchemy pydantic &&
      uvicorn main:app --host 0.0.0.0 --port 8001"
    ports:
      - "8001:8001"

  frontend:
    image: node:22-alpine
    working_dir: /app
    volumes:
      - ./frontend:/app
    environment:
      VITE_BACKEND_URL: http://localhost:8001
    command: sh -c "npm install && npm run dev -- --host 0.0.0.0 --port 5174"
    ports:
      - "5174:5174"
    depends_on:
      - backend
"""
        (project_dir / "docker-compose.yml").write_text(docker_compose, encoding="utf-8")

        evidence_report = [
            f"# Evidence & Reconstruction Report — {ir.project_id}",
            "",
            f"- **Job ID:** `{ir.job_id}`",
            f"- **Original Target URL (Observed Only, Never Proxied):** `{ir.target_url}`",
            f"- **States Inferred:** {len(ir.states)}",
            f"- **Transitions Inferred:** {len(ir.transitions)}",
            f"- **Entities Synthesized:** {len(ir.entities)}",
            f"- **Business Rules Learned:** {len(ir.rules)}",
            f"- **Unresolved Items Flagged:** {len(ir.unknowns)}",
            "",
            "## Learned Rules & Evidence Traceability",
        ]
        for rule in ir.rules:
            evidence_report.append(
                f"- **{rule.name}** (`{rule.epistemic_status.value}`): {rule.description} "
                f"— Evidence: `{', '.join(rule.evidence_refs[:8])}`"
            )
        (project_dir / "EVIDENCE_REPORT.md").write_text(
            "\n".join(evidence_report) + "\n", encoding="utf-8"
        )

        limitations = [
            f"# Reconstruction Limitations — {ir.project_id}",
            "",
            "This reconstructed application operates independently from behavioral inference.",
            "Original backend source code was NOT accessed or recovered.",
            "",
            "## Unresolved / Under-Determined Functionality",
        ]
        if ir.unknowns:
            for u in ir.unknowns:
                limitations.append(f"- **{u.area}** (`{u.reason}`): {u.description}")
        else:
            limitations.append("- No unresolved ambiguities flagged within tested scope.")
        (project_dir / "LIMITATIONS.md").write_text("\n".join(limitations) + "\n", encoding="utf-8")

        readme = f"""# Reconstructed Standalone Project ({ir.project_id})

Generated autonomously by **REVERSE-X**.
Operates independently without forwarding requests to `{ir.target_url}`.

## Run Backend
```powershell
cd backend
uvicorn main:app --host 127.0.0.1 --port 8001
```

## Run Frontend
```powershell
cd frontend
npm install
npm run dev
```
"""
        (project_dir / "README.md").write_text(readme, encoding="utf-8")

        tests_dir = project_dir / "tests"
        tests_dir.mkdir(parents=True, exist_ok=True)
        test_lines = [
            '"""Generated smoke & contract tests for the reconstructed FastAPI backend."""',
            "",
            "import sys",
            "from pathlib import Path",
            "from fastapi.testclient import TestClient",
            "",
            "sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'backend'))",
            "from main import app  # noqa: E402",
            "",
            "",
            "def test_generated_health_and_routes() -> None:",
            "    with TestClient(app) as client:",
            "        h = client.get('/health')",
            "        assert h.status_code == 200",
        ]
        for ep in network_report.endpoints[:8]:
            if ep.method == "GET" and "{" not in ep.path_template:
                test_lines.append(
                    f"        assert client.get('{ep.path_template}').status_code in {{200, 404}}"
                )
        (tests_dir / "test_generated_api.py").write_text(
            "\n".join(test_lines) + "\n", encoding="utf-8"
        )

        self._artifacts_root.mkdir(parents=True, exist_ok=True)
        archive_base = self._artifacts_root / f"{ir.project_id}_{ir.job_id}"
        archive_path = shutil.make_archive(str(archive_base), "zip", root_dir=project_dir)

        return {
            "project_dir": str(project_dir),
            "archive_path": archive_path,
            "static_scan_passed": scan.passed,
            "static_scan_violations": scan.violations,
            "backend": backend_meta,
            "frontend": frontend_meta,
        }
