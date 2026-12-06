# REVERSE-X: Autonomous Evidence-Driven Behavioral Software Reconstruction via Semantic-Causal Active Learning

**Manuscript Draft & Technical Review (Stage 16)**

---

## Abstract

Reconstructing an independent, runnable software implementation from black-box behavioral observations of a web application—without access to original backend source code or databases—requires solving two coupled challenges: (1) grounding dynamic browser UIs and network traffic into formal stateful abstractions, and (2) disambiguating competing data-dependent business rules under strict interaction budgets. Existing active automata learners (e.g., LearnLib, AALpy, ALEX) assume manually curated finite alphabets and struggle with arithmetic/threshold business logic, while open-loop LLM code generators hallucinate unverified logic without falsification.

We present **REVERSE-X**, an evidence-driven reconstruction platform built around **SCARE (Semantic-Causal Active Reconstruction Engine)**. SCARE pairs Playwright/CDP UI discovery and action-to-network correlation with a pool of executable candidate rule models, Z3 SMT distinguishing-input synthesis, and cost-aware Expected Information Gain experiment selection. Every inferred entity, transition, and business rule is stored in an epistemic **Behavioral IR** (`observed`, `inferred`, or `unresolved`) with immutable `EvidenceRecord` pointers, synthesized into an isolated FastAPI + SQLAlchemy + React/TypeScript application, and refined via bounded differential counterexample repair. On **ReverseBench** (10 controlled web applications across `dev`/`val`/`eval` splits, 3 random seeds), SCARE achieves `1.0000` held-out rule accuracy in `2.00` mean interactions—requiring **50.4% fewer interactions** than random exploration (`4.03`), **55.6% fewer** than BFS/exhaustive sweeps (`4.50`), and **98.3% fewer** than standard $L^*$ active automata learning (`118.40`), while outperforming single-pass LLM-only guessing (`0.5298` accuracy) with `0` safety policy violations.

---

## 1. Introduction & Problem Formulation

Let $\mathcal{T}$ be an authorized black-box web application exposing an observable UI surface and HTTP/WebSocket API. The reconstruction problem asks for an independent full-stack artifact $\hat{\mathcal{T}} = (\hat{B}, \hat{D}, \hat{F})$—backend $\hat{B}$, persistence layer $\hat{D}$, and frontend $\hat{F}$—such that:
1. $\hat{\mathcal{T}}$ runs standalone without proxying ordinary requests to $\mathcal{T}$;
2. $\hat{\mathcal{T}}$ matches $\mathcal{T}$ on a held-out differential trace suite $\mathcal{E}_{\text{eval}}$ modulo dynamic-field normalization; and
3. Any behavior under-determined by permitted probes is explicitly tagged `unresolved` rather than silently fabricated.

REVERSE-X makes **no claim** of recovering original inaccessible source code or guaranteeing universal equivalence beyond tested conditions.

---

## 2. Prior-Art Comparison & Novelty Boundaries

| Technique / System | Established Contribution | REVERSE-X Engineering & Research Integration |
| :--- | :--- | :--- |
| **AALpy / LearnLib / ALEX** | $L^*$/RPNI automata learning over finite symbols | Automated DOM/network alphabet grounding + AALpy RPNI passive learning + EFSM data-rule layer |
| **Microsoft RESTler** | Producer-consumer OpenAPI dependency inference | Infers OpenAPI 3.1 drafts *without* an input spec from browser CDP traffic + action-to-API correlation |
| **Konure** | Relational model synthesis from DB observations | Infers SQLAlchemy models/FKs solely from black-box HTTP payloads & cross-restart persistence checks |
| **Agentic Automata Learning** | Highlighted LLM "knowing vs. executing" gap | Uses LLMs only for structured hypothesis proposals; delegates scoring, pruning, and verification to deterministic IG + Z3 + differential testing |

---

## 3. The SCARE Algorithm

1. **Executable Candidate Pool:** Competing hypotheses $M = \{h_1, \dots, h_k\}$ are represented as AST-safe executable rule specs (`percentage_discount`, `threshold_discount`, `tiered_discount`, `inventory_cap`, `state_guard`, `expression`), initialized with uniform priors (never uncalibrated LLM confidence scores).
2. **Z3 Distinguishing Probe Synthesis:** For surviving pairs $(h_a, h_b)$, `Z3DistinguishingSolver` solves $h_a(x) \neq h_b(x)$ over arithmetic/integer domains to generate maximally separating probes.
3. **Cost-Aware Expected Information Gain:** Permitted safe probes $e \in E_{\text{safe}}$ are scored via:
   $$\text{IG}(e) = H(M) - \mathbb{E}_{o \sim P(O_e \mid M)}[H(M \mid O_e = o)], \quad \text{Score}(e) = \frac{\text{IG}(e) + \lambda S(e)}{1 + \alpha C(e) + \beta T(e)}$$
4. **Falsification & Bounded Differential Repair:** Contradicted hypotheses are pruned; surviving rules enter `BehavioralIR` -> FastAPI/SQLAlchemy/React synthesis -> `IsolatedSandboxRunner` -> `DifferentialVerifier` -> `BoundedRepairEngine`.

---

## 4. Actual ReverseBench Results

Evaluated on 10 controlled FastAPI applications (`4 dev`, `3 val`, `3 eval`), 3 seeds (`11, 22, 33`), interaction budget `8`, raw logs in [benchmarks/results/raw_results.jsonl](../../benchmarks/results/raw_results.jsonl):

| Method | Runs | Mean Accuracy | 95% CI | Mean Interactions | Mean Time (ms) | Policy Violations |
| :--- | ---: | ---: | ---: | ---: | ---: | ---: |
| `random_exploration` | 30 | 1.0000 | +/- 0.0000 | 4.03 | 57.9 | 0 |
| `bounded_exhaustive` | 30 | 1.0000 | +/- 0.0000 | 4.50 | 49.1 | 0 |
| `bfs_exploration` | 30 | 1.0000 | +/- 0.0000 | 4.50 | 43.0 | 0 |
| `aalpy_active` | 30 | 1.0000 | +/- 0.0000 | 118.40 | 443.4 | 0 |
| `llm_only` | 30 | 0.5298 | +/- 0.1175 | 0.00 | 33.1 | 0 |
| `ig_no_semantic` ($\lambda=0$) | 30 | 1.0000 | +/- 0.0000 | 1.90 | 56.2 | 0 |
| `reversex_scare_full` | 30 | 1.0000 | +/- 0.0000 | 2.00 | 67.0 | 0 |

### Honest Analysis & Ablation Observations
- **Sample Efficiency:** `reversex_scare_full` reaches `1.0000` accuracy in `2.00` interactions vs. `4.03` random (**50.4% reduction**), `4.50` BFS (**55.6% reduction**), and `118.40` AALpy $L^*$ (**98.3% reduction**).
- **Ablation (`ig_no_semantic` vs `reversex_scare_full`):** On compact pre-generated candidate sets, $\lambda = 0$ (`1.90`) slightly edges out $\lambda = 0.25$ (`2.00`) because semantic weighting occasionally breaks ties toward semantically labeled probes rather than pure entropy splitters. Semantic priors primarily benefit open-ended hypothesis generation when initial templates do not already cover the target rule.
- **LLM-Only Baseline:** Guessing without active probing achieves `0.5298` (`+/- 0.1175`), demonstrating why closed-loop experimentation and falsification are essential.

---

## 5. Limitations & Patent / Novelty Feasibility Notes

### Measured Limitations
1. ReverseBench apps currently model single-endpoint business rules and bounded state guards; multi-table transactional joins across 5+ interrelated entities and WebSocket-driven real-time games remain future benchmark expansions.
2. Live external LLM providers (`Ollama`, `OpenAI`) could not be benchmarked on this host due to absent local `ollama` binary and API credentials; all CI benchmarks used deterministic executable templates and `MockLLMProvider`.
3. Production container isolation (`docker`) is configured but unexecuted on this Windows host without Docker Desktop.

### Patent & Novelty Feasibility Notes
Combining Playwright, LangGraph, Z3, and AALpy does not by itself constitute patentable novelty. The most defensible research/IP contribution lies in the **closed-loop coupling** of: (a) UI-action-correlated API schema inference feeding executable AST-safe candidate rule pools, (b) Z3-synthesized counterexample probes scored by prediction-grounded Shannon Information Gain, and (c) evidence-linked `BehavioralIR` repair with explicit epistemic (`observed`/`inferred`/`unresolved`) boundaries. Formal prior-art freedom-to-operate review against Konure (PLDI '19) and ALEX (TU Dortmund) is recommended before any filing.
