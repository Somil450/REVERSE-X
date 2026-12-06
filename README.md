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
- [6-Workspace Reverse Engineering Dashboard](#6-workspace-reverse-engineering-dashboard)
- [ReverseBench Empirical Results](#reversebench-empirical-results)
- [Security, Sandboxing & Epistemic Integrity](#security-sandboxing--epistemic-integrity)
- [Repository Structure](#repository-structure)
- [Technology Stack](#technology-stack)
- [Quick Start & Verification Commands](#quick-start--verification-commands)
- [Documentation Index](#documentation-index)
- [Known Limitations](#known-limitations)

---

## Core Capabilities

1. **Authorized UI & State Discovery (`core/discovery/`):** Headless Playwright + CDP crawler supporting BFS, DFS, and priority-queue scheduling (`heapq`), structural DOM/route state hashing (`SHA-256`), responsive viewport checks (`1280×800` desktop & `390×844` mobile), client-side SPA route transitions, accessibility tree extraction, and evidence-backed technology detection (React, Next.js, Vue, Angular, Tailwind CSS).
2. **Autonomous Interaction Engine (`core/browser/`):** Command-pattern execution across links, buttons, switches, sliders, dropdowns, checkboxes, forms, and modal dialogs using deterministic CSS/ARIA selectors, synthetic boundary test data, and automatic policy blocking of destructive actions.
3. **Network & API Intelligence (`core/network/`):** CDP/Playwright capture of REST, GraphQL, and WebSocket events with automatic header/body/cookie/storage redaction, action-to-network correlation, NetworkX producer-consumer dependency inference, JSON schema merging, and **OpenAPI 3.1** draft generation.
4. **Immutable Evidence & Behavioral IR (`core/evidence/`, `core/behavior/`):** Content-addressed `EvidenceRecord` store feeding an Extended Finite State Machine (`BehavioralIR`) combining **AALpy** `run_RPNI` passive Mealy learning with state guards, dynamic-value normalization (UUIDs, timestamps, ephemeral IDs), and explicit `IRUnknown` uncertainty records.
5. **SCARE Active Learning (`core/hypotheses/`, `core/experiments/`, `core/learning/`):** Generates competing AST-safe executable hypotheses, synthesizes distinguishing boundary probes with the **Z3 SMT Solver**, ranks permitted probes via cost-aware Expected Information Gain, and prunes falsified models.
6. **Independent Full-Stack Reconstruction (`core/synthesis/`, `core/reconstruction/`):** Generates standalone FastAPI routes/services/schemas, SQLAlchemy ORM models, SQL DDL migrations, synthetic seed scripts, Mermaid ER diagrams, and independently authored React + TypeScript + Vite frontends wired exclusively to the reconstructed backend—emitting HTTP `501` stubs for `unresolved` behavior.
7. **Differential Verification & Bounded Repair (`core/verification/`, `core/repair/`):** Launches generated backends in scrubbed-environment isolated subprocess sandboxes gated by AST static code scanning, replays normalized differential traces against original vs. reconstructed apps, and patches Behavioral IR from counterexamples without regressing passing routes.
8. **ReverseBench Evaluation (`benchmarks/`):** 10 controlled benchmark applications split across `dev` (4), `val` (3), and `eval` (3) with hidden backends, harness-only `/__bench/reset` hooks blocked from the agent, and reproducible evaluation across 7 baselines.

---

## System Architecture

REVERSE-X is structured as a **Clean Modular Monolith** with strict dependency inversion (`core/domain` → `core/interfaces` → `core/*` engines ← `adapters/*` ← `apps/*`).

<img src="docs/assets/architecture-overview.svg" alt="REVERSE-X Clean Modular Monolith Architecture" width="100%" />

### Component Flow (Mermaid)

```mermaid
flowchart TB
    User["User / Researcher"] --> Dashboard["Dashboard UI (React 18 + TS + React Flow + Monaco + Recharts)"]
    Dashboard <-->|"REST + WebSocket"| API["FastAPI Control Plane (apps/api)"]
    API --> Policy["Security Policy Engine (Allowlist + SSRF + Redaction)"]
    API --> Service["AnalysisExecutionService & LangGraph 17-Node Engine"]

    Service -->|"Policy Checked"| Browser["Playwright + CDP Worker"]
    Browser --> Discovery["Discovery Engine (BFS / DFS / Priority)"]
    Browser --> Interactor["Interaction Engine (Forms / Switches / Sliders)"]
    Browser --> Network["Network & API Intelligence (OpenAPI 3.1)"]

    Discovery --> Evidence["Immutable Evidence Store (SHA-256)"]
    Interactor --> Evidence
    Network --> Evidence

    Evidence --> Behavior["Behavioral Inference (AALpy RPNI + EFSM)"]
    Evidence --> SCARE["SCARE Engine (Executable Hypotheses + Z3 + IG)"]
    Behavior <--> SCARE
    SCARE --> BIR["Behavioral IR (observed / inferred / unresolved)"]

    BIR --> Synth["Reconstruction (FastAPI + SQLAlchemy + React/TS)"]
    Synth --> AST["AST Static Safety Scanner"]
    AST --> Sandbox["Isolated Sandbox Runner (Scrubbed Env)"]
    Sandbox --> Verifier["Differential Verifier & Bounded Repair"]
    Browser <-->|"Original Traces"| Verifier
    Verifier -->|"Counterexamples"| Repair["Patch Behavioral IR & Regenerate"]
    Repair --> Sandbox
    BIR --> Exporter["Artifact Export Service (.zip + Reports)"]
    Exporter --> User
```

### Database Schema (ER Diagram)

```mermaid
erDiagram
    PROJECTS ||--o{ ANALYSIS_JOBS : owns
    PROJECTS ||--o{ SCOPE_POLICIES : enforces
    ANALYSIS_JOBS ||--o{ JOB_EVENTS : logs
    ANALYSIS_JOBS ||--o{ CHECKPOINTS : saves

    PROJECTS {
        string id PK
        string name
        string target_url
        string description
        datetime created_at
        datetime updated_at
    }

    SCOPE_POLICIES {
        string id PK
        string project_id FK
        json allowed_domains
        json allowed_methods
        json blocked_path_patterns
        boolean allow_local_benchmark
        boolean require_approval_for_destructive
        int max_pages
        int max_actions
        int max_experiments
        int max_llm_tokens
        int max_repair_iterations
    }

    ANALYSIS_JOBS {
        string id PK
        string project_id FK
        string status
        string current_node
        int actions_executed
        int experiments_executed
        int llm_tokens_used
        string error_message
        string paused_from_status
        datetime created_at
        datetime updated_at
    }

    JOB_EVENTS {
        string id PK
        string job_id FK
        string from_status
        string to_status
        string event_type
        json payload
        datetime created_at
    }

    CHECKPOINTS {
        string id PK
        string job_id FK
        string node_name
        int step_index
        json state_snapshot
        datetime created_at
    }
```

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

```mermaid
flowchart TD
    N1["1. scope_validation"] -->|"valid"| N2["2. application_discovery"]
    N1 -->|"invalid"| END_FAIL["END (FAILED / CANCELLED)"]
    N2 --> N3["3. semantic_analysis"]
    N3 --> N4["4. action_planning"]
    N4 --> N5["5. policy_validation"]
    N5 -->|"approved"| N6["6. browser_execution"]
    N5 -->|"consequential"| PAUSE["END (NEEDS_REVIEW)"]
    N5 -->|"no pending action"| N8["8. behavioral_model_construction"]
    N6 --> N7["7. evidence_collection"]
    N7 -->|"more planned actions"| N4
    N7 -->|"exploration done"| N8
    N7 -->|"probe result"| N11["11. hypothesis_refinement"]
    N8 --> N9["9. hypothesis_generation"]
    N9 --> N10["10. experiment_selection"]
    N10 -->|"probe selected"| N5
    N10 -->|"converged / budget"| N12["12. code_synthesis"]
    N11 -->|"all falsified"| N9
    N11 -->|"more probes"| N10
    N11 -->|"done"| N12
    N12 --> N13["13. sandbox_execution"]
    N13 -->|"healthy"| N14["14. differential_verification"]
    N13 -->|"build failed"| N16["16. code_repair"]
    N14 -->|"counterexamples"| N15["15. counterexample_analysis"]
    N15 --> N16
    N16 --> N13
    N14 -->|"pass / budget"| N17["17. artifact_export"]
    N17 --> END_OK["END (COMPLETED)"]
```

### Persistent Analysis Job State Machine ([core/orchestration/state_machine.py](core/orchestration/state_machine.py))

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> VALIDATING
    CREATED --> CANCELLED
    VALIDATING --> EXPLORING
    VALIDATING --> NEEDS_REVIEW
    VALIDATING --> FAILED
    VALIDATING --> CANCELLED
    EXPLORING --> LEARNING
    EXPLORING --> PAUSED
    EXPLORING --> NEEDS_REVIEW
    EXPLORING --> FAILED
    EXPLORING --> CANCELLED
    LEARNING --> RECONSTRUCTING
    LEARNING --> EXPLORING
    LEARNING --> PAUSED
    LEARNING --> NEEDS_REVIEW
    LEARNING --> FAILED
    LEARNING --> CANCELLED
    RECONSTRUCTING --> VERIFYING
    RECONSTRUCTING --> PAUSED
    RECONSTRUCTING --> NEEDS_REVIEW
    RECONSTRUCTING --> FAILED
    RECONSTRUCTING --> CANCELLED
    VERIFYING --> COMPLETED
    VERIFYING --> LEARNING
    VERIFYING --> RECONSTRUCTING
    VERIFYING --> PAUSED
    VERIFYING --> NEEDS_REVIEW
    VERIFYING --> FAILED
    VERIFYING --> CANCELLED
    PAUSED --> VALIDATING
    PAUSED --> EXPLORING
    PAUSED --> LEARNING
    PAUSED --> RECONSTRUCTING
    PAUSED --> VERIFYING
    PAUSED --> CANCELLED
    NEEDS_REVIEW --> EXPLORING
    NEEDS_REVIEW --> LEARNING
    NEEDS_REVIEW --> RECONSTRUCTING
    NEEDS_REVIEW --> VERIFYING
    NEEDS_REVIEW --> COMPLETED
    NEEDS_REVIEW --> CANCELLED
```

---

## 6-Workspace Reverse Engineering Dashboard

Built in `apps/dashboard/` with React 18, TypeScript, Tailwind CSS v4, `@xyflow/react`, `@monaco-editor/react`, and `recharts`, backed exclusively by live REST and WebSocket endpoints (`/api/v1/jobs/{id}/workspace`, `/api/v1/jobs/{id}/ws`, `/api/v1/jobs/{id}/files`, `/api/v1/jobs/{id}/export`):

| Workspace Tab | Capabilities & Real Data Sources |
| :--- | :--- |
| **Overview** | Register authorized target URLs with domain/budget scope policies, trigger jobs, pause/cancel runs, and inspect live DB job/project metrics (`/api/v1/system/metrics`). |
| **Live Reverse Eng.** | Pages discovered, actions executed, API endpoint explorer, live WebSocket event feed, and interactive **React Flow** application state & transition graph ([StateGraphView.tsx](apps/dashboard/src/components/StateGraphView.tsx)). |
| **SCARE Intelligence** | **Recharts** entropy-reduction chart ([IntelligenceCharts.tsx](apps/dashboard/src/components/IntelligenceCharts.tsx)), learned business rules with `evidence_refs`, `IRUnknown` unresolved items, and hashed `EvidenceRecord` explorer. |
| **Reconstruction** | Static AST safety scan badge + generated source file tree with read-only **Monaco Editor** ([CodeExplorer.tsx](apps/dashboard/src/components/CodeExplorer.tsx)) covering FastAPI backend, SQLAlchemy models, migrations, and React/TS frontend. |
| **Verification** | Initial vs. final differential match rate, repair iterations, and structured counterexample explorer. |
| **Export & Evidence** | One-click download of the complete `.zip` project bundle (`/api/v1/jobs/{id}/export`) and Behavioral IR JSON inspection. |

---

## ReverseBench Empirical Results

`ReverseBench` evaluates reconstruction methods across **10 controlled applications** split strictly into **Dev (4)** (`cart_core`, `discount_lab`, `stock_vault`, `task_flow`), **Validation (3)** (`park_meter`, `book_shelf`, `quiz_engine`), and **Held-Out Evaluation (3)** (`room_reserve`, `sub_cycle`, `ledger_sim`), with `/__bench/reset` blocked from the agent policy.

<img src="docs/assets/reversebench-chart.svg" alt="ReverseBench Empirical Results Across 7 Methods" width="100%" />

Measured directly across **30 runs per method** (10 apps × seeds `[11, 22, 33]`, interaction budget `8`; raw logs in [benchmarks/results/raw_results.jsonl](benchmarks/results/raw_results.jsonl) and [benchmarks/results/summary.csv](benchmarks/results/summary.csv)):

| Method | Runs | Mean Accuracy | 95% CI | Mean Interactions | Mean Time (ms) | Policy Violations |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `reversex_scare_full` | 30 | **1.0000** | +/- 0.0000 | **2.00** | 67.0 | **0** |
| `ig_no_semantic` ($\lambda=0$) | 30 | 1.0000 | +/- 0.0000 | 1.90 | 56.2 | 0 |
| `random_exploration` | 30 | 1.0000 | +/- 0.0000 | 4.03 | 57.9 | 0 |
| `bounded_exhaustive` | 30 | 1.0000 | +/- 0.0000 | 4.50 | 49.1 | 0 |
| `bfs_exploration` | 30 | 1.0000 | +/- 0.0000 | 4.50 | 43.0 | 0 |
| `aalpy_active` ($L^*$ + RandomWalk) | 30 | 1.0000 | +/- 0.0000 | 118.40 | 443.4 | 0 |
| `llm_only` (single-pass guess) | 30 | 0.5298 | +/- 0.1175 | 0.00 | 33.1 | 0 |

**Key Findings:**
- `reversex_scare_full` achieves **100% held-out accuracy** with **50.4% fewer interactions** than random exploration (`2.00` vs `4.03`), **55.6% fewer** than BFS/exhaustive exploration (`4.50`), and **98.3% fewer** than $L^*$ active automata learning (`118.40`), while outperforming unverified `llm_only` guessing (`0.5298`).
- **Honest Ablation Note:** On compact pre-generated rule pools, `ig_no_semantic` (`1.90`) slightly edges `reversex_scare_full` (`2.00`) because $\lambda > 0$ occasionally favors semantically tagged probes over pure entropy splitters; semantic guidance primarily benefits open-ended candidate generation.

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
Verified passing across the entire repository:
```powershell
.\.venv\Scripts\ruff.exe check .              # All checks passed
.\.venv\Scripts\ruff.exe format --check .     # 126 files formatted
.\.venv\Scripts\mypy.exe core adapters apps benchmarks  # 87 source files, 0 errors
.\.venv\Scripts\pytest.exe -v                 # 38 passed in 35.98s
cd apps\dashboard; npm run build              # tsc -b && vite build (2026 modules)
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
- **Guides:** [API Guide](docs/API_GUIDE.md) · [User Guide](docs/USER_GUIDE.md) · [Deployment Guide](docs/DEPLOYMENT.md)
- **Research & Benchmarks:** [Prior Art](docs/PRIOR_ART.md) · [Research Gap (SCARE)](docs/RESEARCH_GAP.md) · [Benchmark Plan](docs/BENCHMARK_PLAN.md) · [Research Manuscript](docs/RESEARCH_MANUSCRIPT.md) · [Development Status](DEVELOPMENT_STATUS.md)

---

## Known Limitations

- **Host-Specific Runtime Checks:** `docker` and `ollama` are not installed on the local development host where tests were executed, so `docker compose` runtime orchestration and live Ollama model calls were validated via configuration, adapters, and isolated subprocess execution rather than live host daemons.
- **ReverseBench Scope:** The initial 10 benchmark apps focus on single-endpoint pricing, capacity/inventory bounds, and state-guard workflows; multi-table transactional joins and real-time WebSocket games are planned for the 20-app expansion outlined in [docs/BENCHMARK_PLAN.md](docs/BENCHMARK_PLAN.md).
- **Bounded Equivalence:** Behavioral equivalence is strictly reported within tested traces and permitted policy boundaries, never claimed universally.
