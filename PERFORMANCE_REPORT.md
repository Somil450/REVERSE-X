# ReverseBench & Pipeline Performance Report (Stage 6)

All measurements were recorded directly on this host by [`scripts/run_stage6_metrics.py`](file:///c:/Users/anand/REVERSE-X/scripts/run_stage6_metrics.py), [`benchmarks/results/stage6_telemetry.json`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/stage6_telemetry.json), [`benchmarks/results/BENCHMARK_REPORT.md`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/BENCHMARK_REPORT.md), and the full verification suite (`pytest -v`, `apps/dashboard` `npm run build`).

## 1. Resource Utilization (`scripts/run_stage6_metrics.py`)

Measuring 420 ReverseBench runs (20 apps $\times$ 7 methods $\times$ 3 seeds) + Stage 2 unseen evaluation + Stage 3/5 probes:
- **Wall Clock Time:** `94.156 s`
- **CPU Time (`time.process_time()`):** `79.25 s`
- **Current Traced Memory (`tracemalloc`):** `4.46 MB`
- **Peak Traced Python Heap (`tracemalloc`):** `4.93 MB`

## 2. ReverseBench Overall Summary (20 Apps, 60 Runs/Method, Active Budget = 8)

| Method | Mean Acc | 95% CI | Active Int | Total Req | Resets | Repeats | Policy Viol |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `reversex_scare_full` | **`1.0000`** | `+/- 0.0000` | `3.32` | `5.32` | `0.00` | `0.00` | `0` |
| `ig_no_semantic` | `1.0000` | `+/- 0.0000` | **`3.30`** | **`5.30`** | `0.00` | `0.00` | `0` |
| `bounded_exhaustive` | `0.9917` | `+/- 0.0093` | `4.85` | `6.85` | `0.00` | `0.25` | `0` |
| `random_exploration` | `0.9917` | `+/- 0.0093` | `5.22` | `7.22` | `0.00` | `0.25` | `0` |
| `bfs_exploration` | `0.9917` | `+/- 0.0093` | `5.95` | `7.95` | `0.00` | `0.25` | `0` |
| `aalpy_active` (budget-capped) | `0.9619` | `+/- 0.0205` | `8.00` | `10.00` | `5.00` | `3.30` | `0` |
| `llm_only` (2 passive seeds) | `0.7414` | `+/- 0.0553` | `0.00` | `2.00` | `0.00` | `0.00` | `0` |

### Split Breakdown (`dev` / `val` / `eval`)
- **`dev` (8 apps, 24 runs/method):** `reversex_scare_full` = `1.0000` (`3.00` active int); `ig_no_semantic` = `1.0000` (`3.00`); `bounded_exhaustive` / `random` / `bfs` / `aalpy` = `0.9792`; `llm_only` = `0.7905`.
- **`val` (6 apps, 18 runs/method):** `reversex_scare_full` = `1.0000` (`3.50`); `ig_no_semantic` = `1.0000` (`3.50`); `aalpy_active` = `0.9246` (`8.00`); `llm_only` = `0.7381`.
- **`eval` (6 isolated unseen apps, 18 runs/method):** `reversex_scare_full` = `1.0000` (`3.56`); `ig_no_semantic` = `1.0000` (`3.50`); `aalpy_active` = `0.9762` (`8.00`); `llm_only` = `0.6794`.

## 3. Unseen Boundary, Lookahead & Multi-App Metrics (Stages 1, 2 & 4)

| Metric | Measured Result | Source |
| :--- | :--- | :--- |
| **SCARE v2 Enhanced Unseen Eval Accuracy** | `0.9583` (`0.022` threshold MAE, `4.87` total cost) vs. `0.9167` pure IG (`5.50` MAE, `5.25` cost) & `0.7639` LLM-only (`46.25` MAE) | [stage2_scare_eval.json](file:///c:/Users/anand/REVERSE-X/benchmarks/results/stage2_scare_eval.json) |
| **Unseen Multi-App E2E Standalone Reconstruction** | `4/4` unseen applications passed full shutdown + isolated sandbox execution (`Apex Freight Portal` `>=65.0`, `ShopVault` `>=85.0 & qty<=7`, `CorpLedger` `>112.0` + SQLite, `DispatchFlow` `['QUEUED','VERIFIED']`) | [END_TO_END_VERIFICATION.md](file:///c:/Users/anand/REVERSE-X/END_TO_END_VERIFICATION.md) |
| **Codegen & Build Verification** | AST static scans passed on all generated backends; generated `tests/test_generated_api.py` passed; Dashboard `tsc -b && vite build` transformed `2026` modules in `10.54s` | Task 1059 |
| **Bounded Repair Effectiveness** | Counterexample repair verified (`match_rate` improved `< 1.0 -> 1.0`, `regressed == False`) across pricing and multi-route regression suites | [test_verification_and_repair.py](file:///c:/Users/anand/REVERSE-X/tests/integration/test_verification_and_repair.py) |
| **Unresolved Interval Flagging** | Exact `IRUnknown` (`budget_exhausted` / `indistinguishable_hypotheses`) emission verified under tight 3-probe cap & equivalent hypotheses | [test_boundary_discovery.py](file:///c:/Users/anand/REVERSE-X/tests/unit/test_boundary_discovery.py) |
| **Test Suite Status (`pytest -v`)** | `65 passed in 816.45s (0:13:36)` (`ruff check`, `ruff format --check` `165 files`, `mypy` `94 source files` `0 errors`, `alembic upgrade head`); Dashboard `npm run build` `2026 modules` in `11.24s` | [LIVE_VALIDATION_REPORT.md](file:///c:/Users/anand/REVERSE-X/LIVE_VALIDATION_REPORT.md) |
| **Stage 6 SCARE V3 Locked-Eval (`72` Runs/Method)** | `scare_v3` `0.9798 ± 0.0127` acc / `0.0064` MAE / `1.00` rnd / `5.85` cost / `1.00` unsup-det vs `scare_v2` (`0.9536` / `0.0014`), `pure_ig` (`0.8968` / `0.6071` / `4.68` cost), `uncertainty_al` (`0.8909` / `3.678` / `4.17` cost), `aalpy_active` (`0.8968` / `18.53` cost); repro `763.851 s` (`tracemalloc` active, `240s` baseline), `19.13 MB` peak | [stage6_v11_eval.json](file:///c:/Users/anand/REVERSE-X/benchmarks/results/stage6_v11_eval.json), [stage6_v11_repro_check.json](file:///c:/Users/anand/REVERSE-X/benchmarks/results/stage6_v11_repro_check.json) |
| **Stage 7 All 9 Unseen Standalone Apps (`v1.1`)** | **9 / 9 Passed** after original shutdown (`TicketBox` `8/8`, `MediSlot` `4/4`, `CloudQuota` `5/5`, `FinSplit` `4/4`, `ParcelMesh` coupled reconstructed; `FreightGrid` `6/6`, `RetailVault` `8/8`, `DocuReview` `6/6`, `LabQuota` `5/5`) | [stage7_v11_independent_apps.json](file:///c:/Users/anand/REVERSE-X/benchmarks/results/stage7_v11_independent_apps.json) |
| **Security Policy Violations** | `0` across all 420 ReverseBench runs + `6/6` adversarial SSRF/redirect/traversal/rate-limit/injection tests passed | [SECURITY_AUDIT.md](file:///c:/Users/anand/REVERSE-X/SECURITY_AUDIT.md) |

## 4. Documented Failures, Uncertainty, and Blockers

1. **Docker Daemon Unverified (`Stage 5`):** `BLOCKED_NO_DOCKER_DAEMON` — host lacks Docker daemon/CLI.
2. **Live External / Local Ollama LLM Inference (`Stage 3`):** `BLOCKED_HOST_UNAVAILABLE` (`localhost:11434`) and `BLOCKED_NO_API_KEY`; simulated HTTP wire tests (`53`–`60` tokens, `441`–`725 ms` latency, `180` tokens E2E) verified wire protocol without silent mock fallback.
3. **Multi-Breakpoint Curve Precision Under Tight Open-Ended Budgets:** In `scripts/run_scare_ablation.py`, 3-tier `unseen_tiered_3tier` scored `0.3333` within `B=6` when probes concentrated near the lower tier before exploring higher brackets.
