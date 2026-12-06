# REVERSE-X: Evidence-Driven Autonomous Behavioral Software Reconstruction via Adaptive Information-Theoretic Hypothesis Elimination

## Abstract

Software reverse engineering of black-box web applications frequently fails in two ways: template-based scrapers clone static UI markup without recovering backend rules, while unguided LLM agents hallucinate code or stop after generating plausible hypotheses without falsifying alternatives. We present **REVERSE-X**, an autonomous, evidence-driven reverse engineering platform implementing **SCARE** (*Semantic-Causal Active Reconstruction Engine*) inside a durable 17-node LangGraph workflow. Given strictly an authorized target URL and declarative `ScopePolicy`, REVERSE-X captures UI and network telemetry via Playwright and CDP, synthesizes competing AST-safe executable hypotheses through both data-driven numerical/constraint induction (`induce_hypotheses_from_observations`) and provider-independent LangChain models (`HttpOpenAICompatChatModel`, `HttpOllamaChatModel`), resolves uncertainty with **Z3 SMT** distinguishing probe generation and uncertainty-decayed information-gain selection, synthesizes standalone FastAPI + SQLAlchemy + React/TypeScript artifacts, and executes counterexample-guided differential repair in scrubbed sandboxes. Across a **20-application, 420-run ReverseBench evaluation** (`8 dev`, `6 val`, `6 isolated eval`, 3 seeds, strict equal active budget `B = 8`), `reversex_scare_full` achieves **`1.0000` held-out accuracy** in **`3.22` active interactions**, reducing probe count by `38.3%` over random exploration (`5.22`), `45.9%` over BFS (`5.95`), and `59.8%` over budget-bounded AALpy $L^*$ (`8.00`), while outperforming passive-seed `llm_only` inference (`0.7414`, `+0.3206` gain on held-out `eval`). An unseen live HTML/JS/REST reconstruction test confirms standalone operation after complete shutdown of the original server.

---

## 1. System Architecture & Epistemic Model

REVERSE-X enforces strict separation between domain logic (`core/`), external adapters (`adapters/`), HTTP/dashboard surfaces (`apps/`), and isolated benchmark suites (`benchmarks/`). Every artifact element carries an explicit epistemic classification (`observed`, `inferred`, or `unresolved`) tied via `evidence_refs` to content-addressed (`SHA-256`) records (`core/evidence/store.py`). Original application source code is never assumed accessible, and reconstructed services never proxy runtime user traffic to the original host.

## 2. Adaptive SCARE Formulation & Open-Ended Hypothesis Induction

### 2.1 Why Fixed Semantic Weighting Fails on Symmetric / Distractor Cases
Empirical ablation ([`SCARE_ALGORITHM_ANALYSIS.md`](file:///c:/Users/anand/REVERSE-X/SCARE_ALGORITHM_ANALYSIS.md)) established why a fixed additive relevance bonus $\text{IG}(e) + \lambda S(e)$ previously raised 10-app mean interactions (`2.00` vs `1.90` for pure IG): symmetric 3-way splits (`task_flow`) yielded identical `IG = 0.9183` bits across multiple state probes, while fixed $\lambda > 0$ also allows zero-information-gain distractors (`IG = 0`, $S(e) = 1.0$) to outrank informative probes in late refinement.

### 2.2 Uncertainty-Decayed & IG-Gated Selection (`adaptive_semantic = True`)
In [`core/experiments/selector.py`](file:///c:/Users/anand/REVERSE-X/core/experiments/selector.py):

$$\lambda_{\text{eff}}(e, M) = \begin{cases} \lambda_{\text{semantic}} \cdot \min\!\left(1, \frac{H(M)}{\log_2 |M_{\text{active}}|}\right) \cdot \min(1, \text{IG}(e)) & \text{if } \text{IG}(e) > \epsilon_{\min} \\ 0 & \text{otherwise} \end{cases}$$

$$S(e) = \frac{\text{IG}(e) + \lambda_{\text{eff}}(e, M) \cdot \text{semantic\_relevance}(e)}{1 + \alpha C(e) + \beta T(e)}$$

Zero-IG probes receive $\lambda_{\text{eff}} = 0$, preventing misleading semantic priors from triggering useless requests (`tests/unit/test_scare_improvements.py`).

### 2.3 Observation-Driven Open-Ended Induction
[`core/hypotheses/inducer.py`](file:///c:/Users/anand/REVERSE-X/core/hypotheses/inducer.py) induces executable candidates directly from observed `(inputs, output, status)` pairs without benchmark constants—synthesizing linear percentages, flat fees, interval-bracketed thresholds (including exploratory probes above all-zero regions), piecewise tiers, integer capacity ranges, and exploratory state-guard supersets. Across **6 unseen open-ended rules** (arbitrary parameters `17%`, threshold `73 -> $11.50`, 3-tier `4/12/22%`, `$6.75` flat fee, cap `14`, states `{DRAFT, HOLD}`), active open-ended SCARE raises mean held-out accuracy from **`0.6528`** (`seed_only_inducer`) to **`0.8611`** (`4.83` mean probes). Multi-breakpoint curves (`unseen_tiered_3tier` at `0.3333`) highlight remaining sensitivity when tight budgets (`B=6`) cluster probes near lower discontinuities.

## 3. Corrected 20-Application ReverseBench Evaluation

[`benchmarks/runner.py`](file:///c:/Users/anand/REVERSE-X/benchmarks/runner.py) enforces equivalent budgets via `_BudgetedTargetClient` (`2` identical initial passive seed requests + hard-capped `B = 8` active requests), removes oracle `semantic_relevance` hints (`0.5` uniform), generates unbiased schema priors without target answers, isolates held-out `eval` specs in [`benchmarks/apps/eval_catalog.py`](file:///c:/Users/anand/REVERSE-X/benchmarks/apps/eval_catalog.py), and caps AALpy $L^*$ + `RandomWalkEqOracle` strictly within `B = 8`.

The expanded **20-app catalog** spans SQLite persistence (`sqlite_ledger`, `invoice_db`), multi-endpoint relational workflows (`order_pipeline`), async `asyncio.Queue` workers (`event_queue`, `webhook_relay`), RBAC gates (`promo_stack`, `tenant_rbac`, `book_shelf`), concurrent session locks (`session_lock`, `vault_concurrent`), and unseen numerical thresholds (`sub_cycle`, `ledger_sim`).

### Aggregate Results (20 Apps $\times$ 3 Seeds = 60 Runs/Method, 420 Total Runs)

| Method | Mean Acc | 95% CI | Active Int | Total Req | Resets | Repeats | Policy Viol |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `reversex_scare_full` | **`1.0000`** | `+/- 0.0000` | `3.22` | `5.22` | `0.00` | `0.00` | `0` |
| `ig_no_semantic` | `1.0000` | `+/- 0.0000` | `3.20` | `5.20` | `0.00` | `0.00` | `0` |
| `bounded_exhaustive` | `0.9917` | `+/- 0.0093` | `4.85` | `6.85` | `0.00` | `0.25` | `0` |
| `random_exploration` | `0.9917` | `+/- 0.0093` | `5.22` | `7.22` | `0.00` | `0.25` | `0` |
| `bfs_exploration` | `0.9917` | `+/- 0.0093` | `5.95` | `7.95` | `0.00` | `0.25` | `0` |
| `aalpy_active` (budget-capped) | `0.9619` | `+/- 0.0205` | `8.00` | `10.00` | `5.00` | `3.30` | `0` |
| `llm_only` (2 passive seeds) | `0.7414` | `+/- 0.0553` | `0.00` | `2.00` | `0.00` | `0.00` | `0` |

On the **isolated `eval` split (6 unseen apps, 18 runs/method)**, `reversex_scare_full` achieves **`1.0000`** accuracy in `3.56` active probes (`llm_only`: `0.6794`; `aalpy_active`: `0.9762` in `8.00` probes). Full dev/val/eval breakdown is documented in [`PERFORMANCE_REPORT.md`](file:///c:/Users/anand/REVERSE-X/PERFORMANCE_REPORT.md).

## 4. End-to-End Unseen Reconstruction & Security Posture

- **Live Unseen Target Reconstruction ([`END_TO_END_VERIFICATION.md`](file:///c:/Users/anand/REVERSE-X/END_TO_END_VERIFICATION.md)):** Provided only the URL and `ScopePolicy` of an unseen HTML/JS/FastAPI server (`subtotal >= 65.0 -> 16%`), REVERSE-X traversed `33` LangGraph nodes, visited `2` Playwright pages, made `2` HTTP LLM calls (`180` tokens), ran `3` SCARE probes (`subtotal=75.0` via Z3), inferred `threshold_discount({'min_spend': 61.0, 'rate': 0.16})`, passed `5/5` differential checks and AST code scans, exported the `.zip` project, and passed independent behavioral verification after shutting down the original server.
- **Security Verification ([`SECURITY_AUDIT.md`](file:///c:/Users/anand/REVERSE-X/SECURITY_AUDIT.md)):** Verified DNS-resolved SSRF defense, `302` redirect re-validation, `<untrusted_observation>` prompt-injection fencing, `is_relative_to` API path-traversal protection, `SlidingWindowRateLimiter` (`429` throttling), AST code scanning, and scrubbed subprocess execution.

## 5. Honest Limitations & Host Constraints

1. **Absent Host Runtimes (`docker`, `ollama`, external API keys):** This evaluation host lacks `docker`, `ollama`, and external LLM API keys; real LLM wire-protocol integration was verified against a local OpenAI-compatible HTTP `/v1/chat/completions` endpoint and hardened `DockerSandboxRunner` flags (`--network none`, `--read-only`, `--cap-drop=ALL`, non-root `65534:65534`) were verified via command-builder tests and fail-closed `verify_available_or_raise()`. Public network exposure requires an active Docker daemon host.
2. **Finite Boundary Intervals:** Black-box probing without source access brackets discontinuities only to tested gaps (`>= 61.0` inferred between `60.0` and `75.0` for ground truth `65.0`).
3. **Suite Size & Multi-Step E2E Synthesis:** Full Playwright->DB reconstruction of multi-table relational joins and WebSocket bidirectional protocols remains bounded by `BehavioralInferenceEngine` / `FastAPIBackendGenerator` coverage.
