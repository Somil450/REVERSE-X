# Multivariate Behavioral Inference Architecture

[`MultivariateInferenceEngine`](file:///C:/Users/anand/REVERSE-X/core/learning/multivariate_inference.py) extends REVERSE-X beyond single-variable scalar induction to learn coupled multi-field conditions, state-dependent business rules, relational predicates, modulo arithmetic, and boolean compositions (`and`, `or`, `not`, nested `if/elif/else`) with **explicit unsupported-behavior recognition**.

---

## 1. Representation & Safe Execution (`ExecutableRuleSpec` & Codegen)

- **`core/domain/scare.py`:** Added `multivariate_rule` to `ExecutableRuleSpec.rule_kind`.
- **`core/hypotheses/executable.py`:** Evaluates multi-branch and conditional AST expressions strictly through `safe_eval_expr` (zero `eval()`/`exec()`), combining Python boolean operators (`and`, `or`, `not`), equality/relational comparisons (`==`, `!=`, `<`, `<=`, `>`, `>=`), membership (`in`, `not in`), cross-field sums/differences, modulo arithmetic (`%`), and `Decimal` quantization (`apply_rounding`). Partial input dictionaries missing referenced fields fail closed (`False`) rather than raising uncaught `KeyError`s.
- **`core/synthesis/backend_generator.py`:** Synthesizes standalone FastAPI `services.py` handlers containing pure-AST `_rx_eval(...)` and `Decimal` `_rx_round(...)` helpers, compiling `multivariate_rule` branches and `constraint_guard` validations cleanly through [`scan_directory`](file:///C:/Users/anand/REVERSE-X/core/security/code_scanner.py).

---

## 2. Four-Stage Discovery & Program Synthesis Pipeline

1. **Feature Typing & Balanced Candidate Extraction (`_infer_features`):** Classifies inputs as `boolean`, `categorical`, `integer`, or `number`. Preserves decimal numeric bisection even when browser `JSON.stringify` strips `.0` suffixes (e.g., `subtotal: 40` or `50` in REST traces), and interleaves clean UI vocabulary tokens with general domain probes (avoiding HTML noise crowding out concise domain tags).
2. **OFAT + Covering-Array Interaction Probing (Stage A):** Systematically perturbs one factor at a time around the baseline observation. When baseline behavior persists across OFAT probes, executes a balanced higher-order covering design across categories × integer parity (`odd`/`even`) × numeric (`low`/`high`) ranked by Hamming distance descending to expose coupled triggers without combinatorial explosion.
3. **Controlled Variable Isolation & In-Slice Boundary Bisection (Stage B):** Upon triggering a non-baseline outcome, holds active factors fixed while testing integer parity (`1, 2, 4, 5`) vs monotonic ordering and bisecting continuous numeric variables (`_probe`) directly inside the active multi-variable slice (`subtotal < 100.0`, etc.).
4. **CEGIS + Decision Tree + Minimal Boolean Rule Induction (Stage C):**
   - Extracts atomic predicates (categorical equalities, inequalities, numeric thresholds, `var % m == r` modulo checks, and cross-field comparisons `a > b`, `a + b >= c`).
   - Synthesizes compact consistent conjunctions (`_find_minimal_consistent_conjunctions`) and Shannon Information Gain decision trees (`_synthesize_decision_tree_branches`).
   - Invokes `_z3_distinguish_formulas` via Z3 SMT (`Int`, `Real`, `Bool`, `String`) to separate competing multivariable expressions.

---

## 3. Honest Unsupported Behavior & Unknown Emission

- Never returns `unknowns = 0` when multivariate behavior fails to converge:
  - If all combinations yield identical baseline outcomes (`len(sigs_now) < 2`), emits `IRUnknown(reason="insufficient_observations")`.
  - If probing exhausts budget before Stage B completes range checks across active numeric axes, emits `IRUnknown(reason="budget_exhausted")`.
  - If observed outcomes conflict with candidate formulas (`explained_ratio < 0.999`), emits `IRUnknown(reason="unsupported_behavior")`.
- Verified across three unreachable opaque targets in Stage 6 (`dev_unsup_hash`, `eval_unsup_1`, `eval_unsup_2`) achieving **`1.00` unsupported detection rate** across methods that check active convergence, compared to **`0.00`** for naive `seed_only` baselines.
- Verified end-to-end in Stage 7 against unseen multi-variable apps after server shutdown:
  - **`ParcelMesh`:** Reconstructed `weight_kg % 2 == 1 and zone == 'intl' and subtotal < 100.0` autonomously from URL + `ScopePolicy`.
  - **`FreightGrid` (`6 / 6`):** Reconstructed `zone == 'eu' and weight_kg % 2 == 0 and subtotal >= 75.0` autonomously alongside SQLite `shipments` persistence.
