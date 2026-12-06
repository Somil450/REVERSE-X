# SCARE Algorithm Analysis (Stage C)

This report documents the empirical investigation of the SCARE (**S**emantic, **C**ost-aware, **A**ctive **R**everse **E**ngineering) active learning engine in [`core/experiments/selector.py`](file:///c:/Users/anand/REVERSE-X/core/experiments/selector.py), [`core/learning/scare_engine.py`](file:///c:/Users/anand/REVERSE-X/core/learning/scare_engine.py), and [`core/hypotheses/inducer.py`](file:///c:/Users/anand/REVERSE-X/core/hypotheses/inducer.py).

## 1. Root Cause: Why Pure Information Gain (`1.90`) Beat Fixed-Lambda SCARE (`2.00`)

Running [`scripts/run_scare_ablation.py`](file:///c:/Users/anand/REVERSE-X/scripts/run_scare_ablation.py) on the original 10-app candidate-pool suite reveals the exact per-application difference (recorded in [`benchmarks/results/scare_ablation.json`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/scare_ablation.json)):

| Variant | Mean Accuracy | Mean Interactions | Apps Differing vs `pure_ig` |
| :--- | :---: | :---: | :--- |
| `pure_ig` ($\lambda = 0$) | `1.0000` | `1.90` | Baseline (`task_flow`: 1 probe `TODO`) |
| `fixed_lambda_025` ($\lambda = 0.25$, fixed) | `1.0000` | `2.00` | `task_flow`: 2 probes (`IN_PROGRESS`, `TODO`) |
| `adaptive_semantic_025` ($\lambda = 0.25$, adaptive) | `1.0000` | `2.00` | `task_flow`: 2 probes (`IN_PROGRESS`, `TODO`) |

### Exact Mechanism
1. **Symmetric Information-Gain Ties in `task_flow`:** `task_flow` begins with 3 state-guard hypotheses:
   - $H_1$: `{TODO, REVIEW}`
   - $H_2$: `{IN_PROGRESS}` (ground truth)
   - $H_3$: `{TODO, IN_PROGRESS}`
   Every candidate probe (`TODO`, `IN_PROGRESS`, `REVIEW`) partitions the 3 hypotheses into sizes `(2, 1)`, yielding identical expected information gain $IG = \log_2(3) - \frac{2}{3}\log_2(2) = 0.9183$ bits. When `Z3DistinguishingSolver` or candidate tie-breaking selects `IN_PROGRESS` first instead of `TODO`, both $H_2$ and $H_3$ survive and require a 2nd probe (`TODO`), raising the 10-app average by $1/10 = 0.10$ interactions (`1.90` $\to$ `2.00`).
2. **Design Flaw of Fixed $\lambda$ Outside Symmetric Pools:** Under a fixed additive bonus `info_gain + lambda_semantic * semantic_relevance`:
   - Probes with `expected_info_gain == 0.0` still receive $+ \lambda \cdot s(e) > 0$, allowing high-relevance non-discriminating probes to outrank low-cost discriminating probes or waste probes when hypothesis pools are already falsified (`total_score > 0` with zero IG).
   - Semantic priors do not decay as posterior entropy decreases, so late-stage disambiguation can still be biased away from minimal-entropy binary splits.

## 2. Adaptive Semantic Weighting (`SCAREConfig.adaptive_semantic = True`)

In [`ExperimentSelector.score_experiment`](file:///c:/Users/anand/REVERSE-X/core/experiments/selector.py#L62-L151):

$$\lambda_{\text{eff}}(e, M) = \begin{cases} \lambda_{\text{semantic}} \cdot \min\left(1, \frac{H(M)}{\log_2 |M_{\text{active}}|}\right) \cdot \min\left(1, IG(e)\right) & \text{if } IG(e) > \epsilon_{\min} \\ 0 & \text{otherwise} \end{cases}$$

$$S(e) = \frac{IG(e) + \lambda_{\text{eff}}(e, M) \cdot \text{semantic\_relevance}(e)}{1 + \alpha \cdot \text{cost}(e) + \beta \cdot \text{time}(e)}$$

### Verified Properties
1. **Zero-IG Gating:** If `expected_info_gain <= min_info_gain_threshold`, $\lambda_{\text{eff}} = 0$, guaranteeing a redundant probe never outranks a discriminating probe even if `semantic_relevance == 1.0`. Verified in `tests/unit/test_scare_improvements.py::test_adaptive_semantic_weighting_prevents_zero_ig_and_late_bias`.
2. **Uncertainty-Proportional Decay:** Early in inference ($H(M) \approx \log_2 |M|$), domain/LLM relevance helps break ties among equally informative probes. As hypotheses are pruned and remaining entropy shrinks, selection converges smoothly toward pure information gain per unit cost.
3. **Zero Benchmark Hardcoding:** Removing `semantic_relevance` oracle hints from the benchmark catalog avoids leaking boundary inputs (`60`, `120`) into candidate scoring.

## 3. Open-Ended Hypothesis Induction (Without Predefined Candidate Pools)

To eliminate reliance on closed ground-truth-containing hypothesis pools, [`core/hypotheses/inducer.py`](file:///c:/Users/anand/REVERSE-X/core/hypotheses/inducer.py) implements data-driven hypothesis synthesis (`induce_hypotheses_from_observations`) supporting:
- Flat fees (`flat_fee`) and linear percentage rates (`percentage_discount`),
- Threshold discounts inferred strictly from gaps between zero-discount and positive-discount observations, plus exploratory upper thresholds when all initial samples have zero discount,
- Piecewise multi-tier slopes (`tiered_discount`) and exploratory upper-tier hypotheses above observed `subtotal` ranges,
- Integer capacities (`inventory_cap`) bounded by `[max(accepted_qty), min(rejected_qty) - 1]`,
- Transition state guards (`state_guard`) with untried single-state exploratory expansions.

### Measured Open-Ended Experiment (`scripts/run_scare_ablation.py`)

Evaluated across 6 previously unseen target rules (`rate=0.17`, `threshold >= 73 -> $11.50`, `3-tier 4%/12%/22%`, `flat_fee=$6.75`, `cap=14`, `state_guard={DRAFT, HOLD}`), starting from only 2 passive seed observations and **zero** predefined target rules:

| Method | Mean Held-Out Accuracy | Mean Active Interactions | Per-Target Outcomes |
| :--- | :---: | :---: | :--- |
| `seed_only_inducer` (0 active probes) | `0.6528` | `0.00` | `rate_17=1.0`, `thresh_73=0.1667`, `tiered=0.3333`, `fee=1.0`, `cap_14=0.6667`, `state_hold=0.75` |
| `iterative_open_ended_scare` (budget = 6) | `0.8611` | `4.83` | `rate_17=1.0`, `thresh_73=0.8333`, `tiered=0.3333`, `fee=1.0`, `cap_14=1.0`, `state_hold=1.0` |

### Honest Assessment and Observed Limitations
1. Active open-ended induction improves mean accuracy by **+0.2083** (`0.6528` $\to$ `0.8611`) with only `4.83` mean interactions and zero predefined candidate pools.
2. **Remaining Limitation (`unseen_tiered_3tier` = `0.3333`, `unseen_thresh_73_amt` = `0.8333`):** When a target has multiple distant discontinuities (`min_spend=40, 90, 160`), deterministic boundary interpolation consumes probes near lower thresholds before sampling upper intervals unless seeded with wide-span numeric candidates or an LLM proposal covering higher regimes.
3. On closed hypothesis pools with symmetric tie splits, adaptive semantic weighting matches `pure_ig` (`1.0000` accuracy) while strictly preventing misleading semantic scores from driving zero-IG probes (whereas `fixed_lambda` fails under adversarial `IG=0, relevance=1.0` distractors).
