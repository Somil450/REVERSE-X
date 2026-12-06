# Numerical Boundary Discovery Engine (Stage 1)

## 1. Defect Exposed Before Remediation

During earlier end-to-end validation against an unseen freight pricing application (`subtotal >= 65.0 -> 16%` discount), SCARE converged with `0.0` bits entropy after sampling `subtotal = 40.0`, `60.0`, `75.0`, and `120.0`, selecting an inferred cutoff of `min_spend = 61.0`. Because differential tests replayed only observed samples (`40`, `60`, `75`, `120`) without straddling `(60.0, 65.0]`, all 5 differential checks passed (`match_rate = 1.0`) while misclassifying every input in `(61.0, 65.0)`.

## 2. General-Purpose Implementation ([core/learning/boundary_discovery.py](file:///c:/Users/anand/REVERSE-X/core/learning/boundary_discovery.py))

`BoundaryDiscoveryEngine` removes this blind spot without hardcoding target values:
1. **Regime Classification & Piecewise Scanning:** `classify_observation_regime` detects transitions across zero-discount vs. positive linear rates, fixed dollar rebates, fees, and rejection status codes (`>= 400`). Adjacent bracket pairs with distinct regimes are refined independently, supporting multiple piecewise breakpoints (multi-tier discounts) as well as combined `[min, max]` integer/continuous bounds.
2. **Adaptive Binary Search + Z3 Interior Probing:** `z3_interior_probe` uses Z3 SMT (`Int` / `Real`) and midpoint bisection with clean anchor snapping (`round(x)`, `round(x, 1)`) inside narrowed brackets (`hi - lo <= 1.0`) to converge logarithmically to `tolerance = 0.02` (`1` for integers).
3. **Inclusive vs. Exclusive Boundary Classification:** Probes clean boundary anchors `b` alongside `b - 0.01` and `b + 0.01` to distinguish inclusive (`>=`, `<=`) from exclusive (`>`, `<`) conditions.
4. **Rounding Mode Verification:** Tests fractional offsets (`b + 2.33`) to distinguish `round_2dp` vs. `floor_2dp` rounding.
5. **Explicit Uncertainty Intervals (`IRBoundaryInterval` & `IRUnknown`):** When budget exhausts before `(hi - lo) <= tolerance`, `resolved_exact` remains `False`, `operator = "unresolved"`, and an `IRUnknown` (`budget_exhausted`) is attached to `BehavioralIR` instead of claiming a guessed exact constant.
6. **Boundary-Straddling Differential Verification:** `generate_boundary_verification_inputs` synthesizes `[b - 1.0, b - 0.01, b, b + 0.01, b + 1.0]` probes replayed by `_node_differential_verification` in [`core/orchestration/graph.py`](file:///c:/Users/anand/REVERSE-X/core/orchestration/graph.py).

## 3. Verification Results ([tests/unit/test_boundary_discovery.py](file:///c:/Users/anand/REVERSE-X/tests/unit/test_boundary_discovery.py))

All **5** unit and Hypothesis property-based tests pass:
- `test_inclusive_vs_exclusive_threshold_distinction`: Resolves both unseen inclusive (`>= 65.0`) and unseen exclusive (`> 50.0`) cutoffs cleanly.
- `test_piecewise_min_max_caps_and_floor_rounding`: Resolves 2-tier floor-rounded pricing (`45.0`, `115.0`) and simultaneous integer `[min_stock=3, max_stock=11]` range bounds.
- `test_unresolved_interval_recorded_honestly_under_tight_budget`: Confirms `resolved_exact == False` and `IRUnknown` emission under a 3-probe budget cap for `137.42`.
- `test_property_binary_search_converges_for_arbitrary_cutoffs`: Hypothesis property test across 12 arbitrary integer cutoffs `[12..180]`, converging strictly within width `<= 0.1`.
- Re-running unseen `Apex Freight Portal` E2E ([test_e2e_unseen_reconstruction.py](file:///c:/Users/anand/REVERSE-X/tests/integration/test_e2e_unseen_reconstruction.py)) resolved exact `min_spend = 65.0`, `inclusive = True`, `rate = 0.16`, rejecting `62.0` and `64.99` while accepting `65.0` and `120.0` after original target shutdown.
