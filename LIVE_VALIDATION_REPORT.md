# REVERSE-X v1.0 — Final Live Validation Report

> **Release Readiness Verdict:** **NOT PRODUCTION-READY (`PARTIAL VALIDATION`)**  
> **Blocked Essential Gates:** **Live Local/External LLM Inference (Gates 1–4)** and **Live Docker Desktop Container Isolation (Gates 5–6, 17)** are `BLOCKED` on this host (`public_deployment_allowed: false`). Feature scope in `core/`, `adapters/`, and `apps/` was kept strictly frozen throughout validation.

---

## 1. Validation Gate Summary (Items 1–17)

| Gate | Requirement | Status | Measured Evidence & Source |
| :--- | :--- | :---: | :--- |
| **1–4** | Live Ollama (`RTX 3050 6 GB` + `16 GB RAM`) / Real LLM LangGraph Execution | **BLOCKED (Host)** | `Win32_VideoController` reports `Intel(R) Iris(R) Xe Graphics` (`nvidia-smi` absent), `15.65 GB` RAM, `ollama` absent (`localhost:11434` timed out), direct CDN download rate `~74 KB/s` vs `2.02 GB` `OllamaSetup.exe`, all external LLM API keys unset. Zero mock/simulated HTTP substitution claimed as real inference. |
| **5–6** | Live Docker Desktop `DockerSandboxRunner` Security Checks | **BLOCKED (Host)** | Docker CLI & Docker Desktop absent; `IsAdministrator = False`; `scripts/verify_docker_sandbox.py` -> `BLOCKED_NO_DOCKER_DAEMON`. Live kernel network/cgroup/rootfs/non-root enforcement unverified. |
| **7–12** | 5 Independent Unseen Apps (URL-only, Original Shutdown, Held-Out Standalone Verification) | **PARTIAL PASS (Honest Gaps Recorded)** | Executed cleanly in deterministic `llm_provider="mock"` mode via [test_final_five_unseen_apps.py](tests/integration/test_final_five_unseen_apps.py) -> [live_five_apps_validation.json](benchmarks/results/live_five_apps_validation.json). `MediSlot` `4/4`, `FinSplit` `4/4`, `TicketBox` `6/8`, `CloudQuota` `4/5`, `ParcelMesh` `0/1` coupled rule unsupported. |
| **13–14** | Expanded SCARE V2 vs Pure IG Statistical Evaluation | **COMPLETED (Mixed Generalization)** | 16 unseen targets × 3 seeds (`48` paired runs/method) via [run_live_validation_stats.py](scripts/run_live_validation_stats.py) -> [live_validation_scare_stats.json](benchmarks/results/live_validation_scare_stats.json). SCARE V2 cut numerical `boundary_mae` (`0.012` vs `0.833`) but lost overall accuracy (`0.8750` vs `0.9688` `pure_ig`) and cost (`4.57` vs `4.29`). |
| **15** | Complete Regression Suite & Build | **PASSED** | `ruff check .`, `ruff format --check .` (`152` files), `mypy` (`90` files, `0` errors), `alembic upgrade head`, **`pytest -v` (`58 passed in 947.49s`)**, `apps/dashboard` `npm run build` (`2026` modules, `19.81s`). |
| **16–17** | Honest Documentation & Production Readiness Gate | **NOT PRODUCTION-READY** | Documentation updated strictly with verified numbers, host blockers, standalone failures, and statistical trade-offs; production deployment explicitly gated behind Docker + live LLM validation. |

---

## 2. Host Hardware & Blocker Verification (Gates 1–6)

1. **GPU & Memory Probe:** `nvidia-smi` is not recognized on the host; `Get-CimInstance Win32_VideoController` returned `Intel(R) Iris(R) Xe Graphics` (`134,217,728` bytes AdapterRAM), with `15.65 GB` physical RAM and `63.3 GB` free on `C:`.
2. **Ollama Blocker:** Neither `ollama` nor `%LOCALAPPDATA%\Programs\Ollama\ollama.exe` exists; `http://localhost:11434/api/tags` timed out (`BLOCKED_HOST_UNAVAILABLE`). Non-admin `winget install --id Ollama.Ollama --scope user --silent` stalled at `0` bytes after `300 s`, and direct CDN throughput measured `74,060 B/s` (`~74 KB/s`) against the `2,027,628,024`-byte (`2.02 GB`) `OllamaSetup.exe` `v0.40.21` installer before any model pull. External provider keys (`OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `GEMINI_API_KEY`, `OLLAMA_HOST`, `OPENROUTER_API_KEY`, `GROQ_API_KEY`) are all unset.
3. **Docker Desktop Blocker:** `docker` CLI, `C:\Program Files\Docker\Docker\Docker Desktop.exe`, and WSL2 `docker` are absent, and the session runs non-elevated (`IsAdministrator = False`). All live container runtime checks remain `BLOCKED_NO_DOCKER_DAEMON`.

---

## 3. Five Independent Unseen Applications (Gates 7–12)

Executed autonomously from target URL + `ScopePolicy` only (explicitly under deterministic no-LLM `llm_provider="mock"` mode, with original Uvicorn processes shut down before held-out checks; results in [live_five_apps_validation.json](benchmarks/results/live_five_apps_validation.json)):

| App | Domain & Hidden Ground Truth | Standalone Checks | Reconstructed Rules & Honest Failure Notes |
| :--- | :--- | :---: | :--- |
| **`TicketBox`** | Tiered discount (`>=45 -> 5%`, `>=135 -> 18%`, `floor_2dp`) + seat cap `[2..6]` + hold persistence | **`6 / 8`** | Passed `<44.99`, `=45.0 (2.25)`, `>=135.0 (24.3)`, `qty=4`, `qty=7 (409)`, `GET /api/tickets/hold`. **Failed:** `quote_floor_134.99_6.74` (`round_2dp` generated instead of `floor_2dp` for `tiered_discount` -> `6.75`), `hold_min_qty_1_409` (`inventory_cap` reconstructed `max_stock: 6` without lower `min_qty: 2` bound), tier-2 cutoff localized to `127.5` (`unknowns: 1`). |
| **`MediSlot`** | Flat rebate (`>=98.0 -> 14.5`, inclusive) + visit schedule SQLite persistence | **`4 / 4`** | Passed `97.99`, `98.0 -> 14.5`, `POST /api/visits`, `GET /api/visits`. Learned `'clinic' in payload and 'patient_id' in payload and 'subtotal' in payload`, `threshold_discount(min_spend=98.0, inclusive=True, discount_amount=14.5)`. |
| **`CloudQuota`** | Multi-source state guard (`['IN_PROGRESS', 'REVIEW'] -> 'DONE'`) + allocation persistence | **`4 / 5`** | Passed `IN_PROGRESS -> 200`, `DRAFT -> 409`, `POST /api/allocations`, `GET /api/allocations`. **Failed:** `promote_review_200` because `state_guard` inferred only `allowed_from: ['IN_PROGRESS']` and missed `'REVIEW'`. |
| **`FinSplit`** | Exclusive float threshold (`subtotal > 92.5 -> 11%`, `round_2dp`) + ledger persistence | **`4 / 4`** | Passed `92.5 -> False`, `92.51 -> True`, `POST /api/transfers`, `GET /api/transfers`. Learned `threshold_discount(min_spend=92.5078, inclusive=True, rounding='round_2dp', rate=0.11)` matching float exclusivity at `0.01` precision. |
| **`ParcelMesh`** | 3-way coupled rule (`zone == 'intl' and weight_kg % 2 == 1 and subtotal < 100`) | **Unsupported (`coupled_rule_reconstructed: false`)** | Schema rule `'subtotal' in payload and 'weight_kg' in payload and 'zone' in payload` learned (`unknowns: 0`), while the 3-way string/modulo/threshold rule is outside REVERSE-X v1.0's 1D scalar induction scope. |

---

## 4. Expanded 16-Rule × 3-Seed SCARE V2 Statistical Evaluation (Gates 13–14)

Evaluated via [`scripts/run_live_validation_stats.py`](scripts/run_live_validation_stats.py) across **16 unseen rules × 3 seeds = 48 paired runs per method** (shared budget `B = 8`, identical passive seed observations, raw output in [live_validation_scare_stats.json](benchmarks/results/live_validation_scare_stats.json)):

| Method | Runs | Mean Accuracy ± 95% CI | Boundary MAE | Mean Active Int | Mean Total Cost ± 95% CI |
| :--- | ---: | :---: | :---: | :---: | :---: |
| `llm_only` | 48 | `0.6646 ± 0.0768` | `47.444` | `0.00` | `0.00 ± 0.00` |
| `uncertainty_al` | 48 | `0.9688 ± 0.0251` | `0.833` | `3.75` | `6.61 ± 1.14` |
| **`pure_ig`** | **48** | **`0.9688 ± 0.0251`** | `0.833` | **`2.88`** | **`4.29 ± 0.86`** |
| `scare_v1_fixed` | 48 | `0.9375 ± 0.0321` | `0.833` | `3.92` | `4.49 ± 0.77` |
| `scare_v2_enhanced` | 48 | `0.8750 ± 0.0544` | **`0.012`** | `6.00` | `4.57 ± 0.76` |

- **Paired `scare_v2_enhanced` vs `pure_ig` (48 paired runs):** `v2_wins_accuracy = 6` (continuous inclusive cutoffs `inc_37_pct9`, `inc_88_5_pct16`), `ties_accuracy = 24`, `ig_wins_accuracy = 18` (`exc_105_pct15`, `exc_48_5_fixed850`, `exc_62_pct11`, `range_4_14`, `tier_35_110`, `tier_60_140`), `mean_acc_delta_v2_minus_ig = -0.0938`, `v2_lower_cost_count = 13`, `mean_cost_delta_v2_minus_ig = +0.283`.
- **Generalization Verdict:** The initial 6-rule win (`0.9583` vs `0.9167`) did **not** generalize across all 16 unseen rules on the frozen v1.0 engine. `scare_v2_enhanced` generalizes strongly on continuous scalar threshold localization (`0.012` vs `0.833` MAE), whereas `pure_ig` achieves higher aggregate held-out accuracy (`0.9688` vs `0.8750`) and lower cost (`4.29` vs `4.57`) when `integer_cap`, `piecewise_tiered`, and tight `exclusive_threshold` rules are included.

---

## 5. REVERSE-X v1.1 Upgrade Validation Results (Stages 1–9)

Every failure and limitation documented above in v1.0 was engineered and re-validated in **REVERSE-X v1.1** (`Decimal` rounding inference, Z3 two-sided/disjoint bounds, multi-source state transition explorer, multivariate CEGIS inference, and `SCARE V3` adaptive controller):

| Validation Dimension | v1.0 Baseline Result | v1.1 Verified Result | Evidence Source |
| :--- | :---: | :---: | :--- |
| **`TicketBox` Standalone** | `6 / 8` (`round_2dp`, missed `min_qty=2`) | **`8 / 8` Passed** (`floor`, precision `2`, `min_stock=2`, `max_stock=6`) | [live_five_apps_validation.json](benchmarks/results/live_five_apps_validation.json) |
| **`MediSlot` & `FinSplit` Standalone** | `4 / 4`, `4 / 4` | **`4 / 4`**, **`4 / 4`** (Regressions cleanly retained) | [live_five_apps_validation.json](benchmarks/results/live_five_apps_validation.json) |
| **`CloudQuota` Standalone** | `4 / 5` (missed `'REVIEW'`) | **`5 / 5` Passed** (`allowed_from: ['IN_PROGRESS', 'REVIEW']`) | [live_five_apps_validation.json](benchmarks/results/live_five_apps_validation.json) |
| **`ParcelMesh` Standalone** | Unsupported (`coupled_rule_reconstructed: false`) | **Reconstructed (`coupled_rule_reconstructed: true`)** (`weight_kg % 2 == 1 and zone == 'intl' and subtotal < 100.0`) | [live_five_apps_validation.json](benchmarks/results/live_five_apps_validation.json) |
| **Stage 7 Four Brand-New Unseen Apps** | N/A | **`25 / 25` Passed** (`FreightGrid` `6/6`, `RetailVault` `8/8`, `DocuReview` `6/6`, `LabQuota` `5/5`) | [stage7_v11_independent_apps.json](benchmarks/results/stage7_v11_independent_apps.json) |
| **Stage 6 Locked `final_eval` (`24` Unseen Rules × `3` Seeds = `72` Runs/Method)** | `scare_v2` `0.9192`; `pure_ig` `0.8968` | **`scare_v3` `0.9798 ± 0.0127`** (`0.0064` MAE, **`1.00` rounding acc**; `+0.0829 ± 0.0502` over `pure_ig`, reproduced identically in fresh env `stage6_v11_repro_check.json`) | [stage6_v11_eval.json](benchmarks/results/stage6_v11_eval.json) |
| **Stage 8 Real LLM & Docker Host Re-Check** | `BLOCKED` | **`BLOCKED`** (`BLOCKED_HOST_UNAVAILABLE`, `BLOCKED_NO_API_KEY`, `BLOCKED_NO_DOCKER_DAEMON`; `public_deployment_allowed: false`) | [real_llm_verification.json](benchmarks/results/real_llm_verification.json), [docker_isolation_verification.json](benchmarks/results/docker_isolation_verification.json) |
| **Post-Final-Edit Suite & Build** | `58 passed in 947.49s` | **`65 passed in 816.45s`** (`ruff format --check .` `165` files, `mypy` `94` files, `alembic upgrade head`, `npm run build` `2026` modules in `11.24s`) | Verified CLI |

- **Honest Release Gate:** Functional generalization defects from v1.0 are resolved across all `9 / 9` independent test applications and `72` paired locked evaluation runs; however, release deployment remains **NOT PRODUCTION-READY (`public_deployment_allowed: false`)** on this host until [`scripts/verify_docker_sandbox.py`](scripts/verify_docker_sandbox.py) and live LLM execution pass on a Docker + Ollama/API-key host.
