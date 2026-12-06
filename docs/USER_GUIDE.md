# User & Developer Guide — REVERSE-X

## 1. Analyzing an Authorized Target via Dashboard
1. Start the backend (`uvicorn apps.api.main:app --port 8000`) and dashboard (`npm run dev` in `apps/dashboard`).
2. Open `http://localhost:5173`.
3. In **Overview**, enter a Project Name, an explicitly authorized Target URL, page/action budgets, and check *Allow controlled local benchmark loopback* only for local test targets.
4. Click **Register Project**, then **Run Analysis**.
5. Monitor live progress across the 6 workspaces:
   - **Live Reverse Eng.:** Pages discovered, actions executed, API endpoint inventory, WebSocket stream, and interactive React Flow state transition graph.
   - **SCARE Intelligence:** Recharts entropy-reduction plot, learned business rules with evidence references, and explicitly flagged `unresolved` items.
   - **Reconstruction:** Static AST safety scan badge and Monaco Editor over the generated FastAPI + SQLAlchemy + React/TypeScript files.
   - **Verification:** Initial vs. final differential match rate and counterexample repair log.
   - **Export & Evidence:** Download the standalone `.zip` bundle and inspect the Behavioral IR JSON.

## 2. Running a Reconstructed Project Standalone
Unzip the exported archive and start the reconstructed backend without the original target running:
```powershell
cd backend
uvicorn main:app --host 127.0.0.1 --port 8001
```
And start the reconstructed frontend:
```powershell
cd frontend
npm install
npm run dev
```

## 3. Running ReverseBench
```powershell
.\.venv\Scripts\python.exe scripts\run_reversebench.py
```
Outputs are written to `benchmarks/results/raw_results.jsonl`, `benchmarks/results/summary.csv`, and `benchmarks/results/BENCHMARK_REPORT.md`.
