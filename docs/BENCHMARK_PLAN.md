# ReverseBench Evaluation & Benchmark Plan — REVERSE-X

## 1. Purpose

`ReverseBench` is an independent, reproducible evaluation suite for measuring behavioral reverse engineering accuracy, interaction efficiency, synthesis build success, repair effectiveness, and safety compliance—without ever exposing hidden backend source code or held-out ground-truth traces to the reconstruction engine.

---

## 2. Benchmark Application Suite (Target: 10 Initial → 20 Expanded)

### 2.1 Split Discipline (Anti-Leakage)
- **Development Split (4 apps):** Used during Stages 2–11 to debug discovery, correlation, SCARE learning, synthesis, and repair.
- **Validation Split (3 apps):** Used to tune hyperparameters ($\lambda, \alpha, \beta$, stochastic smoothing $\epsilon$, repair budget) without overfitting.
- **Final Held-Out Evaluation Split (3+ initial apps, expanding to 10+):** Never inspected or tuned against during engine development; evaluated only with frozen engine configurations.

### 2.2 Planned Benchmark Applications
1. **CartCore (Dev):** Shopping cart with quantity limits, item removal, and subtotal calculation.
2. **DiscountLab (Dev):** Pricing engine combining percentage discounts, minimum spend thresholds, and mutually exclusive coupon codes.
3. **StockVault (Dev):** Inventory system with stock reservation, out-of-stock rejection, and restock transitions.
4. **TaskFlow (Dev):** Task manager with status state machine (`TODO → IN_PROGRESS → REVIEW → DONE`), invalid transition rejection, and priority filtering.
5. **ParkMeter (Val):** Parking lot management with capacity limits, hourly/flat fee tiers, and ticket checkout.
6. **BookShelf (Val):** Library circulation system with max-loans-per-user constraints, overdue blocks, and return workflows.
7. **QuizEngine (Val):** Multi-step quiz with scoring rules, question locking, and pass/fail thresholds.
8. **RoomReserve (Eval):** Booking platform with date-overlap conflict detection and cancellation policy windows.
9. **SubCycle (Eval):** Subscription simulator with plan upgrades/downgrades, proration rules, and trial expiration.
10. **LedgerSim (Eval):** Synthetic banking simulator with balance overdraft checks, transfer limits, and idempotency keys.
*(Expansion toward 20 adds: SmartHome Simulator, OrderFulfillment, ClinicScheduler, AuctionHouse, AccessControlMatrix, ShippingRateCalc, LoyaltyPoints, FeatureFlagEval, ExpenseApproval, TicketingQueue.)*

Each app provides:
- Isolated FastAPI + SQLite/in-memory hidden backend + minimal deterministic HTML/JS or React UI.
- `POST /__bench/reset` (available *only* to the benchmark harness, never exposed to the reconstruction agent's target endpoint allowlist) for reproducible episode resets.
- Ground-truth `BehavioralIR` specification & held-out evaluation trace suite (including edge cases).

---

## 3. Baselines & Ablations

All compared methods run under identical interaction budgets, target observability, and random seeds (e.g., 5 seeds per app):

1. **Random Exploration:** Uniform random permitted UI/API action selection + passive trace fitting.
2. **Bounded Exhaustive Exploration:** Combinatorial sweep within the interaction budget.
3. **BFS Exploration:** Breadth-first discovery + passive EFSM/rule construction.
4. **AALpy Active Learning:** Standard $L^*$/$L^\#$ over discretized action symbols without semantic hypothesis priors.
5. **LLM-Only Reconstruction:** Single-pass or few-shot LLM reconstruction from passive discovery logs without IG experiment selection or differential repair.
6. **IG-Only (No Semantic Guidance):** Expected information gain over generic templates without LLM semantic hypothesis proposals ($\lambda = 0$).
7. **Full REVERSE-X (SCARE + Differential Repair):** Complete pipeline.

### Ablation Studies
- Remove semantic relevance term ($\lambda = 0$).
- Remove competing hypothesis pool (single greedy hypothesis).
- Remove IG experiment selection (random next probe among unresolved rules).
- Remove Z3 constraint solving.
- Remove counterexample-driven repair loop.

---

## 4. Metrics & Reporting Rules

- **Held-out behavioral accuracy** (mean, std, 95% bootstrap/t-interval across seeds).
- **State transition accuracy** (precision, recall, F1 vs. ground truth).
- **Inferred business rule exactness** (% of ground-truth rules recovered without counterexamples).
- **API response status & normalized payload matching**.
- **Interactions to threshold** (steps to 80%, 90%, 95% held-out accuracy).
- **Wall-clock time & LLM token usage**.
- **Build success & standalone run rate** (original target offline).
- **Unresolved detection calibration & safety policy violations** (target: 0 violations).

All failures, timeouts, build errors, and negative results must be logged and reported verbatim in raw JSONL/CSV outputs and generated summary tables.
