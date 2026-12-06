# Deployment, Scaling, and Operations Guide — REVERSE-X

## 1. Local Development Deployment

### Prerequisites
- Python 3.12+ (recommended via `uv`)
- Node.js 20+ and npm
- Playwright Chromium browser binaries (`playwright install chromium`)
- Optional: Ollama for local LLM inference, or OpenAI/Anthropic/Google API keys

### Setup & Run
```powershell
uv venv --python 3.12 .venv
.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"
playwright install chromium
Copy-Item .env.example .env
alembic upgrade head
uvicorn apps.api.main:app --reload --host 127.0.0.1 --port 8000
```
In a second terminal:
```powershell
cd apps/dashboard
npm install
npm run dev
```

---

## 2. Containerized / Production Deployment

Use `docker-compose.yml` for PostgreSQL 16 + API + Dashboard:
```bash
docker compose up --build -d
```

### Production Hardening Checklist
1. **Database:** Use PostgreSQL 16 (`postgresql+asyncpg://...` and `postgresql+psycopg://...`). Run `alembic upgrade head` in a release job before starting API workers.
2. **LLM Configuration:**
   - Local Ollama: `LLM_PROVIDER=ollama`, `LLM_MODEL=qwen2.5-coder:14b`, `OLLAMA_BASE_URL=http://ollama:11434`. Recommended hardware: 16 GB+ VRAM GPU (or 32 GB unified RAM) for 14B quantized coding models.
   - External Providers: `LLM_PROVIDER=openai` (or `anthropic` / `google`) with credentials stored in secret manager / environment variables, never committed to `.env` or source control.
3. **Sandbox Isolation:**
   - Run generated applications inside non-privileged containers (`--read-only`, `--cap-drop=ALL`, memory/CPU cgroups, egress network disabled) and never mount host `.env` or `/var/run/docker.sock`.
4. **Telemetry & Logging:**
   - Set `LOG_FORMAT=json` and `LOG_LEVEL=INFO`.
   - `core/telemetry.py` initializes OpenTelemetry `TracerProvider` hooks for distributed span export.

---

## 3. Scaling Strategy

REVERSE-X defaults to a modular monolith (`apps/api` + in-process async tasks) to minimize operational complexity. When profiling identifies Playwright or sandbox verification bottlenecks:
1. Extract `workers/runner.py` into dedicated worker replicas polling PostgreSQL (or a Redis-backed queue when throughput requires it).
2. Store generated artifacts and `.zip` bundles in shared object storage (S3/MinIO) behind a storage adapter.
3. Bound concurrent browser contexts per worker (`max_pages`, `max_actions`, `max_experiments`) to cap RAM usage (~300–500 MB per headless Chromium context).

---

## 4. Backup & Recovery

- **PostgreSQL:** Automated daily `pg_dump` snapshots + WAL archiving; restore via `pg_restore` followed by `alembic current`.
- **Job Checkpoints:** `checkpoints` table preserves per-node workflow state so interrupted jobs can resume or transition cleanly via `PAUSED` / `FAILED` states.
- **Artifacts:** Reconstructed bundles in `generated_projects/` and `artifacts/` can always be regenerated deterministically from stored `BehavioralIR` + `EvidenceRecord` payloads.
