# SCARE Algorithm Analysis & Comparative Study (Stages C & 2)

This report analyzes SCARE's selection behavior in [`core/experiments/selector.py`](file:///c:/Users/anand/REVERSE-X/core/experiments/selector.py), [`core/learning/scare_engine.py`](file:///c:/Users/anand/REVERSE-X/core/learning/scare_engine.py), [`core/hypotheses/inducer.py`](file:///c:/Users/anand/REVERSE-X/core/hypotheses/inducer.py), and [`core/learning/boundary_discovery.py`](file:///c:/Users/anand/REVERSE-X/core/learning/boundary_discovery.py).

## 1. Pure IG (`3.30` / `1.90`) vs. Full SCARE (`3.32` / `2.00`) Investigation

In both the original 10-app suite (`1.90` vs `2.00`) and the expanded 20-app ReverseBench suite with neutral `semantic_relevance = 0.5` (`3.30` vs `3.32`, eval split `3.50` vs `3.56`):
- **Root Cause:** When candidate probes yield **identical** Expected Information Gain (symmetric splits such as `task_flow` 3-state partition `0.9183` bits or tie-breaks where `z3_distinguisher` carries `semantic_relevance = 0.95` vs `0.50`), $\lambda > 0$ breaks symmetric ties differently than first-in-list ordering.
- **Implication:** With neutral priors over compact candidate pools, fixed additive semantic weighting offers no sample-efficiency gain over pure IG and risks promoting zero-IG probes if $\lambda \cdot S(e)$ dominates `expected_info_gain`. Adaptive decay with zero-IG gating (`adaptive_semantic = True`) eliminates zero-IG distractor bias while remaining statistically within `0.02` interactions of pure IG on neutral pools.

## 2. Stage 2 Algorithmic Enhancements (`SCARE v2`)

Implemented directly in `ExperimentSelector` and `SCAREEngine`:
1. **Adaptive Uncertainty-Decayed Semantic Weighting:** $\lambda_{\text{eff}} = \lambda \cdot \min(1, H(M)/\log_2|M|) \cdot \min(1, \text{IG}(e))$, forced to `0` if $\text{IG}(e) \le \epsilon_{\min}$.
2. **2-Step Bellman Lookahead Planning (`lookahead_depth = 2`):** Evaluates $H(M) - \mathbb{E}_{o_1}[\min_{e_2} \mathbb{E}_{o_2}[H(M \mid o_1, o_2)]]$ weighted with cost-normalized 1-step gain to avoid dead-end probe orderings.
3. **State-Dependent Selection (`precondition_state`, `state_reset_cost`):** Incorporates state-reset/navigation penalties directly into effective experiment cost when `experiment.precondition_state != current_state`.
4. **Dynamic Hypothesis Expansion (`enable_dynamic_expansion = True`):** When active hypotheses are completely falsified mid-run, invokes `induce_hypotheses_from_observations` dynamically over accumulated `(inputs, output, status)` traces.
5. **Uncertainty-Aware Boundary Refinement:** Allocates residual active budget to `BoundaryDiscoveryEngine` whenever surviving models contain continuous/integer cutoff uncertainty.

## 3. Unbiased Stage 2 Comparative Study ([scripts/run_stage2_scare_eval.py](file:///c:/Users/anand/REVERSE-X/scripts/run_stage2_scare_eval.py))

Evaluated under strictly equal budgets ($B=8$) and identical 2 passive seed traces across **6 previously unseen rules** with heterogeneous probe costs (`0.5`–`2.5`) and state reset penalties (`+1.0`), recorded in [`benchmarks/results/stage2_scare_eval.json`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/stage2_scare_eval.json) / [`benchmarks/results/stage6_telemetry.json`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/stage6_telemetry.json):

| Method | Mean Held-Out Accuracy | Boundary MAE | Mean Active Interactions | Mean Total Effective Cost |
| :--- | :---: | :---: | :---: | :---: |
| `llm_only` (2 passive seeds only) | `0.7639` | `46.25` | `0.00` | `0.00` |
| `uncertainty_al` | `0.9167` | `11.00` | `4.67` | `8.17` |
| `pure_ig` (1-step IG, cost-unaware) | `0.9167` | `5.50` | `3.00` | `5.25` |
| `scare_v1_fixed` (1-step fixed $\lambda$) | `0.8750` | `5.50` | `3.67` | `5.38` |
| **`scare_v2_enhanced`** | **`0.9583`** | **`0.022`** | `6.00` | **`4.87`** |

### Honest Assessment
- `scare_v2_enhanced` cuts mean threshold localization error by **99.6%** (`5.50` $\to$ `0.022`) and improves accuracy (`0.9583` vs `0.9167` pure IG) at **lower total cost (`4.87` vs `5.25` / `8.17`)** because state/cost-aware lookahead avoids expensive state transitions.
- Trade-off: boundary refinement uses higher interaction counts (`6.00` vs `3.00`) within the shared `B=8` cap to collapse continuous `(lo, hi]` intervals rather than stopping early on coarse grids.

## 3b. Expanded 16-Rule × 3-Seed Generalization Study ([scripts/run_live_validation_stats.py](file:///c:/Users/anand/REVERSE-X/scripts/run_live_validation_stats.py))

When expanded from 6 unseen rules to **16 unseen rules × 3 seeds = 48 paired runs/method** ([`benchmarks/results/live_validation_scare_stats.json`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/live_validation_scare_stats.json)) spanning `inclusive_threshold`, `exclusive_threshold`, `integer_cap`, and `piecewise_tiered`:

| Method | Runs | Mean Accuracy ± 95% CI | Boundary MAE | Mean Active Int | Mean Total Cost ± 95% CI |
| :--- | ---: | :---: | :---: | :---: | :---: |
| `llm_only` | 48 | `0.6646 ± 0.0768` | `47.444` | `0.00` | `0.00 ± 0.00` |
| `uncertainty_al` | 48 | `0.9688 ± 0.0251` | `0.833` | `3.75` | `6.61 ± 1.14` |
| **`pure_ig`** | **48** | **`0.9688 ± 0.0251`** | `0.833` | **`2.88`** | **`4.29 ± 0.86`** |
| `scare_v1_fixed` | 48 | `0.9375 ± 0.0321` | `0.833` | `3.92` | `4.49 ± 0.77` |
| `scare_v2_enhanced` | 48 | `0.8750 ± 0.0544` | **`0.012`** | `6.00` | `4.57 ± 0.76` |

- **Paired `scare_v2_enhanced` vs `pure_ig` (48 pairs):** `v2_wins_accuracy = 6`, `ties_accuracy = 24`, `ig_wins_accuracy = 18`, `mean_acc_delta_v2_minus_ig = -0.0938`, `v2_lower_cost_count = 13`, `mean_cost_delta_v2_minus_ig = +0.283`.
- **Empirical Finding:** The narrow 6-rule accuracy win (`0.9583` vs `0.9167`) did **not** generalize uniformly across all 16 unseen targets on the frozen v1.0 engine: `scare_v2_enhanced` retains a major advantage on continuous boundary precision (`0.012` vs `0.833` MAE, winning `inc_37_pct9` and `inc_88_5_pct16`), whereas `pure_ig` outperforms in overall held-out accuracy (`0.9688` vs `0.8750`) and cost (`4.29` vs `4.57`) on `integer_cap`, `piecewise_tiered`, and tight `exclusive_threshold` rules.

## 4. Open-Ended Induction Without Predefined Pools ([scripts/run_scare_ablation.py](file:///c:/Users/anand/REVERSE-X/scripts/run_scare_ablation.py))

Across 6 unseen target functions with zero predefined pools ([`benchmarks/results/scare_ablation.json`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/scare_ablation.json)):
- `seed_only_inducer` (`0` active probes): `0.6528` mean accuracy.
- `iterative_open_ended_scare`: **`0.8611`** mean accuracy (`4.83` mean probes). Multi-breakpoint curves (`unseen_tiered_3tier = 0.3333`) remain bounded under tight budgets (`B=6`) when initial points sit below upper tiers.
