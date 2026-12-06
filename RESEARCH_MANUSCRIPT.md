# REVERSE-X v1.0: Autonomous Evidence-Driven Behavioral Software Reconstruction with Adaptive SCARE and Boundary Refinement

## Abstract

Black-box software reverse engineering tools commonly fail either by copying static HTML/UI markup without recovering backend business rules, or by prompting LLMs to hallucinate implementations without systematic falsification. **REVERSE-X** is an autonomous, evidence-driven behavioral reconstruction platform built around a 17-node durable **LangGraph** pipeline, Playwright/CDP browser and network intelligence, **Z3 SMT** constraint synthesis, adaptive expected information gain active learning (**SCARE**), and adaptive binary-search numerical boundary discovery. Given strictly an authorized URL and `ScopePolicy`, REVERSE-X infers an epistemic **Behavioral IR** tagging every artifact as `observed`, `inferred`, or `unresolved` with `SHA-256` evidence records, synthesizes standalone **FastAPI + SQLAlchemy + React/TypeScript + pytest** projects, and verifies equivalence differentially without forwarding user requests to the original application. Across a leak-free, equal-budget (**$B = 8$ active requests**) **20-application, 420-run ReverseBench evaluation** (`8 dev`, `6 val`, `6 isolated eval`), SCARE achieves **`1.0000` held-out accuracy** in **`3.32` mean active interactions**, reducing interaction counts compared to bounded exhaustive (`4.85`), random (`5.22`), BFS (`5.95`), and budget-capped AALpy $L^*$ (`8.00` interactions, `0.9619` accuracy), while improving over passive `llm_only` (`0.7414`). An enhanced **SCARE v2** planner combining 2-step Bellman lookahead, state-reset cost awareness, dynamic hypothesis expansion, and adaptive boundary refinement lowers mean numerical threshold error by **99.6%** (`5.50` $\to$ `0.022` MAE) at lower total effective cost (`4.87` vs. `5.25` pure IG) on unseen heterogeneous-cost rules.

---

## 1. Epistemic Design & System Boundaries

REVERSE-X never claims to recover inaccessible original server source code or private database schemas. Runtime synthesis targets **observable behavioral equivalence within tested scope** using clean dependency inversion (`core/domain`, `core/interfaces`, `core/*`, `adapters/*`, `apps/*`). Every inferred rule, state transition, entity, and boundary interval tracks explicit uncertainty (`IRBoundaryInterval`, `IRUnknown`) when probe budgets cannot resolve exact boundaries.

## 2. Numerical Boundary Discovery ([BOUNDARY_DISCOVERY.md](file:///c:/Users/anand/REVERSE-X/BOUNDARY_DISCOVERY.md))

Purely discrete hypothesis elimination can stop early with $H(M) = 0$ once surviving pool hypotheses diverge outside an unprobed gap (for instance, inferring `>= 61.0` instead of `>= 65.0` after sampling `60.0` and `75.0`). [`BoundaryDiscoveryEngine`](file:///c:/Users/anand/REVERSE-X/core/learning/boundary_discovery.py) resolves this defect via:
1. Monotone regime classification across zero-discount, linear rates, fixed amounts, fees, and `4xx` rejections;
2. Z3-guided adaptive binary bisection and clean decimal/integer anchor probing down to `tolerance = 0.02` (continuous) or `1` (integer);
3. Boundary-adjacent checks `(b - eps, b, b + eps)` separating inclusive (`>=`, `<=`) from exclusive (`>`, `<`) operators, plus fractional checks for `round_2dp` vs. `floor_2dp` rounding;
4. Explicit uncertainty-interval retention (`resolved_exact = False`, `IRUnknown`) whenever probe budgets truncate search before convergence.

## 3. Adaptive SCARE Formulation & Comparative Findings ([SCARE_ALGORITHM_ANALYSIS.md](file:///c:/Users/anand/REVERSE-X/SCARE_ALGORITHM_ANALYSIS.md))

### 3.1 Adaptive IG-Gated Semantic Weighting & Lookahead Planning
[`ExperimentSelector`](file:///c:/Users/anand/REVERSE-X/core/experiments/selector.py) scales semantic relevance strictly by normalized hypothesis entropy and non-zero information gain ($\lambda_{\text{eff}} = 0$ when $\text{IG}(e) \le \epsilon_{\min}$), adds state-transition reset penalties (`state_reset_cost`), evaluates 2-step Bellman expected entropy reduction (`lookahead_depth = 2`), and invokes [`induce_hypotheses_from_observations`](file:///c:/Users/anand/REVERSE-X/core/hypotheses/inducer.py) dynamically when prior hypotheses are falsified.

When expanded to **16 unseen rules × 3 seeds (`48` paired runs/method)** ([live_validation_scare_stats.json](file:///c:/Users/anand/REVERSE-X/benchmarks/results/live_validation_scare_stats.json)), SCARE v2 maintains tight boundary precision (`0.012` vs. `0.833` MAE) while `pure_ig` retains higher overall accuracy (`0.9688` vs. `0.8750`) and lower cost (`4.29` vs. `4.57`) across discrete integer caps, piecewise tiers, and tight exclusive cutoffs.

### 3.2 Comparative Unseen-Target Study ($B = 8$, Heterogeneous Costs & State Preconditions)
| Method | 6-Rule Acc / MAE / Cost | 16-Rule (48 Runs) Acc / MAE / Cost |
| :--- | :---: | :---: |
| `llm_only` | `0.7639` / `46.25` / `0.00` | `0.6646` / `47.444` / `0.00` |
| `uncertainty_al` | `0.9167` / `11.00` / `8.17` | `0.9688` / `0.833` / `6.61` |
| `pure_ig` | `0.9167` / `5.50` / `5.25` | **`0.9688`** / `0.833` / **`4.29`** |
| `scare_v1_fixed` | `0.8750` / `5.50` / `5.38` | `0.9375` / `0.833` / `4.49` |
| `scare_v2_enhanced` | **`0.9583`** / **`0.022`** / **`4.87`** | `0.8750` / **`0.012`** / `4.57` |

## 4. Corrected 20-Application ReverseBench & Complex E2E Reconstruction

- **ReverseBench (20 Apps $\times$ 3 Seeds = 420 Runs, Equal Active Cap $B=8$, [BENCHMARK_METHODOLOGY.md](file:///c:/Users/anand/REVERSE-X/BENCHMARK_METHODOLOGY.md)):** Eliminating oracle `semantic_relevance` leakage, separating held-out `eval_catalog.py`, and strictly capping `aalpy_active` at `B = 8`, `reversex_scare_full` achieves `1.0000` accuracy across `dev` (`3.00` probes), `val` (`3.50` probes), and `eval` (`3.56` probes) with `0` policy violations.
- **Standalone Multi-App Post-Shutdown Validation ([END_TO_END_VERIFICATION.md](file:///c:/Users/anand/REVERSE-X/END_TO_END_VERIFICATION.md)):** Across four unseen standalone applications—`Apex Freight Portal` (`>= 65.0`, `16%`), `ShopVault` (multi-endpoint cart persistence + `>= 85.0` @ `14%` + `qty <= 7`), `CorpLedger` (private SQLite relational claims + exclusive `> 112.0` @ `12%`), and `DispatchFlow` (async `asyncio.Queue` + multi-state guard `['QUEUED', 'VERIFIED'] -> 'DISPATCHED'`)—REVERSE-X generated complete backend, SQLite ORM, React/TS frontend, and pytest bundles that passed independent verification after original server shutdown.

## 5. Honest Scope, Security Gate & Limitations

1. **No Universal Equivalence Claim:** Equivalence is established strictly on tested interactions, boundaries within probe tolerance, and permitted `ScopePolicy` routes.
2. **Host Infrastructure Blockers & Release Status ([LIVE_VALIDATION_REPORT.md](file:///c:/Users/anand/REVERSE-X/LIVE_VALIDATION_REPORT.md), [SECURITY_AUDIT.md](file:///c:/Users/anand/REVERSE-X/SECURITY_AUDIT.md), [REAL_LLM_VERIFICATION.md](file:///c:/Users/anand/REVERSE-X/REAL_LLM_VERIFICATION.md)):** Release status is **NOT PRODUCTION-READY (`PARTIAL VALIDATION`)** on this host because Docker Desktop/daemon, NVIDIA GPU/Ollama, and external LLM API keys are absent (`BLOCKED`). Live container runtime enforcement (`DockerSandboxRunner`) and real model inference must be verified before any public deployment.
3. **Full Repository Verification:** Verified post-edit via `ruff check .` (`0` errors), `ruff format --check .` (`152` files), `mypy` (`90` files, `0` errors), `alembic upgrade head`, `pytest -v` (**`58 passed in 947.49s`**), and `apps/dashboard npm run build` (`2026` modules in `19.81s`). In the 5-app live validation suite ([live_five_apps_validation.json](file:///c:/Users/anand/REVERSE-X/benchmarks/results/live_five_apps_validation.json), `llm_provider="mock"`), `MediSlot` (`4/4`) and `FinSplit` (`4/4`) passed cleanly, `TicketBox` (`6/8`) and `CloudQuota` (`4/5`) had partial failures, and `ParcelMesh`'s 3-way coupled rule fell outside 1D induction.
