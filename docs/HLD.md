# High-Level Design (HLD) — REVERSE-X

## 1. Logical Component Architecture

REVERSE-X decomposes into 14 logical subsystems grouped across four architectural planes:

### 1.1 Control & Presentation Plane
1. **User Dashboard (`apps/dashboard`):** React + TypeScript + Vite + Tailwind + React Flow + Monaco Editor workbench providing live exploration monitoring, hypothesis/evidence inspection, generated code browsing, differential verification diffs, and project export.
2. **API Service (`apps/api`):** FastAPI HTTP + WebSocket server exposing project CRUD, job control, policy configuration, live event streaming, evidence queries, and artifact downloads.
3. **Job Orchestration Service (`core/orchestration`):** Manages job lifecycle transitions, persistent state checkpoints, cooperative cancellation, concurrency limits, and worker dispatch.

### 1.2 Analysis & Observation Plane
4. **Security Policy Engine (`core/security`):** Pre-execution gate enforcing target authorization, domain/IP allowlists (blocking private/metadata IPs for SSRF defense unless explicitly marked local controlled benchmark), permitted HTTP methods/UI action types, secret/PII redaction, and prompt-injection isolation.
5. **Browser Execution Workers (`core/browser`, `adapters/browser`):** Playwright + CDP drivers managing isolated browser contexts, accessibility tree extraction, DOM/style hashing, deterministic interactions, and state restoration.
6. **Discovery & Network Analysis Engines (`core/discovery`, `core/network`):** Graph-based UI discovery (BFS/DFS + priority queue + state hashing) and CDP network/WebSocket capture, action-to-API correlation, schema inference, and draft OpenAPI generation.

### 1.3 Intelligence & Reconstruction Plane
7. **Evidence Storage Engine (`core/evidence`, `adapters/database`):** Content-hashed, immutable typed evidence store with cross-referencing across states, actions, network traces, hypotheses, and counterexamples.
8. **Behavioral Inference Engine (`core/behavior`):** Constructs Extended Finite State Machines (`BehavioralIR`) combining AALpy deterministic learning, dynamic-value normalization, and data-dependent guard extraction.
9. **SCARE Hypothesis & Experiment Selection Engine (`core/hypotheses`, `core/experiments`, `core/learning`):** Generates competing executable hypotheses, scores candidate experiments via cost-aware expected information gain, solves constraints via Z3, and updates belief distributions from observations.
10. **LangGraph Workflow Engine (`core/orchestration/graph`):** 17-node stateful workflow graph coordinating discovery, learning, synthesis, verification, repair, and human-in-the-loop pauses.
11. **Program Synthesis & Reconstruction Engine (`core/synthesis`, `core/reconstruction`):** Generates standalone FastAPI backends, SQLAlchemy/Alembic persistence layers, and React/TypeScript frontends from `BehavioralIR` with evidence mappings.

### 1.4 Verification & Export Plane
12. **Verification & Repair Engine (`core/verification`, `core/repair`):** Runs isolated sandboxes, executes differential trace suites against original vs. reconstructed apps, produces normalized counterexamples, and runs bounded repair iterations.
13. **Artifact Export Service (`core/reconstruction/exporter`):** Packages runnable code, migrations, Docker files, Behavioral IR, OpenAPI specs, automated pytest/Playwright tests, and evidence/limitation reports.

---

## 2. Component Diagram

See also [docs/diagrams/component_diagram.md](diagrams/component_diagram.md).

```mermaid
flowchart TB
    User["User / Researcher"] --> Dashboard["Dashboard UI (React + TS + React Flow + Monaco)"]
    Dashboard <-->|"REST + WebSocket"| API["FastAPI Control Plane"]
    API --> Policy["Security Policy Engine"]
    API --> Orch["Job Orchestration & LangGraph Engine"]

    Orch -->|"Policy Checked"| Browser["Playwright / CDP Workers"]
    Browser --> Discovery["UI Discovery Engine"]
    Browser --> Network["Network & API Intelligence"]
    Discovery --> Evidence["Evidence Store"]
    Network --> Evidence

    Evidence --> Behavior["Behavioral Inference (AALpy + EFSM)"]
    Evidence --> SCARE["SCARE Engine (Hypotheses + IG + Z3)"]
    Behavior <--> SCARE
    SCARE --> BIR["Behavioral IR"]

    BIR --> Synth["Reconstruction Engine (FastAPI + SQLAlchemy + React)"]
    Synth --> Sandbox["Isolated Sandbox Runner"]
    Sandbox --> Verifier["Differential Verifier & Counterexample Repair"]
    Browser <-->|"Original Traces"| Verifier
    Verifier -->|"Counterexamples"| SCARE
    BIR --> Exporter["Artifact Export Service"]
    Exporter --> User
```

---

## 3. Sequence Summary (End-to-End Job)

1. **Create & Validate:** User submits target URL + scope policy -> API creates job (`CREATED`) -> Policy Engine validates allowlist/SSRF/credentials (`VALIDATING`).
2. **Discover & Interact:** Playwright discovers pages/controls (`EXPLORING`), executes safe actions, and Network Engine correlates UI actions to API calls into `EvidenceRecord`s.
3. **Learn (SCARE Loop):** Behavioral Engine builds initial EFSM -> Hypothesis Engine proposes competing executable rules -> Experiment Selector picks max cost-aware IG probe -> Browser executes probe -> Contradicted hypotheses are pruned (`LEARNING`).
4. **Reconstruct:** Synthesis Engine emits standalone SQLAlchemy models, FastAPI backend, and React/TS frontend (`RECONSTRUCTING`).
5. **Verify & Repair:** Sandbox starts reconstructed app -> Differential Verifier replays test traces against original & sandbox -> Mismatches trigger bounded counterexample repair (`VERIFYING`).
6. **Export:** Job reaches `COMPLETED` (or `NEEDS_REVIEW` if human approval/unresolved ambiguity remains) and produces the export bundle.
