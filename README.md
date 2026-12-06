# REVERSE-X

**Autonomous Evidence-Driven Software Reverse Engineering and Reconstruction Engine**

REVERSE-X investigates authorized web applications without access to original source code, learns evidence-backed behavioral models (**SCARE**), synthesizes standalone full-stack applications (FastAPI + SQLAlchemy + React/TypeScript), verifies behavioral equivalence differentially in isolated sandboxes, and exports runnable code, migrations, tests, and evidence reports.

> **Epistemic & Ethical Boundary:** REVERSE-X never claims recovery of inaccessible original backend source code. It strictly separates **observed** behavior, **inferred** logic, and **unresolved** functionality, and operates solely within explicit user-authorized domain and action boundaries.

## Quick Start (Local Development)

### 1. Python Backend Environment
```powershell
uv venv --python 3.12 .venv
.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"
alembic upgrade head
uvicorn apps.api.main:app --reload --host 127.0.0.1 --port 8000
```

### 2. Frontend Dashboard (`apps/dashboard`)
```powershell
cd apps/dashboard
npm install
npm run dev
```

### 3. Verify & Run Tests
```powershell
pytest
ruff check .
mypy core adapters apps
```

## Architecture & Documentation
- [Requirements](docs/REQUIREMENTS.md)
- [Architecture](docs/ARCHITECTURE.md)
- [High-Level Design](docs/HLD.md)
- [Low-Level Design](docs/LLD.md)
- [API Reference](docs/API_GUIDE.md)
- [User & Developer Guide](docs/USER_GUIDE.md)
- [Deployment & Operations Guide](docs/DEPLOYMENT.md)
- [Prior Art](docs/PRIOR_ART.md) & [Research Gap (SCARE)](docs/RESEARCH_GAP.md)
- [Research Manuscript & ReverseBench Results](docs/RESEARCH_MANUSCRIPT.md)
- [Threat Model](docs/THREAT_MODEL.md)
- [Benchmark Plan (ReverseBench)](docs/BENCHMARK_PLAN.md)
- [Development Status](DEVELOPMENT_STATUS.md)
