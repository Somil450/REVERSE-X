# Requirements Specification — REVERSE-X

## 1. Purpose & Scope

REVERSE-X is an autonomous, evidence-driven software reverse engineering and behavioral reconstruction platform. Given an authorized target web application URL (or authorized API specification), it explores observable UI/network behavior, infers an evidence-backed Behavioral Intermediate Representation (Behavioral IR), synthesizes an independent full-stack application (FastAPI backend + SQLAlchemy persistence + React/TypeScript frontend), verifies equivalence differentially against the controlled original target, and exports a runnable standalone artifact bundle.

### 1.1 Supported Application Types (Current Scope)
- Static and multi-page server-rendered websites.
- Dynamic Single-Page Applications (React, Vue, Angular, vanilla JS).
- RESTful JSON APIs and GraphQL endpoints observed in-browser or via authorized OpenAPI specs.
- WebSocket event streams where observable in-session.
- Authenticated workflows using **explicitly authorized** test credentials/sessions.
- Stateful business-logic applications (e-commerce carts, discount/pricing engines, inventory/booking systems, task/workflow dashboards, banking simulators with synthetic accounts).

### 1.2 Explicitly Unsupported Scope
- Unauthorized targets, production scraping without explicit authorization, or anti-bot/CAPTCHA bypass.
- Authentication/authorization bypass, hidden-endpoint brute forcing, or exploitation.
- Recovery of inaccessible original backend source code or private production databases.
- Hardware reverse engineering, PCB analysis, embedded firmware, or physical device probing.
- Android/desktop/compiled binary analysis in the initial release (supported only via extensible future adapter interfaces).

---

## 2. Functional Requirements

| ID | Category | Requirement | Stage |
| :--- | :--- | :--- | :--- |
| **FR-01** | Project & Job Mgmt | Create/list/update/delete analysis projects and manage analysis jobs through persistent lifecycle states (`CREATED` → `VALIDATING` → `EXPLORING` → `LEARNING` → `RECONSTRUCTING` → `VERIFYING` → `COMPLETED`, plus `FAILED`, `PAUSED`, `CANCELLED`, `NEEDS_REVIEW`). | 1 |
| **FR-02** | Target Discovery | Autonomously discover pages, links, buttons, switches, sliders, forms, dropdowns, modals, client-side routes, accessibility trees, computed styles, and framework signatures without hardcoded selectors. | 2 |
| **FR-03** | Autonomous Interaction | Interact safely with supported UI controls using deterministic accessibility/DOM selectors and synthetic test data, capturing before/after state snapshots and reproducible action traces. | 3 |
| **FR-04** | Network & API Intelligence | Capture HTTP requests/responses, GraphQL ops, and WebSocket events via Playwright/CDP; redact credentials/PII; correlate UI actions to API calls; generate endpoint inventories, dependency graphs, and draft OpenAPI specs clearly separating observed vs. inferred items. | 4 |
| **FR-05** | Evidence & Behavioral IR | Persist typed immutable evidence records and construct an Extended Finite State Machine Behavioral IR representing states, transitions, guards, preconditions/postconditions, validation rules, persistence, and `unresolved` gaps. | 5 |
| **FR-06** | SCARE Active Learning | Generate competing executable hypotheses, score candidate experiments via cost-aware expected information gain (`IG`), falsify/refine hypotheses from observations, and enforce principled stopping conditions. | 6 |
| **FR-07** | LangGraph Orchestration | Orchestrate the 17-node discovery/learning/synthesis/verification/repair workflow using typed state, checkpoint persistence, retries, budget enforcement, cancellation, and human-in-the-loop pause/approval. | 7 |
| **FR-08** | Backend Synthesis | Synthesize a standalone FastAPI backend (routes, schemas, services, validation, error handling, state transitions) from Behavioral IR with machine-readable evidence mappings and explicit `unresolved` markers. | 8 |
| **FR-09** | Persistence Synthesis | Infer relational entities, keys, constraints, and relationships from observed stateful workflows; generate SQLAlchemy models, Alembic migrations, ER diagrams, and synthetic seed data. | 9 |
| **FR-10** | Frontend Synthesis | Reconstruct independent React + TypeScript UI components, routes, forms, state management, and API clients wired to the reconstructed backend. | 10 |
| **FR-11** | Differential Verification & Repair | Execute equivalent traces against controlled original and reconstructed apps with dynamic-field normalization; produce structured counterexamples and run a bounded repair loop with regression verification. | 11 |
| **FR-12** | Product Dashboard | Provide live Reverse Engineering, Intelligence, Reconstruction, Verification, and Export workspaces powered by real backend APIs/WebSockets and React Flow / Monaco visualizations. | 12 |
| **FR-13** | Security & Sandboxing | Enforce domain allowlists, endpoint/action policies, SSRF protection, prompt-injection isolation, secret redaction, audit logging, and isolated execution limits for generated code. | 13 |
| **FR-14** | ReverseBench Evaluation | Provide $\ge 10$ controlled benchmark apps with hidden backends, reset hooks, held-out traces, and reproducible comparisons across 7 baselines/ablations. | 14 |
| **FR-15** | Artifact Export & Deployment | Export complete runnable source code, migrations, tests, Docker configs, Behavioral IR, evidence reports, and documented limitations. | 12, 15 |

---

## 3. Non-Functional Requirements

- **NFR-01 Epistemic Integrity:** Never present inferred behavior as observed original code; never fabricate evidence, metrics, or test outcomes; distinguish `observed`, `inferred`, and `unresolved`.
- **NFR-02 Safety & Isolation:** Zero unauthorized requests outside explicit domain/action policy boundaries. Target web content and HTTP payloads are treated strictly as untrusted data, never executable agent instructions.
- **NFR-03 Determinism & Reproducibility:** All evidence records are timestamped and hash-indexed; benchmark runs support fixed random seeds and deterministic replay of action traces.
- **NFR-04 Provider Independence:** LLM integration abstracts behind LangChain/provider interfaces supporting local Ollama models and external providers, with prompt versioning and token/cost accounting. Deterministic algorithms are preferred wherever LLMs are unnecessary.
- **NFR-05 Observability:** Structured JSON logs, job-level audit trails, OpenTelemetry tracing hooks, and token/budget telemetry across every workflow stage.
- **NFR-06 Testability & Clean Boundaries:** Modular monolith architecture with strict interface boundaries (`core/interfaces`), Pydantic v2 validation at every boundary, unit + integration + property-based (Hypothesis) + Playwright tests.
- **NFR-07 Resource & Budget Bounds:** Hard limits on exploration depth, action count, HTTP requests, LLM tokens, repair iterations, and sandbox execution timeouts.

---

## 4. Behavioral Equivalence Metrics

Equivalence is always reported **within tested conditions and bounded trace suites**, never claimed universally:
1. **Held-Out Trace Pass Rate:** Fraction of independent evaluation action/API traces where normalized reconstructed responses and UI states match the original target.
2. **State Transition Accuracy:** Precision/recall of inferred transitions and guard preconditions on ground-truth EFSM models.
3. **Business Rule Exactness:** Fraction of ground-truth domain rules (e.g., pricing tiers, stock bounds, status transitions) matched without counterexamples.
4. **API Schema & Status Concordance:** Exact HTTP status code match + structural/type/value match after dynamic-field normalization (`uuid`, `timestamp`, `request_id`).
5. **Sample Efficiency:** Number of target interactions and wall-clock time needed to reach 80% / 90% / 95% equivalence.
6. **Build & Standalone Success Rate:** Percentage of reconstructed projects that compile, pass migrations, start independently with original target offline, and pass smoke tests.
7. **Epistemic Calibration:** Accuracy of `unresolved` flagging when a rule is genuinely under-determined by permitted observations.
