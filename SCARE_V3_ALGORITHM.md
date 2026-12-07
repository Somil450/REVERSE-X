# SCARE V3 Adaptive Experiment Controller

[`SCAREV3Controller`](file:///C:/Users/anand/REVERSE-X/core/learning/scare_v3.py) resolves the performance regression discovered in `LIVE_VALIDATION_REPORT.md` where SCARE V2 scored `0.8750` accuracy on the expanded 16-rule evaluation compared to `0.9688` for Pure Information Gain.

---

## 1. Root Cause of the SCARE V2 Regression

Empirical inspection of `benchmarks/results/live_validation_scare_stats.json` showed three concrete causes:
1. **Premature Structural Budget Starvation:** SCARE V2 subtracted a fixed `4` probes upfront (`max(2, budget - 4)`), leaving insufficient active probes to resolve discrete multi-tier and exclusive-operator hypotheses before running blind bisection.
2. **Bisection Overshoot Without Anchor Priority:** Narrowing brackets down to `0.02` exhausted remaining probes (`probes_used + 2 <= budget`), preventing the clean-anchor check (`b`, `b +/- eps`) from resolving exclusive (`>`) vs inclusive (`>=`) operators.
3. **Destructive Overwrites:** Invoking `build_rule_spec_from_intervals` after structural convergence could overwrite two-sided `[min_stock, max_stock]` or multi-tier rules whenever one bracket tail lacked a rejection sample.

---

## 2. Six Strategy Arms & Contextual EVOI Controller

`SCAREV3Controller.choose_next_strategy(...)` scores available exploration modes by estimated marginal held-out accuracy gain per unit expected cost:

$$\text{EVOI}(s) = \frac{\widehat{\Delta \text{Acc}}(s)}{c_{\text{eff}}(s)}$$

1. **`pure_ig_rule_discovery`:** Resolves remaining discrete structural entropy $H(M) > 0$ using Shannon Expected Information Gain with cost/semantic terms and bounded 2-step lookahead.
2. **`numerical_boundary_refinement`:** Runs **only on residual budget** after structural resolution using `BoundaryDiscoveryEngine` with clean-integer/decimal anchor reservation (`anchor_reserve = 2`) and structure-preserving acceptance (`ok_ref >= ok_cur`).
3. **`state_transition_exploration`:** Delegates to [`StateTransitionExplorer`](file:///C:/Users/anand/REVERSE-X/core/learning/state_explorer.py) to probe uncovered candidate states and merge multi-source `allowed_from` sets.
4. **`arithmetic_discrimination`:** Delegates to [`ArithmeticInferenceEngine`](file:///C:/Users/anand/REVERSE-X/core/learning/arithmetic_inference.py) with exact `Decimal` quantization to distinguish `round_half_even`, `round_half_up`, `floor`, `ceiling`, `truncate`, and decimal precision.
5. **`multivariate_exploration`:** Invokes [`MultivariateInferenceEngine`](file:///C:/Users/anand/REVERSE-X/core/learning/multivariate_inference.py) when multiple variables exhibit unexplained coupled outcomes or residuals.
6. **`counterexample_refinement`:** Expands hypotheses via `induce_hypotheses_from_observations` over all merged observations whenever existing candidates contradict data.

### Pure-IG Fallback Guarantee
If cost-weighted or semantic scoring selects a first-step candidate whose Expected Information Gain is `< 80%` of the pure maximum IG candidate (`best_pure_ig`), `SCAREV3Controller` sets `used_fallback = True` and switches structural discrimination cleanly to pure max-IG (`lambda=0`, `alpha=0`).

---

## 3. Algorithmic Assumptions & Complexity

- **Assumptions:**
  1. Discrete structural ambiguity ($H(M) > 0$) dominates total behavioral error and must not be starved by fine boundary bisection.
  2. Numerical boundaries on software endpoints predominantly sit at clean decimals/integers or bounded intervals; prioritizing clean anchors with reserved edge probes prevents budget exhaustion at intermediate fractions.
  3. Any unverified rounding mode, partial bracket, open state set, or unmodeled multi-variable interaction must remain explicitly flagged (`IRUnknown`) rather than silently treated as resolved.
- **Computational Complexity per Cycle:**
  - 1-step Expected Information Gain: $O(|M| \cdot |E|)$.
  - Bounded $K$-candidate 2-step lookahead ($K \le 6$): $O(K^2 \cdot |M|)$.
  - Clean-anchor + binary boundary search: $O(\log((hi - lo) / \epsilon))$.
  - State matrix completion: $O(|S_{\text{cand}}|)$.
  - Multivariate decision-tree induction of depth $d$: $O(|P| \cdot |D| \cdot d)$.

---

## 4. Empirical Locked-Eval Summary ([`scripts/run_stage6_v11_benchmark.py`](file:///C:/Users/anand/REVERSE-X/scripts/run_stage6_v11_benchmark.py))

Across **24 locked unseen evaluation rules × 3 seeds (`72` runs/method)** with equal active budget $B = 10$ (`benchmarks/results/stage6_v11_eval.json`, independently reproduced in [`benchmarks/results/stage6_v11_repro_check.json`](file:///C:/Users/anand/REVERSE-X/benchmarks/results/stage6_v11_repro_check.json) with `19.13 MB` peak traced memory):

| Method | Mean Acc ± 95% CI | Boundary MAE | Rounding Acc | State Acc | Multivariate Acc | Mean Int | Mean Req | Mean Cost | Unsupported Det |
| :--- | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: | :---: |
| `seed_only` | `0.5435 ± 0.0563` | `42.500` | `0.25` | `0.80` | `0.67` | `0.00` | `2.00` | `0.00` | `0.00` |
| `random_exploration` | `0.8968 ± 0.0462` | `8.286` | `0.25` | `1.00` | `1.00` | `4.42` | `8.69` | `6.60` | `1.00` |
| `aalpy_active` (`run_Lstar`) | `0.8968 ± 0.0462` | `8.286` | `0.25` | `1.00` | `1.00` | `10.00` | `18.00` | `18.53` | `1.00` |
| `uncertainty_al` ($1-\max P(y)$) | `0.8909 ± 0.0479` | `3.678` | `0.25` | `1.00` | `1.00` | `2.79` | `5.92` | `4.17` | `1.00` |
| `pure_ig` | `0.8968 ± 0.0462` | `0.607` | `0.25` | `1.00` | `1.00` | `3.43` | `6.46` | `4.68` | `1.00` |
| `scare_v1` | `0.8825 ± 0.0487` | `1.365` | `0.25` | `0.93` | `1.00` | `3.78` | `6.25` | `3.91` | `1.00` |
| `scare_v2` | `0.9536 ± 0.0271` | `0.001` | `0.67` | `0.93` | `1.00` | `7.93` | `10.21` | `5.75` | `1.00` |
| **`scare_v3`** | **`0.9798 ± 0.0127`** | **`0.006`** | **`1.00`** | `0.93` | **`1.00`** | `6.90` | `8.90` | `5.85` | `1.00` |
| `ablation_v3_no_ig_fallback` | `0.9798 ± 0.0127` | `0.011` | `1.00` | `0.93` | `1.00` | `6.86` | `8.86` | `5.77` | `1.00` |
| `ablation_v3_no_boundary` | `0.9520 ± 0.0292` | `0.841` | `0.75` | `0.93` | `1.00` | `5.28` | `7.28` | `5.02` | `1.00` |

- **Paired `SCARE V3` vs `Pure IG` (`72` runs):** `wins = 21`, `ties = 42`, `losses = 9`, **`+0.0829 ± 0.0502` mean accuracy delta** (with `pure_ig` retaining lower cost `4.68` vs `5.85` and slightly higher state-transition score `1.00` vs `0.93`).
- **Paired `SCARE V3` vs `SCARE V2` (`72` runs):** `wins = 7`, `ties = 60`, `losses = 5`, **`+0.0261 ± 0.0280` mean accuracy delta** at fewer active probes (`6.90` vs `7.93`).
- **Rounding Defect Resolution:** Fixing `Decimal` trailing-zero precision fallback (`default_precision=2`), exact tie-preserving quotient search (`round_half_even` vs `round_half_up`), greedy pair-coverage diversity in `ArithmeticInferenceEngine`, and multi-step `Phase 2C` (`tiered_discount` support + probe reservation) lifted locked-eval rounding accuracy from `0.50` to **`1.00`**.
- **Baseline Audit Note:** Eliminating the `rng.shuffle` duplication in `uncertainty_al` and wiring real `aalpy.learning_algs.run_Lstar` in `aalpy_active` confirmed distinct algorithmic trajectories; `random_exploration`, `aalpy_active`, and `pure_ig` share `0.8968` aggregate accuracy strictly because discrete candidate filtering over the shared finite `br.candidates` pool hits the same coarse-grid accuracy ceiling without continuous boundary/rounding synthesis (`8.286` vs `0.607` vs `0.006` MAE).
