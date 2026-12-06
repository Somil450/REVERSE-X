# Low-Level Design (LLD) — REVERSE-X

## 1. Repository Layout & Module Responsibilities

```text
reverse-x/
├── apps/
│   ├── api/                 # FastAPI app, routers, schemas, WebSocket stream, dependency wiring
│   └── dashboard/           # React + TypeScript + Vite + Tailwind + React Flow + Monaco UI
├── core/
│   ├── domain/              # Pure Pydantic v2 models (Project, Job, Evidence, BehavioralIR, SCARE)
│   ├── interfaces/          # Abstract Protocols (LLMProvider, BrowserDriver, Repositories, Sandbox)
│   ├── security/            # Target validation, allowlists, SSRF guard, redaction, prompt-injection fence
│   ├── discovery/           # BFS/DFS/priority crawler, DOM/a11y extraction, state hashing, tech detection
│   ├── browser/             # Autonomous interaction planner, synthetic data gen, action records
│   ├── network/             # CDP/Playwright capture, action-to-API correlation, schema/OpenAPI inference
│   ├── evidence/            # Immutable typed evidence store, indexing, query API
│   ├── behavior/            # Behavioral IR builder, normalization, EFSM & state learning
│   ├── hypotheses/          # Executable candidate hypothesis representation & LLM proposal parser
│   ├── learning/            # AALpy bridge, Z3 constraint solver, Bayesian/weighted belief updates
│   ├── experiments/         # Expected Information Gain & cost-aware scoring engine
│   ├── synthesis/           # Code AST/template & constrained LLM rule synthesizers
│   ├── reconstruction/      # Backend, DB/Alembic, Frontend orchestrators & Artifact Exporter
│   ├── verification/        # Differential test runner, dynamic field normalizer, equivalence scorer
│   ├── repair/              # Counterexample localizer & bounded repair loop
│   └── orchestration/       # Job state machine, LangGraph 17-node workflow, checkpointing, budgets
├── adapters/
│   ├── llm/                 # Provider-independent LangChain adapters (Ollama, OpenAI-compat, Gemini, Mock)
│   ├── database/            # SQLAlchemy async engine, ORM models, repositories, Alembic env
│   ├── browser/             # Playwright + CDP concrete driver & isolated context pool
│   └── storage/             # Local filesystem artifact & export bundle storage
├── workers/                 # Async worker runner & future queue consumer entrypoint
├── benchmarks/              # ReverseBench controlled target apps, ground-truth specs, runner & baselines
├── generated_projects/      # Isolated output directory for reconstructed standalone applications
├── tests/                   # Unit, integration, property-based (Hypothesis), Playwright, differential tests
├── infrastructure/          # Dockerfiles, CI workflows, OpenTelemetry/logging configs
├── docs/                    # Architecture, ADR, diagrams, prior art, threat model, benchmark plan
└── scripts/                 # Dev bootstrap, lint, migration, and benchmark CLI helpers
```

---

## 2. Core Design Patterns Applied

| Pattern | Location | Architectural Justification |
| :--- | :--- | :--- |
| **Repository Pattern** | `core/interfaces/repositories.py`, `adapters/database/` | Decouples domain/orchestration logic from SQLAlchemy ORM and allows fast in-memory repositories in unit tests. |
| **Adapter Pattern** | `adapters/llm/`, `adapters/browser/` | Abstracts concrete LLM SDKs (Ollama, external providers) and Playwright/CDP behind stable internal protocols. |
| **Strategy Pattern** | `core/experiments/`, `core/discovery/` | Allows swapping exploration strategies (BFS, DFS, IG-guided SCARE, random/AALpy baselines) under identical budgets. |
| **State Pattern** | `core/orchestration/state_machine.py` | Enforces legal `AnalysisJob` transitions (`CREATED -> VALIDATING -> ...`) and emits audit events on every transition. |
| **Command Pattern** | `core/browser/actions.py` | Encapsulates every permitted UI/API action as a serializable, policy-checkable, replayable command object. |
| **Observer Pattern** | `core/orchestration/events.py` | Publishes job progress, evidence creation, and verification events to DB audit logs and live WebSocket subscribers. |
| **Factory Pattern** | `adapters/llm/factory.py`, `core/reconstruction/factory.py` | Constructs configured LLM providers and target framework generators (`fastapi`, future `express`, etc.). |

---

## 3. Core Domain Schemas (Summary)

### 3.1 Job Lifecycle State Machine
Allowed transitions:
- `CREATED` → `VALIDATING`, `CANCELLED`
- `VALIDATING` → `EXPLORING`, `FAILED`, `CANCELLED`, `NEEDS_REVIEW`
- `EXPLORING` → `LEARNING`, `PAUSED`, `FAILED`, `CANCELLED`, `NEEDS_REVIEW`
- `LEARNING` → `RECONSTRUCTING`, `EXPLORING`, `PAUSED`, `FAILED`, `CANCELLED`, `NEEDS_REVIEW`
- `RECONSTRUCTING` → `VERIFYING`, `PAUSED`, `FAILED`, `CANCELLED`, `NEEDS_REVIEW`
- `VERIFYING` → `COMPLETED`, `LEARNING`, `RECONSTRUCTING`, `PAUSED`, `FAILED`, `CANCELLED`, `NEEDS_REVIEW`
- `PAUSED` → `VALIDATING`, `EXPLORING`, `LEARNING`, `RECONSTRUCTING`, `VERIFYING`, `CANCELLED`
- `NEEDS_REVIEW` → `EXPLORING`, `LEARNING`, `RECONSTRUCTING`, `VERIFYING`, `COMPLETED`, `CANCELLED`

### 3.2 Behavioral IR Key Structures
- `BehavioralIR`: `ir_version`, `project_id`, `job_id`, `states: list[IRState]`, `transitions: list[IRTransition]`, `entities: list[IREntity]`, `rules: list[IRRule]`, `endpoints: list[IREndpoint]`, `unknowns: list[IRUnknown]`.
- `IRRule`: `rule_id`, `name`, `description`, `predicate_expr` (structured AST/Python/Z3-compatible rule), `epistemic_status` (`observed | inferred | unresolved`), `evidence_refs: list[str]`, `falsified_hypotheses: list[str]`.

---

## 4. SCARE Information Gain Algorithm Specification

Given current surviving hypothesis set $M = \{h_1, \dots, h_k\}$ with normalized plausibility weights $P(h_i)$ (initialized uniformly across structurally valid hypotheses and updated via Bayesian likelihood over observed vs. predicted outputs, **never** from raw LLM self-reported confidence):

1. For each permitted candidate experiment $e \in E_{\text{safe}}$:
   - Evaluate each surviving model $h_i$ on experiment $e$'s input payload and current state to obtain discrete/bucketed predicted outcome $o = \hat{f}_{h_i}(s, e)$.
   - Compute outcome marginal distribution:
     $$P(O_e = o) = \sum_{i: \hat{f}_{h_i}(s,e) = o} P(h_i)$$
   - Compute posterior weights $P(h_i \mid O_e = o) \propto P(h_i) \cdot \mathbb{I}[\hat{f}_{h_i}(s,e) = o]$ (smoothed by noise parameter $\epsilon$ for stochastic resilience).
   - Compute expected information gain:
     $$\text{IG}(e) = H(M) - \sum_{o} P(O_e = o)\, H(M \mid O_e = o)$$
   - Compute cost-aware score:
     $$\text{Score}(e) = \frac{\text{IG}(e) + \lambda S(e)}{1 + \alpha C(e) + \beta T(e)}$$
2. Execute $e^* = \arg\max_{e \in E_{\text{safe}}} \text{Score}(e)$.
3. Observe actual outcome $o^*$. Update weights with likelihood $L(o^* \mid h_i)$; prune hypotheses whose cumulative discrepancy exceeds stochastic tolerance; record counterexamples; trigger hypothesis regeneration if all hypotheses are falsified.
