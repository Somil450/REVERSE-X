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

## 3. Final Live Validation — Five Independent Unseen Applications (`llm_provider="mock"`)

Verified in [`tests/integration/test_final_five_unseen_apps.py`](file:///c:/Users/anand/REVERSE-X/tests/integration/test_final_five_unseen_apps.py) -> [`benchmarks/results/live_five_apps_validation.json`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/live_five_apps_validation.json) against five newly authored applications after shutting down each original Uvicorn server (no code modifications to the frozen v1.0 engine):

| Application | Held-Out Standalone Result | Verified Behavior & Honest Failures |
| :--- | :---: | :--- |
| **`TicketBox`** | **`6 / 8` Passed** | Passed `<44.99`, `=45.0`, `>=135.0`, `qty=4`, `qty=7 (409)`, `GET /api/tickets/hold`. **Failed:** `quote_floor_134.99_6.74` (`round_2dp` generated instead of `floor_2dp` -> `6.75`), `hold_min_qty_1_409` (`inventory_cap` missed lower `min_qty=2`), tier-2 cutoff localized to `127.5` (`1` unknown). |
| **`MediSlot`** | **`4 / 4` Passed** | Exact reconstruction of `threshold_discount(min_spend=98.0, inclusive=True, discount_amount=14.5)` + DB visit persistence. |
| **`CloudQuota`** | **`4 / 5` Passed** | Passed `IN_PROGRESS -> 200`, `DRAFT -> 409`, `POST/GET /api/allocations`. **Failed:** `promote_review_200` (`state_guard` recovered `allowed_from: ['IN_PROGRESS']`, omitting `'REVIEW'`). |
| **`FinSplit`** | **`4 / 4` Passed** | Learned `threshold_discount(min_spend=92.5078, inclusive=True, rate=0.11)`, separating exclusive `92.5 -> False` from `92.51 -> True` + transfer persistence. |
| **`ParcelMesh`** | **Unsupported (`coupled_rule_reconstructed: false`)** | Honest scope boundary: 3-way coupled string/modulo/threshold rule (`zone == 'intl' and weight_kg % 2 == 1 and subtotal < 100`) is outside 1D scalar induction. |
