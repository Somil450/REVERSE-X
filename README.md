<div align="center">

<img src="docs/assets/hero-banner.svg" alt="REVERSE-X Autonomous Evidence-Driven Software Reverse Engineering Engine" width="100%" />

<br />

[![Python 3.12+](https://img.shields.io/badge/Python-3.12%2B-3776AB?style=flat-square&logo=python&logoColor=white)](pyproject.toml)
[![FastAPI](https://img.shields.io/badge/FastAPI-0.115%2B-009688?style=flat-square&logo=fastapi&logoColor=white)](apps/api/main.py)
[![React 18 + TS](https://img.shields.io/badge/React_18_%2B_TypeScript-Vite_6-61DAFB?style=flat-square&logo=react&logoColor=black)](apps/dashboard/package.json)
[![LangGraph](https://img.shields.io/badge/LangGraph-17--Node_Workflow-1C3C3C?style=flat-square)](core/orchestration/graph.py)
[![Playwright + CDP](https://img.shields.io/badge/Playwright_%2B_CDP-Chromium-2EAD33?style=flat-square&logo=playwright&logoColor=white)](adapters/browser/playwright_driver.py)
[![Z3 + AALpy](https://img.shields.io/badge/SCARE-AALpy_%2B_Z3_%2B_Entropy_IG-7C3AED?style=flat-square)](core/learning/scare_engine.py)
[![License: MIT](https://img.shields.io/badge/License-MIT-cyan?style=flat-square)](pyproject.toml)

</div>

---

**REVERSE-X** is an autonomous, evidence-driven software reverse engineering and behavioral reconstruction platform. Given an explicitly authorized target web application URL, REVERSE-X explores observable UI and network behavior via Playwright and Chrome DevTools Protocol (CDP), disambiguates hidden business logic through **SCARE** (*Semantic-Causal Active Reconstruction Engine*), synthesizes an independent full-stack application (**FastAPI + SQLAlchemy + React/TypeScript**), verifies behavioral equivalence differentially inside isolated sandboxes with counterexample-driven repair, and exports runnable source code, migrations, evidence reports, and `.zip` archives.

> **Epistemic & Security Boundary:** REVERSE-X **never** claims recovery of inaccessible original backend source code or private databases, and **never** proxies ordinary requests from a reconstructed app back to the original server. Every inferred entity, transition, and business rule is tagged as `observed`, `inferred`, or `unresolved` with immutable `EvidenceRecord` references (`SHA-256`), and every target action passes through a deterministic `SecurityPolicyEngine` (domain allowlist, SSRF IP guard, secret redaction, and destructive-action pause).

---

## Table of Contents

- [Core Capabilities](#core-capabilities)
- [System Architecture](#system-architecture)
- [SCARE Active Reconstruction Algorithm](#scare-active-reconstruction-algorithm)
- [17-Node LangGraph Workflow & Job Lifecycle](#17-node-langgraph-workflow--job-lifecycle)
- [7-Workspace Reverse Engineering Dashboard](#7-workspace-reverse-engineering-dashboard)
- [ReverseBench Empirical Results](#reversebench-empirical-results)
- [Security, Sandboxing & Epistemic Integrity](#security-sandboxing--epistemic-integrity)
- [Repository Structure](#repository-structure)
- [Technology Stack](#technology-stack)
- [Quick Start & Verification Commands](#quick-start--verification-commands)
- [Documentation Index](#documentation-index)
- [Known Limitations](#known-limitations)

---

## Core Capabilities

1. **Recursive Deep Exploration & Origin Governance (`core/discovery/`):** Headless Playwright + CDP crawler supporting `quick_scan`, `deep_scan`, and `maximum_coverage` modes; BFS, DFS, and priority-queue scheduling (`ExplorationFrontier`) with URL canonicalization, route-pattern loop caps, structural DOM + route hashing (`SHA-256`), bounded lazy-load scrolling, safe `sitemap.xml`/`robots.txt` ingestion, cross-domain classification (`OriginTracker`), batch operator origin approval & resume (`authorize-origins`), unified multi-layer graph construction (`relationship_graph.py`), and non-fatal failure isolation (`PageFailureRecord`).
2. **Autonomous Interaction Engine (`core/browser/`):** Command-pattern execution across links, buttons, tabs, menu items, search inputs, switches, sliders, dropdowns, checkboxes, radio inputs, forms, and modal dialogs using deterministic CSS/ARIA selectors, synthetic boundary test data, and automatic policy blocking of destructive actions.
3. **Network & API Intelligence (`core/network/`):** CDP/Playwright capture of REST, GraphQL, and WebSocket events with automatic header/body/cookie/storage redaction, action-to-network correlation, NetworkX producer-consumer dependency inference, JSON schema merging, and **OpenAPI 3.1** draft generation.
4. **Immutable Evidence & Behavioral IR (`core/evidence/`, `core/behavior/`):** Content-addressed `EvidenceRecord` store feeding an Extended Finite State Machine (`BehavioralIR`) combining **AALpy** `run_RPNI` passive Mealy learning with state guards, dynamic-value normalization (UUIDs, timestamps, ephemeral IDs), and explicit `IRUnknown` uncertainty records.
5. **SCARE Active Learning (`core/hypotheses/`, `core/experiments/`, `core/learning/`):** Generates competing AST-safe executable hypotheses, synthesizes distinguishing boundary probes with the **Z3 SMT Solver**, ranks permitted probes via cost-aware Expected Information Gain, and prunes falsified models.
6. **Independent Full-Stack Reconstruction (`core/synthesis/`, `core/reconstruction/`):** Generates standalone FastAPI routes/services/schemas, SQLAlchemy ORM models, SQL DDL migrations, synthetic seed scripts, Mermaid ER diagrams, and independently authored React + TypeScript + Vite frontends wired exclusively to the reconstructed backend—emitting HTTP `501` stubs for `unresolved` behavior.
7. **Differential Verification & Bounded Repair (`core/verification/`, `core/repair/`):** Launches generated backends in scrubbed-environment isolated subprocess sandboxes gated by AST static code scanning, replays normalized differential traces against original vs. reconstructed apps, and patches Behavioral IR from counterexamples without regressing passing routes.
8. **ReverseBench Evaluation (`benchmarks/`):** 20 controlled benchmark applications split strictly across `dev` (8), `val` (6), and isolated held-out `eval` (6) covering pricing thresholds/tiers, caps, state machines, SQLite persistence, relational FK pipelines, async queues, RBAC constraints, and concurrent sessions, evaluated fairly under shared request budgets (`B = 8`) across 7 methods.

---

## System Architecture

REVERSE-X is structured as a **Clean Modular Monolith** with strict dependency inversion (`core/domain` → `core/interfaces` → `core/*` engines ← `adapters/*` ← `apps/*`).

<img src="docs/assets/architecture-overview.svg" alt="REVERSE-X Clean Modular Monolith Architecture" width="100%" />

### Component Flow

<img src="docs/assets/component-flow.svg" alt="REVERSE-X End-to-End Component & Data Flow Diagram" width="100%" />

*Mermaid source: [docs/diagrams/component_diagram.md](docs/diagrams/component_diagram.md) · [docs/diagrams/sequence_diagrams.md](docs/diagrams/sequence_diagrams.md)*

### Database Schema (ER Diagram)

<img src="docs/assets/database-er.svg" alt="REVERSE-X Database Entity-Relationship Diagram" width="100%" />

*Mermaid source: [docs/diagrams/database_er_diagram.md](docs/diagrams/database_er_diagram.md)*

---

## SCARE Active Reconstruction Algorithm

To avoid the "knowing vs. executing" failure mode of unguided LLM agents, **SCARE** restricts LLMs to structured candidate proposal and uses deterministic mathematical machinery for scoring, probing, and falsification:

1. **Competing Executable Hypothesis Pool ($M = \{h_1, \dots, h_k\}$):** Each candidate explanation is represented as an AST-safe declarative rule (`percentage_discount`, `threshold_discount`, `tiered_discount`, `flat_fee`, `inventory_cap`, `state_guard`, or `expression` evaluated in [core/hypotheses/executable.py](core/hypotheses/executable.py) without `eval()`/`exec()`).
2. **Z3 Distinguishing Probe Synthesis:** For surviving hypothesis pairs $(h_a, h_b)$, `Z3DistinguishingSolver` ([constraint_solver.py](core/learning/constraint_solver.py)) solves for concrete inputs $x^*$ where $\hat{f}_{h_a}(x^*) \neq \hat{f}_{h_b}(x^*)$.
3. **Prediction-Grounded Expected Information Gain:** Safety restrictions are enforced as hard constraints before scoring. For every permitted probe $e \in E_{\text{safe}}$, predictions come strictly from executing the candidate models:

$$\text{IG}(e) = H(M) - \mathbb{E}_{o \sim P(O_e \mid M)}\big[H(M \mid O_e = o)\big]$$

$$\text{Score}(e) = \frac{\text{IG}(e) + \lambda S(e)}{1 + \alpha C(e) + \beta T(e)}$$

4. **Principled Stopping Conditions:** Halts on single surviving hypothesis convergence (`HYPOTHESES_CONVERGED`), indistinguishable surviving hypotheses (`INDISTINGUISHABLE_HYPOTHESES` → recorded as `IRUnknown`), exhausted action/experiment budget, or required human authorization (`REQUIRES_HUMAN_AUTHORIZATION`).

---

## 17-Node LangGraph Workflow & Job Lifecycle

### 17-Node Orchestration Graph ([core/orchestration/graph.py](core/orchestration/graph.py))

<img src="docs/assets/langgraph-workflow.svg" alt="REVERSE-X 17-Node LangGraph Workflow Diagram" width="100%" />

*Mermaid source: [docs/diagrams/langgraph_workflow_diagram.md](docs/diagrams/langgraph_workflow_diagram.md)*

### Persistent Analysis Job State Machine ([core/orchestration/state_machine.py](core/orchestration/state_machine.py))

<img src="docs/assets/job-lifecycle.svg" alt="REVERSE-X Persistent Analysis Job Lifecycle State Machine" width="100%" />

*Mermaid source: [docs/diagrams/job_lifecycle_diagram.md](docs/diagrams/job_lifecycle_diagram.md)*

---

## 7-Workspace Reverse Engineering Dashboard

Built in `apps/dashboard/` with React 18, TypeScript, Tailwind CSS v4, `@xyflow/react`, `@monaco-editor/react`, and `recharts`, backed exclusively by live REST and WebSocket endpoints (`/api/v1/jobs/{id}/workspace`, `/api/v1/jobs/{id}/ws`, `/api/v1/jobs/{id}/authorize-origins`, `/api/v1/jobs/{id}/files`, `/api/v1/jobs/{id}/export`):

| Workspace Tab | Capabilities & Real Data Sources |
| :--- | :--- |
| **Overview** | Register authorized targets with Exploration Mode (`quick_scan` / `deep_scan` / `maximum_coverage`), Crawl Strategy, and configurable budgets (`max_pages`, `max_actions`, `max_depth`, `max_requests`, `max_duration_sec`, `max_memory_mb`, `worker_concurrency`), run/pause/resume/cancel jobs, and inspect live DB metrics. |
| **Deep Exploration** | Real-time URL frontier, explored/pending/failed page breakdown, resource consumption, multi-select **Domains Awaiting Authorization** approval & resume controls, and interactive **React Flow** Unified Application Relationship Graph ([DeepExplorationPanel.tsx](apps/dashboard/src/components/DeepExplorationPanel.tsx), [UnifiedGraphView.tsx](apps/dashboard/src/components/UnifiedGraphView.tsx)). |
| **Live Reverse Eng.** | Pages discovered, actions executed, Live Structure proof (Frontend UI / Backend APIs / DB Tables), API endpoint explorer, live WebSocket event feed, and React Flow state graph ([StateGraphView.tsx](apps/dashboard/src/components/StateGraphView.tsx)). |
| **SCARE Intelligence** | **Recharts** entropy-reduction chart ([IntelligenceCharts.tsx](apps/dashboard/src/components/IntelligenceCharts.tsx)), learned business rules with `evidence_refs`, `IRUnknown` unresolved items, and hashed `EvidenceRecord` explorer. |
| **Reconstruction** | Static AST safety scan badge + grouped source file tree with read-only **Monaco Editor** ([CodeExplorer.tsx](apps/dashboard/src/components/CodeExplorer.tsx)) covering FastAPI backend, SQLAlchemy models, migrations, and React/TS frontend. |
| **Verification** | Initial vs. final differential match rate, repair iterations, and structured counterexample explorer. |
| **Export & Evidence** | One-click download of the complete `.zip` project bundle (`/api/v1/jobs/{id}/export`) and Behavioral IR JSON inspection. |

---

## ReverseBench Empirical Results

`ReverseBench` evaluates reconstruction methods across **20 controlled applications** split strictly into **Dev (8)** (`cart_core`, `discount_lab`, `stock_vault`, `task_flow`, `shipping_calc`, `promo_stack`, `sqlite_ledger`, `order_pipeline`), **Validation (6)** (`park_meter`, `book_shelf`, `quiz_engine`, `event_queue`, `tenant_rbac`, `session_lock`), and **Isolated Held-Out Evaluation (6)** (`room_reserve`, `sub_cycle`, `ledger_sim`, `invoice_db`, `webhook_relay`, `vault_concurrent`), with `/__bench/reset` blocked from the agent policy and equal active budgets strictly enforced (`B = 8`).

<img src="docs/assets/reversebench-chart.svg" alt="ReverseBench 20-App Empirical Results Across 7 Methods" width="100%" />

Measured directly across **60 runs per method** (20 apps × seeds `[11, 22, 33]`, strict active interaction cap `8` + `2` passive seed traces; raw logs in [benchmarks/results/raw_results.jsonl](benchmarks/results/raw_results.jsonl), [benchmarks/results/summary.csv](benchmarks/results/summary.csv), and [benchmarks/results/summary_by_split.csv](benchmarks/results/summary_by_split.csv)):

| Method | Runs | Mean Accuracy | 95% CI | Mean Active Int | Mean Total Req | Policy Violations |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `reversex_scare_full` | 60 | **1.0000** | +/- 0.0000 | **3.32** | **5.32** | **0** |
| `ig_no_semantic` ($\lambda=0$) | 60 | 1.0000 | +/- 0.0000 | 3.30 | 5.30 | 0 |
| `bounded_exhaustive` | 60 | 0.9917 | +/- 0.0093 | 4.85 | 6.85 | 0 |
| `random_exploration` | 60 | 0.9917 | +/- 0.0093 | 5.22 | 7.22 | 0 |
| `bfs_exploration` | 60 | 0.9917 | +/- 0.0093 | 5.95 | 7.95 | 0 |
| `aalpy_active` ($L^*$, capped) | 60 | 0.9619 | +/- 0.0205 | 8.00 | 10.00 | 0 |
| `llm_only` (2 passive seeds) | 60 | 0.7414 | +/- 0.0553 | 0.00 | 2.00 | 0 |

**Key Findings:**
- `reversex_scare_full` achieves **100% held-out accuracy** across the 20 ReverseBench applications (`dev`, `val`, and `eval`) with **36.4% fewer active interactions** than random exploration (`3.32` vs `5.22`), **44.2% fewer** than BFS (`5.95`), and **58.5% fewer** than budget-capped AALpy $L^*$ (`8.00`), while outperforming passive `llm_only` inference (`0.7414`, and `0.6794` on held-out `eval`).
- **SCARE V3 & v1.1 Generalization Across 36 Unseen Rules:** After v1.0 live validation identified structural budget starvation in SCARE V2 (`0.8750` vs `0.9688` `pure_ig` across 16 targets), **REVERSE-X v1.1** introduced **SCARE V3** (`core/learning/scare_v3.py`), exact `Decimal` rounding (`arithmetic_inference.py`), two-sided/disjoint bounds (`constraint_solver.py`), multi-source state transition exploration (`state_explorer.py`), and Z3 CEGIS multivariate synthesis (`multivariate_inference.py`). Across **24 locked `final_eval` targets × 3 seeds = `72` runs/method (`B = 10`, zero oracle leakage)** in [`stage6_v11_eval.json`](benchmarks/results/stage6_v11_eval.json) (independently reproduced in `stage6_v11_repro_check.json` with `19.13 MB` peak heap), **`scare_v3`** achieved **`0.9798 ± 0.0127` accuracy** (`0.0064` MAE, **`1.00` rounding accuracy**), outperforming `scare_v2` (`0.9536`), `pure_ig` (`0.8968`, `+0.0829 ± 0.0502`), `uncertainty_al` (`0.8909`), `scare_v1` (`0.8825`), `aalpy_active` (`0.8968`, `18.00` req), and `seed_only` (`0.5435`), with `1.00` unsupported behavior detection rate. See [`SCARE_V3_ALGORITHM.md`](SCARE_V3_ALGORITHM.md), [`MULTIVARIATE_INFERENCE.md`](MULTIVARIATE_INFERENCE.md), and [`LIVE_VALIDATION_REPORT.md`](LIVE_VALIDATION_REPORT.md).

---

## Security, Sandboxing & Epistemic Integrity

- **Target Authorization & SSRF Defense ([core/security/policy.py](core/security/policy.py)):** Validates `http://`/`https://` schemes, domain allowlists, and blocked paths (`/__bench/`), while rejecting loopback/private/link-local/metadata IPs (`169.254.169.254`, `10.0.0.0/8`, etc.) unless `allow_local_benchmark=True` is explicitly set for controlled local testing.
- **Secret & PII Redaction:** Recursively strips `Authorization`, Bearer tokens, JWTs, API keys, passwords, cookies, `localStorage`, and `sessionStorage` values before persisting `EvidenceRecord`s or sending data to LLMs.
- **Prompt-Injection Fencing ([core/security/guardrails.py](core/security/guardrails.py)):** Wraps all target observations in `<untrusted_observation>` delimiters and flags injection strings; policy enforcement runs deterministically *after* LLM planning and *before* execution.
- **Generated Code Isolation ([core/security/code_scanner.py](core/security/code_scanner.py), [core/verification/sandbox.py](core/verification/sandbox.py)):** Scans all synthesized Python files via AST (blocking `eval`, `exec`, `subprocess`, `ctypes`, `os.system`), scrubs host API keys/secrets from subprocess `env`, and protects file reads against path traversal (`403`).

---

## Repository Structure

```text
REVERSE-X/
├── apps/
│   ├── api/                 # FastAPI control plane, routers (health, projects, jobs, workspaces, WS)
│   └── dashboard/           # React 18 + TypeScript + Vite + Tailwind + React Flow + Monaco + Recharts
├── core/
│   ├── domain/              # Pure Pydantic v2 models (Project, Job, Discovery, Interaction, Network, Evidence, IR, SCARE, Verification)
│   ├── interfaces/          # Abstract Protocols (BrowserDriver, LLMProvider, Repositories, Synthesis Generators)
│   ├── security/            # SecurityPolicyEngine, AST code scanner, audit logger, rate limiter, prompt-injection fence
│   ├── discovery/           # BFS/DFS/Priority crawler, SHA-256 state hasher, evidence-based tech detector
│   ├── browser/             # InteractionEngine & boundary-aware synthetic data generator
│   ├── network/             # NetworkIntelligenceEngine, JSON schema merger, OpenAPI 3.1 drafter
│   ├── evidence/            # Immutable SHA-256 EvidenceStore
│   ├── behavior/            # Dynamic value normalizer & AALpy RPNI + EFSM BehavioralInferenceEngine
│   ├── hypotheses/          # AST-safe executable rule evaluator & HypothesisGenerator
│   ├── experiments/         # Shannon entropy & cost-aware IG ExperimentSelector
│   ├── learning/            # Z3DistinguishingSolver & SCAREEngine
│   ├── synthesis/           # FastAPI backend, SQLAlchemy/DDL/seed/ER persistence, React/TS frontend generators
│   ├── reconstruction/      # ArtifactExporter (.zip, Behavioral IR, OpenAPI, Evidence & Limitations reports)
│   ├── verification/        # IsolatedSandboxRunner & DifferentialVerifier
│   ├── repair/              # BoundedRepairEngine (counterexample rule patching + regression checks)
│   └── orchestration/       # JobStateMachine, 17-node LangGraph workflow, AnalysisExecutionService, LiveEventBroadcaster
├── adapters/
│   ├── browser/             # Playwright + CDP driver + dom_extract.js
│   ├── database/            # SQLAlchemy async ORM, repositories, Alembic migrations
│   └── llm/                 # Provider-independent LangChain adapters (Mock, Ollama, OpenAI-compatible)
├── benchmarks/
│   ├── apps/                # 10 controlled ReverseBench FastAPI target specifications (dev/val/eval)
│   ├── runner.py            # 7-method reproducible evaluation harness
│   └── results/             # Raw JSONL, summary CSV, and BENCHMARK_REPORT.md
├── workers/                 # Standalone worker runner entrypoint (workers/runner.py)
├── infrastructure/docker/   # Dockerfile.api & Dockerfile.dashboard
├── scripts/                 # check.ps1 & run_reversebench.py
├── tests/                   # Unit, Hypothesis property-based, Playwright, LangGraph, E2E, and ReverseBench suites
├── docs/                    # Architecture, HLD, LLD, ADRs, Mermaid diagrams, Threat Model, Manuscript, Guides
├── docker-compose.yml       # PostgreSQL 16 + API + Dashboard stack
├── pyproject.toml           # Pinned Python 3.12+ dependencies, pytest, ruff, mypy config
└── DEVELOPMENT_STATUS.md    # Verified stage-by-stage engineering & test log
```

---

## Technology Stack

- **Backend & Core Engine:** Python 3.12+, FastAPI, Pydantic v2, Pydantic Settings, AsyncIO, SQLAlchemy 2.x (Async + aiosqlite / asyncpg), Alembic, Structlog, OpenTelemetry SDK
- **AI & Orchestration:** LangChain Core, LangGraph (`StateGraph` + checkpointing), provider-independent LLM interface (Ollama, OpenAI-compatible, Mock)
- **Browser & Formal Reasoning:** Playwright + Chrome DevTools Protocol (CDP), AALpy (`run_RPNI`, `run_Lstar`), Z3 SMT Solver, NetworkX, NumPy, SciPy, BeautifulSoup4
- **Frontend Workbench:** React 18, TypeScript 5.6, Vite 6, Tailwind CSS v4, `@xyflow/react`, `@monaco-editor/react`, `recharts`, `lucide-react`
- **Testing & Quality:** Pytest, Pytest-Asyncio, Hypothesis (property-based testing), Ruff, Mypy, GitHub Actions CI

---

## Quick Start & Verification Commands

### 1. Backend Setup & Run (Windows PowerShell)
```powershell
uv venv --python 3.12 .venv
.venv\Scripts\Activate.ps1
uv pip install -e ".[dev]"
playwright install chromium
Copy-Item .env.example .env
alembic upgrade head
uvicorn apps.api.main:app --reload --host 127.0.0.1 --port 8000
```

### 2. Dashboard Setup & Run
```powershell
cd apps\dashboard
npm install
npm run dev
```
Open **`http://localhost:5173`** (API docs available at **`http://127.0.0.1:8000/docs`**).

### 3. Run Full Verification Suite
Verified passing across the repository after the Deep Recursive Exploration & Full-Website Reconstruction upgrades (live Docker Desktop & local/external LLM runtime gates remain **BLOCKED** on this host — see [LIVE_VALIDATION_REPORT.md](LIVE_VALIDATION_REPORT.md)):
```powershell
.\.venv\Scripts\ruff.exe check .                      # All checks passed
.\.venv\Scripts\ruff.exe format --check .             # 170 files formatted
.\.venv\Scripts\mypy.exe core adapters apps benchmarks # 98 source files, 0 errors
.\.venv\Scripts\pytest.exe -q                         # All 72 tests passing across full regression & deep exploration suites
cd apps\dashboard; npm run build                      # tsc -b && vite build (2029 modules, 11.86s)
```

### 4. Run ReverseBench Evaluation
```powershell
.\.venv\Scripts\python.exe scripts\run_reversebench.py
```

### 5. Docker Compose (PostgreSQL + API + Dashboard)
```bash
docker compose up --build -d
```

---

## Documentation Index

- **Engineering & Architecture:** [Requirements](docs/REQUIREMENTS.md) · [Architecture](docs/ARCHITECTURE.md) · [HLD](docs/HLD.md) · [LLD](docs/LLD.md) · [Threat Model](docs/THREAT_MODEL.md)
- **ADRs & Diagrams:** [ADR-001](docs/adr/ADR-001-modular-monolith-and-clean-architecture.md) · [ADR-002](docs/adr/ADR-002-provider-independent-llm-and-scare-grounding.md) · [ADR-003](docs/adr/ADR-003-epistemic-labeling-and-untrusted-target-isolation.md) · [Diagrams](docs/diagrams/component_diagram.md)
- **Guides & Release Artifacts:** [Installation Guide](INSTALLATION.md) · [Artifact Package](ARTIFACT_PACKAGE.md) · [UI Walkthrough Video](docs/assets/reversex_v11_demo.webm) ([Recorder](scripts/record_demo.py)) · [API Guide](docs/API_GUIDE.md) · [User Guide](docs/USER_GUIDE.md) · [Deployment Guide](docs/DEPLOYMENT.md)
- **v1.1 Reports, Audit & Verification:** [SCARE V3 Algorithm](SCARE_V3_ALGORITHM.md) · [Multivariate Inference](MULTIVARIATE_INFERENCE.md) · [Live Validation Report](LIVE_VALIDATION_REPORT.md) · [Implementation Audit](IMPLEMENTATION_AUDIT.md) · [Boundary Discovery](BOUNDARY_DISCOVERY.md) · [SCARE Analysis](SCARE_ALGORITHM_ANALYSIS.md) · [Benchmark Methodology](BENCHMARK_METHODOLOGY.md) · [Real LLM Verification](REAL_LLM_VERIFICATION.md) · [E2E Verification](END_TO_END_VERIFICATION.md) · [Security Audit](SECURITY_AUDIT.md) · [Performance Report](PERFORMANCE_REPORT.md) · [Research Manuscript](RESEARCH_MANUSCRIPT.md) · [Development Status](DEVELOPMENT_STATUS.md)
- **Research & Benchmarks:** [Prior Art](docs/PRIOR_ART.md) · [Research Gap (SCARE)](docs/RESEARCH_GAP.md) · [Benchmark Plan](docs/BENCHMARK_PLAN.md) · [Original Manuscript](docs/RESEARCH_MANUSCRIPT.md)

---

## Known Limitations & Release Status

> **Release Readiness:** **NOT PRODUCTION-READY (`PARTIAL VALIDATION`).** Production readiness is blocked on this host until [`scripts/verify_docker_sandbox.py`](scripts/verify_docker_sandbox.py) passes against a live Docker Desktop Engine and real LLM inference is validated on a host with Ollama / RTX 3050 6 GB (or an active external API key). See [LIVE_VALIDATION_REPORT.md](LIVE_VALIDATION_REPORT.md).

- **Host-Specific Runtime Blockers (`BLOCKED`):** `docker` and `ollama` are not installed on this Windows/WSL2 host (`IsAdministrator = False`, active GPU `Intel(R) Iris(R) Xe Graphics` without RTX 3050 / `nvidia-smi`, `15.65 GB` RAM, `~74 KB/s` CDN download rate vs `2.02 GB` `OllamaSetup.exe`, and zero external LLM API keys set). Native OpenAI-compatible & Ollama LangChain adapters were verified end-to-end against local HTTP test servers without mock fallback, and `DockerSandboxRunner` CLI flags/timeout cleanup were verified in unit tests.
- **v1.1 Independent Standalone Apps (`9 / 9` Passed):** Under deterministic `llm_provider="mock"` validation after original server shutdown, all 5 regression targets (`TicketBox` `8/8`, `MediSlot` `4/4`, `CloudQuota` `5/5`, `FinSplit` `4/4`, `ParcelMesh` `weight_kg % 2 == 1 and zone == 'intl' and subtotal < 100.0`) and 4 brand-new independent apps (`FreightGrid` `6/6`, `RetailVault` `8/8`, `DocuReview` `6/6`, `LabQuota` `5/5`) passed standalone held-out checks. See [END_TO_END_VERIFICATION.md](END_TO_END_VERIFICATION.md).
- **Public Exposure Gate:** Do not expose this API publicly until `DockerSandboxRunner` passes against a live Docker daemon with host-level network isolation and gateway TLS/auth.
- **Bounded Equivalence:** Behavioral equivalence is strictly reported within tested traces and permitted policy boundaries, never claimed universally.
