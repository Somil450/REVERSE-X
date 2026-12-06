# End-to-End Verification Report (Stages 1, 4 & F)

This report summarizes real black-box reconstruction tests where REVERSE-X received **strictly an authorized target URL and `ScopePolicy`**, with zero access to original source code, private SQLite schemas, or ground-truth rule formulas.

## 1. Single-Target Exact Boundary Reconstruction (`Apex Freight Portal`)

- **Test:** [`tests/integration/test_e2e_unseen_reconstruction.py`](file:///c:/Users/anand/REVERSE-X/tests/integration/test_e2e_unseen_reconstruction.py) (`PASSED`)
- **Hidden Target Rule:** `subtotal >= 65.0` (inclusive) $\to$ `16%` discount (`round_2dp`).
- **Observed Telemetry:** `43` LangGraph nodes executed, `2` Playwright pages crawled (`/`, `/policy`), `2` HTTP LLM calls (`180` tokens), `5` SCARE probes + Stage 1 binary/Z3 boundary refinement, `12/12` differential traces passed (`match_rate = 1.0`).
- **Learned Rule:** `threshold_discount({'min_spend': 65.0, 'inclusive': True, 'rounding': 'round_2dp', 'rate': 0.16})`.
- **Post-Shutdown Verification:** Original Uvicorn server terminated (`httpx.HTTPError` verified); standalone reconstructed backend passed `subtotal = 20.0` (`0.0`), `62.0` (`0.0` — proving prior `61.0` defect fixed), `64.99` (`0.0`), `65.0` (`10.4`), and `120.0` (`19.2`).

## 2. Three Independent Complex Unseen Applications (Stage 4)

Verified in [`tests/integration/test_stage4_complex_reconstruction.py`](file:///c:/Users/anand/REVERSE-X/tests/integration/test_stage4_complex_reconstruction.py) (`PASSED` end-to-end):

| Application | Complexity Scope | Endpoints Discovered | Learned Rules & Boundaries | Generated Artifact Checks | Post-Shutdown Standalone Tests |
| :--- | :--- | :---: | :--- | :--- | :--- |
| **`ShopVault`** | Multi-endpoint shopping & persistent inventory store | `3` (`/api/cart/quote`, `POST /api/cart/items`, `GET /api/cart/items`) | `threshold_discount(min_spend=85.0, inclusive=True, rate=0.14)`, `inventory_cap(max_stock=7)` | Complete ZIP (`backend/`, `frontend/`, `models.py`, `er_diagram.md`, `docker-compose.yml`, `tests/test_generated_api.py`), AST scan passed, generated pytest passed | Verified `84.99 -> eligible=False`, `85.0 -> discount=11.9, eligible=True`, `POST /api/cart/items` persisted to isolated SQLite and read via `GET /api/cart/items`. |
| **`CorpLedger`** | Private relational SQLite (`depts -> claims`) + exclusive threshold rebate | `3` (`/api/approvals/evaluate`, `POST /api/claims`, `GET /api/claims`) | `'dept_id' in payload and 'role' in payload and 'subtotal' in payload`, `threshold_discount(min_spend=112.0, inclusive=False, rate=0.12)` | Complete ZIP, AST scan passed, generated pytest passed | Verified **exclusive** edge `112.0 -> False` vs `112.01 -> True`, plus independent `POST/GET /api/claims` SQLite persistence. |
| **`DispatchFlow`** | Multi-step state transitions & async `asyncio.Queue` background worker | `3` (`/api/workflow/advance`, `POST /api/events`, `GET /api/events`) | `state_guard(allowed_from=['QUEUED', 'VERIFIED'], next_state='DISPATCHED')`, `'topic' in payload` | Complete ZIP, AST scan passed, generated pytest passed | Verified `QUEUED -> DISPATCHED (200)`, `VERIFIED -> DISPATCHED (200)`, `DRAFT -> 409`, and standalone `POST /api/events` execution. |

## 3. Five-App Regression Validation Suite (`v1.0 -> v1.1`, `llm_provider="mock"`)

Verified post-upgrade in [`tests/integration/test_final_five_unseen_apps.py`](file:///c:/Users/anand/REVERSE-X/tests/integration/test_final_five_unseen_apps.py) -> [`benchmarks/results/live_five_apps_validation.json`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/live_five_apps_validation.json) after shutting down each original Uvicorn server:

| Application | v1.0 Baseline | v1.1 Verified Result | Reconstructed Behavior |
| :--- | :---: | :---: | :--- |
| **`TicketBox`** | `6 / 8` | **`8 / 8` Passed** | Tiered discount (`tiered_discount`, `min_spend=45.0 @ 5%`, `135.0 @ 18%`, **`rounding='floor', precision=2`** -> `134.99 => 6.74`) + two-sided **`inventory_cap({'min_stock': 2, 'max_stock': 6})`** + persistence (`0` unknowns). |
| **`MediSlot`** | `4 / 4` | **`4 / 4` Passed** | `threshold_discount(min_spend=98.0, inclusive=True, discount_amount=14.5)` + SQLite visit persistence (`0` unknowns). |
| **`CloudQuota`** | `4 / 5` | **`5 / 5` Passed** | Complete multi-source state transition guard **`state_guard({'allowed_from': ['IN_PROGRESS', 'REVIEW'], 'next_state': 'DONE'})`** + `1` honest open-world `IRUnknown` for unexplored unseen state names + allocation persistence. |
| **`FinSplit`** | `4 / 4` | **`4 / 4` Passed** | Exclusive `> 92.5` threshold discrimination (`92.5 -> False`, `92.51 -> True` at `11%`) + ledger persistence (`0` unknowns). |
| **`ParcelMesh`** | Unsupported (`false`) | **`coupled_rule_reconstructed: true`** | Multivariate Z3 CEGIS inference synthesized **`multivariate_rule`** with exact branch **`weight_kg % 2 == 1 and zone == 'intl' and subtotal < 100.0`** (`surcharge=18.0`, `0` unknowns). |

## 4. Stage 7 — Four Brand-New Unseen Independent Applications (`v1.1`)

Verified in [`tests/integration/test_v11_independent_apps.py`](file:///c:/Users/anand/REVERSE-X/tests/integration/test_v11_independent_apps.py) -> [`benchmarks/results/stage7_v11_independent_apps.json`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/stage7_v11_independent_apps.json) from URL + `ScopePolicy` only, with original Uvicorn servers shut down cleanly before held-out sandbox execution (`25 / 25` total checks passing):

| Application | Complexity Scope | Held-Out Standalone Checks | Verified Reconstruction Outcomes |
| :--- | :--- | :---: | :--- |
| **`FreightGrid`** | Coupled `zone == 'eu' and weight_kg % 2 == 0 and subtotal >= 75.0` + SQLite FK shipments | **`6 / 6` Passed** | Passed hit (`eu, weight=4, 80.0`), odd-weight miss, below-`75` miss (`74.99`), wrong-zone miss, `POST /api/shipments`, and `GET /api/shipments` persistence. |
| **`RetailVault`** | Piecewise **`ceiling`** rounding (`30.01 * 0.06 -> 1.81`) + two-sided `[3, 8]` cap + persistence | **`8 / 8` Passed** | Passed `< 30` ineligible, ceiling `30.01 -> 1.81`, tier-2 `120.0 -> 18.0`, `qty=2 -> 409`, `qty=3 -> 200`, `qty=8 -> 200`, `qty=9 -> 409`, and reservation list persistence. |
| **`DocuReview`** | 3-source state guard (`['DRAFT', 'REVIEW', 'ESCALATED'] -> 'PUBLISHED'`) + SQLite folders/docs | **`6 / 6` Passed** | Discovered all three source states (`200 -> PUBLISHED`), rejected `DONE -> 409`, and persisted relational docs via `POST/GET /api/docs`. |
| **`LabQuota`** | Exclusive float `subtotal > 82.5` + **`round_half_up`** tie (`100.05 * 0.10 -> 10.01`) + ledger | **`5 / 5` Passed** | Separated `82.5 -> False` vs `82.51 -> True`, learned exact `round_half_up` tie-breaking (`10.01`), and verified `POST/GET /api/grants` persistence. |
