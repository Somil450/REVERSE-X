# End-to-End Verification Report (Stage F)

This report documents the independent end-to-end reconstruction test in [`tests/integration/test_e2e_unseen_reconstruction.py`](file:///c:/Users/anand/REVERSE-X/tests/integration/test_e2e_unseen_reconstruction.py), verifying autonomous discovery through standalone post-shutdown execution.

## 1. Unseen Target Application Under Test

- **Target Name:** Apex Freight Portal (`_create_unseen_freight_app`)
- **Authoring Isolation:** Authored strictly inside the verification fixture with zero references, imports, or templates in `core/`, `adapters/`, `apps/`, or `benchmarks/`.
- **Architecture:** Live Uvicorn HTTP server serving HTML/JS frontend (`/` with `<input>` + `<button>` fetch to `/api/freight/quote`, plus `/policy` navigation route) and FastAPI JSON REST routes (`GET /api/freight/ping`, `POST /api/freight/quote`).
- **Hidden Backend Logic:** Orders with `subtotal >= 65.0` receive a `16%` (`0.16`) volume discount; orders `< 65.0` receive `0.0`.
- **Information Provided to REVERSE-X:** Only `target_url` (`http://127.0.0.1:<ephemeral_port>`) and `ScopePolicy` (`allowed_domains=["127.0.0.1"]`, `allow_local_benchmark=True`, `max_pages=5`, `max_actions=6`, `max_experiments=8`, `max_repair_iterations=2`).

## 2. Observed Execution Telemetry

Recorded from pytest execution of `test_stage_f_unseen_e2e_reconstruction_and_shutdown_independence`:

| Pipeline Metric | Observed Result |
| :--- | :--- |
| **Final Job Status** | `COMPLETED` |
| **LangGraph Nodes Executed** | `33` nodes across durable execution trace |
| **Pages Crawled (Playwright)** | `2` (`/`, `/policy`) |
| **Endpoints Discovered** | `["/api/freight/quote"]` via live browser network capture |
| **LLM Calls / Token Usage** | `2` OpenAI-compatible HTTP calls (`180` tokens consumed) |
| **SCARE Active Probes** | `3` interactions (entropy reduced `4.1699` $\to$ `0.0` bits, including Z3 probe `subtotal=75.0`) |
| **Learned Business Rule** | `threshold_discount({'min_spend': 61.0, 'rate': 0.16})` |
| **Differential Verification** | `5 / 5` traces passed (`match_rate = 1.0`, zero repair retries required) |
| **AST Static Code Scan** | Passed (`scan_directory(backend_dir).passed == True`) |

### Note on Black-Box Epistemic Fidelity
Because black-box probing observed `0.0` discount at `subtotal = 60.0` and `16%` discount at `subtotal = 75.0` (without sampling `62..64`), REVERSE-X inferred `min_spend = 61.0` (`INFERRED`) rather than fabricating exact knowledge of `65.0`. This demonstrates principled boundary uncertainty reporting (`EVIDENCE_REPORT.md` / `LIMITATIONS.md`).

## 3. Exported Standalone Artifacts Verified

The downloaded ZIP archive from `GET /api/v1/jobs/{job_id}/export` contained:
- `backend/main.py`, `backend/routes.py`, `backend/services.py`, `backend/models.py`, `backend/database.py`, `backend/er_diagram.md`
- `frontend/src/App.tsx`, `frontend/package.json`
- `behavioral_ir.json`, `openapi.json`, `docker-compose.yml`, `EVIDENCE_REPORT.md`, `LIMITATIONS.md`, `README.md`

## 4. Original Shutdown & Standalone Execution Check

1. **Original Target Shutdown:** `server.should_exit = True` + thread join; subsequent `httpx.get("http://127.0.0.1:<port>/api/freight/ping")` failed with `httpx.HTTPError`, confirming zero request forwarding to the original server is possible.
2. **Standalone Sandbox Boot:** Exported `backend/` launched cleanly via `IsolatedSandboxRunner().run_backend(backend_dir)`:
   - `GET /health` $\to$ `200 OK`
   - `POST /api/freight/quote` with `{"subtotal": 20.0}` $\to$ `discount=0.0`, `total=20.0`
   - `POST /api/freight/quote` with `{"subtotal": 120.0}` $\to$ `discount=19.2`, `total=100.8`, `eligible=True`
