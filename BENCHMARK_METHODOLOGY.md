# ReverseBench Benchmark Methodology (Stages D & E)

This document details the methodology, budget accounting, leakage prevention, and 20-application suite design implemented in [`benchmarks/runner.py`](file:///c:/Users/anand/REVERSE-X/benchmarks/runner.py), [`benchmarks/apps/catalog.py`](file:///c:/Users/anand/REVERSE-X/benchmarks/apps/catalog.py), and [`benchmarks/apps/eval_catalog.py`](file:///c:/Users/anand/REVERSE-X/benchmarks/apps/eval_catalog.py).

## 1. Corrections Over Previous Methodology

| Defect Found in Audit | Mitigation Implemented |
| :--- | :--- |
| **AALpy budget overflow (`118.40` queries vs `budget=8`)** | `_BudgetedEndpointSUL` wraps `_BudgetedTargetClient` (`max_active_requests=budget`); `step()` raises `_BudgetExhaustedError` cleanly upon reaching `budget`, bounding `aalpy_active` strictly to `<= 8` active requests and fitting solely from its observed trace. |
| **Oracle `semantic_relevance` leakage** | Removed ground-truth-aligned relevance weights (`0.9 if v in (60, 120)`); every candidate probe carries neutral `semantic_relevance = 0.5`. |
| **Per-app ground-truth-tailored hypothesis lists** | Replaced bespoke per-app pools with `_build_unbiased_prior_pool(...)`, which invokes `induce_hypotheses_from_observations` on 2 passive seed traces and expands domain-agnostic priors strictly from the observed input schema. |
| **Hardcoded `llm_only` baseline (`hyps[0]` without inference)** | Replaced with passive-trace hypothesis induction/filtering (`0` active interactions, `2` passive seed traces, ambiguity unresolved without active probes). |
| **Unseparated split reporting** | Added per-split tables (`dev`, `val`, `eval`, and `overall`) in [`benchmarks/results/BENCHMARK_REPORT.md`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/BENCHMARK_REPORT.md) and [`benchmarks/results/summary_by_split.csv`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/summary_by_split.csv). |
| **Prediction comparison failing on stateful server metadata** | Fixed [`output_matches_prediction`](file:///c:/Users/anand/REVERSE-X/core/hypotheses/executable.py) to verify status-code class consistency and functional output fields while tolerating server-generated IDs/counters (`job_id`, `payment_count`, `session_ops`, `rev`). |

## 2. Equivalent Budget & Request Accounting

Every method begins with **identical initial information** and obeys **strict request accounting** via `_BudgetedTargetClient`:
- **Passive Seed Requests (`seed_requests = 2`):** Each method starts from the same 2 nominal/edge passive observations.
- **Active Interaction Cap (`max_active_requests = 8`):** Asserted unconditionally (`row["interactions"] <= budget`) for every run across all 7 methods.
- **Counters Tracked Per Run (`raw_results.jsonl`):**
  - `interactions`: Active target requests executed during rule learning (`0` for `llm_only`, `<= 8` for active methods).
  - `total_target_requests`: `seed_requests + interactions`.
  - `resets_executed`: Explicit state resets executed during active exploration (e.g., AALpy SUL `pre()` resets).
  - `action_sequences`: Action/episode sequences started during learning.
  - `repeated_observations`: Duplicate `(method, endpoint, inputs)` requests sent to the target.
  - `policy_violations`: Verified against `SecurityPolicyEngine` (`/__bench/reset` blocked on every run).

## 3. Held-Out Isolation (`eval_catalog.py`)

The 6 held-out evaluation applications (`room_reserve`, `sub_cycle`, `ledger_sim`, `invoice_db`, `webhook_relay`, `vault_concurrent`) are defined strictly in [`benchmarks/apps/eval_catalog.py`](file:///c:/Users/anand/REVERSE-X/benchmarks/apps/eval_catalog.py). No production module inside `core/`, `adapters/`, or `apps/` imports or branches on `benchmarks/` or any app identifier.

## 4. 20-Application ReverseBench Suite Coverage (Stage E)

| Split | Count | Applications | Architectural Features Covered |
| :--- | :---: | :--- | :--- |
| **`dev`** | 8 | `cart_core`, `discount_lab`, `stock_vault`, `task_flow`, `shipping_calc`, `promo_stack`, `sqlite_ledger`, `order_pipeline` | Pricing thresholds/tiers/surcharges, integer caps, state machines, role RBAC constraints, **persistent SQLite ledger**, **multi-endpoint relational pipeline** |
| **`val`** | 6 | `park_meter`, `book_shelf`, `quiz_engine`, `event_queue`, `tenant_rbac`, `session_lock` | Capacities, fixed rewards, **asynchronous `asyncio.Queue` job execution**, **RBAC spending tiers**, **concurrent optimistic session locks** |
| **`eval`** | 6 | `room_reserve`, `sub_cycle`, `ledger_sim`, `invoice_db`, `webhook_relay`, `vault_concurrent` | Unseen rates/thresholds/caps (`14% >= 75`, cap `12`), **SQLite FK relational payments**, **async webhook dispatch**, **concurrent vault session contention** |

---

## 5. REVERSE-X v1.1 Comparative Evaluation Protocol (`Stage 6`)

Implemented in [`scripts/run_stage6_v11_benchmark.py`](file:///c:/Users/anand/REVERSE-X/scripts/run_stage6_v11_benchmark.py) ([`benchmarks/results/stage6_v11_eval.json`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/stage6_v11_eval.json)) to evaluate **36 unseen behavioral targets** across a strict development / locked-evaluation split with zero tuning on locked `final_eval`:
- **`dev` Split (`12` targets × `3` seeds = `36` runs/method):** Covers thresholds, integer intervals, rounding modes, multi-source state transitions, multivariate predicates, and an opaque unreachable target (`dev_unsup_hash`).
- **`locked_final_eval` Split (`24` unseen targets × `3` seeds = `72` runs/method):** Strictly held-out targets spanning inclusive/exclusive floats, piecewise tiers, two-sided/disjoint integer bounds, `round_half_even` / `round_half_up` / `floor` / `ceiling` / `truncate` rounding, multi-source & guarded state transitions, coupled multivariate parity/zone/threshold rules, and 2 unsupported opaque hashes (`eval_unsup_1`, `eval_unsup_2`).
- **Methods & Ablations Evaluated Under Equal `B = 10` Budget:** `seed_only` (`2` passive traces derived strictly with zero `br.rule.params` oracle leakage), `random_exploration` (`rng.shuffle`), genuine `aalpy_active` (`aalpy.learning_algs.run_Lstar` + `RandomWalkEqOracle` over `_Stage6BudgetedSUL`), genuine `uncertainty_al` ($1 - \max_y P(O_e = y \mid M)$ over surviving weighted hypotheses), `pure_ig`, `scare_v1`, `scare_v2`, **`scare_v3`**, `ablation_v3_no_ig_fallback`, and `ablation_v3_no_boundary`, reporting mean held-out accuracy (`± 95% CI`), boundary MAE, rounding/state/multivariate accuracy, active interactions, total requests, effective cost, full-reconstruction rate, unsupported-behavior detection rate, and paired win/tie/loss confidence intervals.
- **Independent Reproduction Verification:** Verified bit-for-bit aggregate reproducibility on a separate process invocation (`stage6_v11_repro_check.json`, `SCARE V3` `0.9798 ± 0.0127`, `rnd = 1.00`, `mae = 0.0064`).
