# REVERSE-X v1.1 — Installation & Reproduction Guide

This guide documents verified setup steps on Windows 11/PowerShell, Linux/macOS, and Docker Compose so reviewers and developers can install dependencies, configure database migrations, launch the dashboard workbench, run full test suites, and reproduce Stage 6 benchmarks cleanly.

---

## 1. Prerequisites

| Component | Required Version | Notes |
| :--- | :---: | :--- |
| **Python** | `3.12.x` (`>=3.12,<3.14`) | Pinned in [pyproject.toml](pyproject.toml); `uv` recommended for reproducible virtual environments |
| **Node.js & npm** | Node `20+`, npm `10+` | Tested with Node `v26.14.0`, npm `11.21.3` |
| **Chromium (Playwright)** | Installed via Playwright CLI | Needed for headless DOM/network capture & demo capture |
| **Docker Desktop / Engine** | Optional for container checks | **Required** before public deployment (`scripts/verify_docker_sandbox.py`) |
| **Ollama or LLM API Key** | Optional for live LLM mode | Deterministic `llm_provider="mock"` runs without external LLM connectivity |

---

## 2. Backend & Workbench Installation (Windows PowerShell)

```powershell
git clone https://github.com/Somil450/REVERSE-X.git
cd REVERSE-X

# 1. Create Python 3.12 virtual environment and install pinned dependencies
uv venv --python 3.12 .venv
.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"

# 2. Install Playwright headless Chromium browser binary
playwright install chromium

# 3. Configure environment & initialize SQLite migrations
Copy-Item .env.example .env
alembic upgrade head

# 4. Install and build React + TypeScript dashboard workbench
pushd apps\dashboard
npm install
npm run build
popd
```

### Linux / macOS Equivalent

```bash
uv venv --python 3.12 .venv
source .venv/bin/activate
uv pip install -e ".[dev]"
playwright install chromium
cp .env.example .env
alembic upgrade head
(cd apps/dashboard && npm install && npm run build)
```

---

## 3. Running REVERSE-X Locally

Start the FastAPI control plane in terminal 1:

```powershell
uvicorn apps.api.main:app --reload --host 127.0.0.1 --port 8000
```

Start the React Vite dashboard in terminal 2:

```powershell
cd apps\dashboard
npm run dev
```

Open **`http://localhost:5173`** (Swagger API schema at **`http://127.0.0.1:8000/docs`**).

---

## 4. Configuring Optional Live LLM & Docker Sandbox

> [!IMPORTANT]
> On this reference Windows validation host (`Intel Iris Xe`, `15.65 GB RAM`, non-admin user), both **Ollama** and **Docker Engine** are absent (`BLOCKED`). Do not claim live LLM or container isolation verification until tested on a host satisfying the prerequisites below.

- **Local Ollama Inference:**
  ```env
  LLM_PROVIDER=ollama
  LLM_MODEL=qwen2.5-coder:7b
  OLLAMA_BASE_URL=http://localhost:11434
  ```
- **External Provider (OpenAI / Compatible):**
  ```env
  LLM_PROVIDER=openai
  OPENAI_API_KEY=<set-via-env-never-commit>
  OPENAI_MODEL=gpt-4o-mini
  ```
- **Verify Host Readiness:**
  ```powershell
  .venv\Scripts\python.exe scripts\verify_real_llm.py
  .venv\Scripts\python.exe scripts\verify_docker_sandbox.py
  ```

---

## 5. Verification, Benchmark Reproduction & Demo Recording

```powershell
# Static formatting, linting, typing, DB schema, and test suite
.\.venv\Scripts\ruff.exe format --check .
.\.venv\Scripts\ruff.exe check .
.\.venv\Scripts\mypy.exe core adapters apps benchmarks
.\.venv\Scripts\alembic.exe upgrade head
.\.venv\Scripts\pytest.exe -v

# Reproduce Stage 6 locked 36-rule SCARE V3 evaluation
.\.venv\Scripts\python.exe scripts\run_stage6_v11_benchmark.py

# Record real Chromium walkthrough video (requires built dashboard dist/)
.\.venv\Scripts\python.exe scripts\record_demo.py
```
