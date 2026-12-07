# System Architecture — REVERSE-X

## 1. Architectural Style

REVERSE-X is structured as a **Clean Modular Monolith** with strict dependency inversion:

- **`core/domain`** defines pure Pydantic v2 domain models (`Project`, `AnalysisJob`, `EvidenceRecord`, `BehavioralIR`, `Hypothesis`, `Experiment`, `Counterexample`, `VerificationReport`) with zero framework or infrastructure coupling.
- **`core/interfaces`** defines abstract `Protocol` / ABC ports for LLM providers, browser drivers, repositories, storage, and sandbox runners.
- **Domain engines (`core/*`)** implement discovery, interaction, network correlation, evidence indexing, behavioral inference, SCARE active learning, LangGraph orchestration, synthesis, verification, repair, and security policies.
- **`adapters/*`** implement concrete integrations (SQLAlchemy/PostgreSQL/SQLite, Playwright/CDP, LangChain/Ollama/OpenAI/Anthropic/Gemini, local/container sandbox, artifact filesystem storage).
- **`apps/api` & `apps/dashboard`** expose the FastAPI REST/WebSocket control plane and the React/TypeScript Reverse Engineering Workbench.

This avoids premature microservices overhead while keeping horizontal extraction points clean (queue-backed browser/sandbox workers can be split out once profiling justifies it).

---

## 2. System Boundaries & Data Flow

```text
[User / Researcher]
       │  (1) Target URL + Scope Policy + Auth Test Fixture
       ▼
[Dashboard (React/TS)] ◄──WebSocket/REST──► [API Service (FastAPI)]
                                                   │
                                            [Security Policy Engine]
                                                   │
                                     [LangGraph Orchestration Engine]
                                       │           │            │
         ┌─────────────────────────────┘           │            └──────────────────────────┐
         ▼                                         ▼                                       ▼
[Discovery & Browser Engine]             [SCARE Learning Engine]              [Synthesis & Repair Engine]
  (Playwright + CDP)                      - Hypothesis Pool                    - Backend (FastAPI)
  - DOM / A11y Tree                       - IG Experiment Selector             - DB (SQLAlchemy/Alembic)
  - Action Execution                      - Z3 Constraint Solver               - Frontend (React/TS)
  - Network & WS Capture                  - AALpy / EFSM Learner                       │
         │                                         │                                   ▼
         ▼                                         ▼                         [Isolated Sandbox Runner]
[Untrusted Target Boundary]               [Evidence & Behavioral IR Store]             │
  (Controlled Web App / API)              (SQLite / PostgreSQL + Artifacts)            ▼
                                                                             [Differential Verifier]
                                                                              (Original vs. Sandbox)
```

---

## 3. Evidence Format & Traceability

Every observation and inference produces an immutable, content-addressed `EvidenceRecord`:

```json
{
  "evidence_id": "ev_01J...",
  "job_id": "job_01J...",
  "kind": "network_event | action_trace | dom_snapshot | experiment_outcome | counterexample",
  "epistemic_status": "observed | inferred | unresolved",
  "timestamp": "2026-12-06T09:15:00Z",
  "source_ref": "playwright://session-1/step-4",
  "payload_hash": "sha256:...",
  "redactions_applied": ["authorization_header", "session_cookie"],
  "data": {}
}
```

Every `BehavioralRule`, `Transition`, `EntityModel`, and synthesized code module stores `evidence_refs: list[str]` and `confidence_basis` (e.g., `"survived_12_experiments"`, `"falsified_0"`, `"unresolved_budget_exhausted"`), enabling end-to-end auditability in the dashboard and export reports.

---

## 4. Scalability, Reliability & Failure Handling

- **Job Lifecycle & Checkpointing:** Every job transitions through persistent states (`CREATED → VALIDATING → EXPLORING → LEARNING → RECONSTRUCTING → VERIFYING → COMPLETED`, with `FAILED`, `PAUSED`, `CANCELLED`, `NEEDS_REVIEW`). LangGraph state snapshots persist after each node so crashed or paused jobs can resume cleanly.
- **Budgets & Backpressure:** Each job enforces `max_pages`, `max_actions`, `max_requests`, `max_experiments`, `max_llm_tokens`, `max_repair_iterations`, and `max_wall_seconds`.
- **Retry & Timeout Policy:** Transient browser/network/LLM calls use bounded exponential backoff with jitter; non-transient policy/validation errors fail fast with diagnostic codes.
- **Cancellation:** Cooperative cancellation token checked before browser actions, LLM calls, and sandbox runs, plus emergency worker termination.
- **Generated Project Isolation:** Generated code is written strictly under `generated_projects/<project_id>/` and never imported into the `core` Python process; sandbox verification runs in isolated subprocesses/containers with restricted filesystem, memory/CPU limits, and non-privileged execution.

---

## 5. Future Extension Architecture

To support Android, desktop, and binary/bytecode targets later without altering core learning/synthesis:
- `TargetDriver` protocol abstracts `discover_surface()`, `execute_action()`, `observe_events()`, and `reset_state()`.
- `EvidenceRecord.kind` and `BehavioralIR` are target-agnostic (states, events, guards, schemas, rules).
- `BackendGenerator` and `FrontendGenerator` protocols allow plugging in Node.js, Spring Boot, or mobile generators alongside the initial FastAPI + React/TS generators.

---

## 6. REVERSE-X v1.1 Learning & Synthesis Subsystems

Within `core/learning/` and `core/synthesis/`, v1.1 adds modular specializers orchestrated by `SCAREV3Controller`:
- **`SCAREV3Controller` (`core/learning/scare_v3.py`):** 6-arm contextual EVOI controller balancing structural IG hypothesis pruning with residual boundary/state/arithmetic refinement and an `80%` pure-IG fallback.
- **`BoundaryDiscoveryEngine` (`core/learning/boundary_discovery.py`):** Adaptive binary search, Z3 interval refinement, two-sided/disjoint bounds, and uncertainty intervals (`IRBoundaryInterval`, `IRUnknown`).
- **`ArithmeticInferenceEngine` (`core/learning/arithmetic_inference.py`):** Exact `Decimal` rounding (`round_half_even`, `round_half_up`, `floor`, `ceiling`, `truncate`), configurable precision (`0..6`), greedy pairwise probe selection, and standalone `_rx_dec`/`_rx_round` synthesis.
- **`StateTransitionExplorer` (`core/learning/state_explorer.py`):** State-action coverage matrix discovering multi-source transitions (`allowed_from`) with open-world uncertainty flagging.
- **`MultivariateInferenceEngine` (`core/learning/multivariate_inference.py`):** OFAT + covering design, in-slice numeric bisection, ID3 trees, Z3 CEGIS disambiguation, and AST `_rx_eval` backend synthesis.

---

## 7. Deep Recursive Autonomous Exploration Subsystem

To trace multi-page, multi-domain, and dynamic web applications beyond shallow landing-page scans:

- **`ExplorationFrontier` (`core/discovery/frontier.py`):** Implements `priority`, `bfs`, and `dfs` scheduling backed by persistent `FrontierEntry` state, `canonicalize_url` (volatile tracking/session query stripping + SPA `#/...` route preservation), and `abstract_route_pattern` (bounded `max_per_route_pattern` caps preventing infinite pagination, calendar, and dynamic ID loops).
- **`OriginTracker` (`core/discovery/origin_classifier.py`):** Classifies every discovered host/origin as `internal_service`, `related_website`, `external_dependency`, `cdn`, `analytics_service`, or `unknown_origin`. Enforces explicit user authorization before adding unapproved domains to `ScopePolicy.allowed_domains` (`POST /api/v1/jobs/{job_id}/authorize-origins`), ensuring external links (e.g., `about.youtube`) never terminate or poison an active crawl.
- **`DiscoveryEngine` (`core/discovery/crawler.py`):** Supports `quick_scan`, `deep_scan`, and `maximum_coverage` modes under configurable `max_pages` (up to `5000`), `max_actions` (up to `20000`), `max_depth`, `max_requests`, `max_duration_sec`, `max_memory_mb`, and `worker_concurrency` budgets; parses `robots.txt`/`sitemap.xml` via `safe_http_request`; scrolls lazily loaded pages; handles HTTP `4xx`/`5xx`, timeouts, redirect blocks, and CAPTCHAs via non-fatal `PageFailureRecord` tracking; and supports checkpointed pause/resume.
- **`build_application_relationship_graph` (`core/discovery/relationship_graph.py`):** Constructs a unified graph spanning `domain`, `subdomain`, `external_dependency`, `page`, `route`, `ui_component`, `user_action`, `api_endpoint`, `request_schema`, `response_schema`, `app_state`, `state_transition`, `business_rule`, and `db_entity` nodes/edges with `epistemic_status` and `evidence_refs`.
