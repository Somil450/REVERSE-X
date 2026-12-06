# API Reference Guide — REVERSE-X Control Plane

Base URL (local): `http://127.0.0.1:8000`
Interactive OpenAPI docs: `http://127.0.0.1:8000/docs`

## Health & Telemetry
- `GET /health` — Liveness probe (`status`, `app_name`, `environment`).
- `GET /health/ready` — Readiness probe executing `SELECT 1` against the database (`503` if unreachable).
- `GET /api/v1/system/metrics` — Actual project count, job count, and per-status breakdown.

## Projects (`/api/v1/projects`)
- `POST /api/v1/projects` — Register an authorized target URL and `ScopePolicy` (`allowed_domains`, `allowed_methods`, `blocked_path_patterns`, `allow_local_benchmark`, `require_approval_for_destructive`, budgets).
- `GET /api/v1/projects` — List projects (`limit`, `offset`).
- `GET /api/v1/projects/{project_id}` — Fetch single project.
- `PATCH /api/v1/projects/{project_id}` — Update metadata or scope policy.
- `DELETE /api/v1/projects/{project_id}` — Delete project and cascade jobs.

## Analysis Jobs (`/api/v1/jobs`)
- `POST /api/v1/jobs` — Create job (`project_id`, `auto_start`).
- `GET /api/v1/jobs` — List jobs (optional `?project_id=...`).
- `GET /api/v1/jobs/{job_id}` — Fetch job status, current node, and counters.
- `POST /api/v1/jobs/{job_id}/run` — Schedule full autonomous pipeline execution asynchronously.
- `POST /api/v1/jobs/{job_id}/transition` — Trigger validated state machine transition (`CREATED → VALIDATING → EXPLORING → LEARNING → RECONSTRUCTING → VERIFYING → COMPLETED`, plus `PAUSED`, `NEEDS_REVIEW`, `FAILED`, `CANCELLED`).
- `POST /api/v1/jobs/{job_id}/pause` | `/resume` | `/cancel` — Lifecycle controls.
- `GET /api/v1/jobs/{job_id}/events` — Persistent audit trail of job state transitions.

## Workspaces, Files & Export
- `GET /api/v1/jobs/{job_id}/workspace` — Discovery pages/controls, action trace, network report, Behavioral IR, SCARE results, verification & repair summary, evidence records, audit logs, and generated file list.
- `GET /api/v1/jobs/{job_id}/files?path=<relpath>` — Read generated source file (strictly confined inside `generated_projects/<project_id>/`; traversal returns `403`).
- `GET /api/v1/jobs/{job_id}/export` — Download `.zip` archive of the standalone reconstructed project.
- `WS /api/v1/jobs/{job_id}/ws` — Real-time WebSocket stream of lifecycle transitions and network observations.
