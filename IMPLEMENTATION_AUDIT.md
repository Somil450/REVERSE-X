# REVERSE-X — Critical Implementation Audit (Stage A)

**Audit Method:** Direct file-by-file source inspection and runtime verification of every module in `core/`, `adapters/`, `apps/`, `benchmarks/`, `workers/`, and `tests/`. Existing claims in `README.md`, `DEVELOPMENT_STATUS.md`, and `benchmarks/results/BENCHMARK_REPORT.md` were treated as unverified until confirmed against source lines.

---

## 1. Executive Summary

While REVERSE-X implements genuine Playwright discovery, network correlation, Z3/IG scoring, FastAPI/SQLAlchemy/React synthesis, and an isolated subprocess verifier, a critical code audit revealed **10 concrete engineering, algorithmic, benchmark, and security deficiencies** that prevent the current repository from meeting production/research standards without remediation.

| Severity | Finding | Primary File(s) |
| :--- | :--- | :--- |
| **CRITICAL** | Production `AnalysisExecutionService` bypasses `ReverseXWorkflowRunner` (17-node LangGraph) and hardcodes an imperative pipeline | [core/orchestration/service.py](core/orchestration/service.py#L167-L383), [core/orchestration/graph.py](core/orchestration/graph.py#L611-L676) |
| **CRITICAL** | `LLM_PROVIDER` defaults to `"mock"`, `build_llm_provider()` silently falls back to `MockLLMProvider` for `anthropic`/`google`, and `LangChainChatProvider` guesses token counts heuristically | [core/config.py](core/config.py#L30), [adapters/llm/providers.py](adapters/llm/providers.py#L128-L207) |
| **CRITICAL** | `HypothesisGenerator` and `BoundedRepairEngine` rely on small hardcoded template lists matching the 10 benchmark apps; fail on unseen business formulas | [core/hypotheses/generator.py](core/hypotheses/generator.py#L131-L221), [core/repair/repair_engine.py](core/repair/repair_engine.py#L23-L105) |
| **CRITICAL** | ReverseBench methodology flaws: `aalpy_active` ignores `budget` and makes extra uncounted calls; `llm_only` just picks `hyps[0]`; `catalog.py` hardcodes `semantic_relevance` (`0.9` on `60, 120`); all 10 apps are stateless single-POST endpoints | [benchmarks/runner.py](benchmarks/runner.py#L110-L195), [benchmarks/apps/catalog.py](benchmarks/apps/catalog.py#L224-L404) |
| **HIGH** | SSRF bypass via DNS-resolved private/loopback hostnames (e.g. `localtest.me`) and HTTP `3xx` redirects; `httpx` probe clients do not re-validate redirects | [core/security/policy.py](core/security/policy.py#L38-L94), [core/orchestration/service.py](core/orchestration/service.py#L279-L281) |
| **HIGH** | Security modules (`SlidingWindowRateLimiter`, `fence_untrusted_text`, `SecurityAuditLogger`) exist in `core/security/guardrails.py` but are not wired into `apps/api` or LLM calls; no Docker sandbox runner exists | [core/security/guardrails.py](core/security/guardrails.py#L1-L82), [core/verification/sandbox.py](core/verification/sandbox.py#L26-L107) |
| **HIGH** | `FastAPIBackendGenerator` maps all CRUD endpoints to a single `default_orm_cls`, drops `state_guard`/`flat_fee`/`expression` rules, and uses regex parsing over `repr()` strings | [core/synthesis/backend_generator.py](core/synthesis/backend_generator.py#L26-L233) |
| **MEDIUM** | `ReactFrontendGenerator` binds every UI button to `ENDPOINTS[0]` instead of correlated endpoints from `network_report.correlations` | [core/synthesis/frontend_generator.py](core/synthesis/frontend_generator.py#L292-L299) |
| **MEDIUM** | `AnalysisExecutionService._workspaces` and `MemorySaver` checkpoints live strictly in RAM and are lost on API restart | [core/orchestration/service.py](core/orchestration/service.py#L81), [core/orchestration/graph.py](core/orchestration/graph.py#L100) |
| **MEDIUM** | Zero frontend tests (`apps/dashboard`) and zero adversarial security tests (DNS SSRF, redirect SSRF, prompt injection, auth boundaries) | [tests/](tests) |

---

## 2. Detailed File-Level Findings

### 2.1 Placeholder & Disconnected LangGraph Nodes
- [core/orchestration/graph.py](core/orchestration/graph.py#L611-L676): Nodes 12–17 (`code_synthesis`, `sandbox_execution`, `differential_verification`, `code_repair`, `artifact_export`) emit placeholder dicts (`{"status": "deferred_to_stage_8_10"}`, `{"healthy": True, "mode": "no_sandbox_hook"}`, `{"match_rate": 1.0, "counterexamples": []}`) whenever hooks are omitted.
- [core/orchestration/graph.py](core/orchestration/graph.py#L422-L436): `_node_browser_execution` in `scare_probe` mode only calls `browser.snapshot()` without dispatching `exp.inputs` to the target endpoint.
- [core/orchestration/service.py](core/orchestration/service.py#L167-L383): Production execution bypasses `ReverseXWorkflowRunner` entirely.
- [core/orchestration/graph.py](core/orchestration/graph.py#L100): Checkpointer is `MemorySaver()` (in-memory only); DB `checkpoints` table in [adapters/database/models.py](adapters/database/models.py#L96-L108) is never written by `AnalysisExecutionService`.

### 2.2 Mock LLM Usage & Missing Real Provider Verification
- [core/config.py](core/config.py#L30): `llm_provider = "mock"` by default.
- [adapters/llm/providers.py](adapters/llm/providers.py#L172-L207): Only `ollama` and `openai` have LangChain branches (under optional extras not installed in `.venv`); `anthropic` and `google` silently fall back to `MockLLMProvider`.
- [adapters/llm/providers.py](adapters/llm/providers.py#L128-L139): Token counts are approximated via `len(text) // 4` rather than reading LangChain `AIMessage.usage_metadata`.
- **Host Blocker Observed:** Verified via environment check that `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `GEMINI_API_KEY`, `OLLAMA_HOST` are unset (`False`), and `ollama` binary is absent on both Windows and WSL2.

### 2.3 Hardcoded Business Rules & Benchmark-Specific Logic
- [core/hypotheses/generator.py](core/hypotheses/generator.py#L131-L221): `_template_hypotheses` hardcodes exact benchmark discount rates (`10%`, `$100->$15`, `$50->10%`, `50->5%/100->15%`), inventory caps `(3, 5, 10, 20)`, and state guards (`DRAFT/PENDING`), returning `[]` for unseen domains and passing `observations=[]` at [core/orchestration/service.py](core/orchestration/service.py#L259).
- [core/repair/repair_engine.py](core/repair/repair_engine.py#L23-L105): `_synthesize_rule_from_counterexamples` searches a fixed 12-item candidate list rather than fitting continuous/piecewise parameters or state guards from observed counterexamples.
- [core/synthesis/backend_generator.py](core/synthesis/backend_generator.py#L26-L70): `_extract_rule_code` uses fragile regexes on `repr()` strings and ignores `state_guard`, `flat_fee`, and `expression` rules; all CRUD routes bind to `default_orm_cls` instead of matching entities per path.
- [core/synthesis/frontend_generator.py](core/synthesis/frontend_generator.py#L292-L299): Every UI button invokes `ENDPOINTS[0]` regardless of which endpoint correlated with that control.

### 2.4 Benchmark Methodology Flaws (Stage D Target)
- [benchmarks/runner.py](benchmarks/runner.py#L110-L113): `llm_only` never calls any LLM—it deterministically selects `hyps[0]`.
- [benchmarks/runner.py](benchmarks/runner.py#L139-L164): `aalpy_active` ignores `budget` during `run_Lstar` + `RandomWalkEqOracle` (`118.40` mean steps) and then issues `budget` additional uncounted HTTP calls to fit `hyps`.
- [benchmarks/apps/catalog.py](benchmarks/apps/catalog.py#L224): Hardcodes `semantic_relevance=0.9 if v in (60, 120) else 0.3`—embedding oracle knowledge of separating thresholds directly into the benchmark probes!
- [benchmarks/apps/catalog.py](benchmarks/apps/catalog.py#L280-L360): All 10 apps are stateless single-POST calculators; no persistent multi-step workflows, relational foreign keys, roles, async jobs, or concurrent session tests exist.
- [benchmarks/runner.py](benchmarks/runner.py#L279-L297): Aggregates `dev`, `val`, and `eval` splits into a single table instead of reporting held-out `eval` metrics separately.

### 2.5 Security & Isolation Weaknesses
- [core/security/policy.py](core/security/policy.py#L58-L84): Does not resolve hostnames via `socket.getaddrinfo()`, leaving DNS-to-private-IP (`localtest.me` → `127.0.0.1`) and HTTP `301`/`302` redirect SSRF vectors open.
- [core/security/guardrails.py](core/security/guardrails.py#L55-L82): `SlidingWindowRateLimiter` and `fence_untrusted_text` are unused in API routes and LLM prompts.
- [core/verification/sandbox.py](core/verification/sandbox.py#L26-L107): Subprocess runner only scrubs env vars; no Docker container runner (`--network none`, `--read-only`, `--cap-drop=ALL`, `--user`, CPU/memory/PID limits) is implemented. Note: `docker` daemon is also absent on this host.

---

## 3. Remediation Plan (Stages B–H)

1. **Stage B:** Wire full LangChain structured/usage-metadata tracking + Anthropic/Google/Ollama/OpenAI-compatible support, integrate `ReverseXWorkflowRunner` directly into `AnalysisExecutionService` with DB-backed checkpoints, and execute live LangChain + LangGraph tests against a real local OpenAI-compatible HTTP endpoint (while transparently recording any missing external key/Ollama daemon).
2. **Stage C:** Diagnose `1.90` vs `2.00` IG behavior, replace fixed $\lambda$ with **uncertainty-decayed adaptive semantic weighting** ($\lambda_{\text{eff}} = \lambda_0 \cdot \text{uncertainty\_ratio}$ or tie-breaker scaling), add **open-ended hypothesis fitting** from observed `(x, y)` pairs (piecewise/linear/cap/state-guard induction + LLM proposals) without benchmark-specific templates, and run controlled ablations.
3. **Stage D & E:** Fix benchmark accounting (strict identical budgets across all 7 methods, zero `semantic_relevance` leakage, real `llm_only` inference from passive observations, counted resets, separate `dev`/`val`/`eval` reporting) and expand ReverseBench to **20 applications** including multi-endpoint stateful workflows, relational data, roles, async jobs, and concurrent sessions.
4. **Stage F:** Build a completely independent unseen multi-endpoint application (never used in development or templates) and run full autonomous discovery → SCARE → synthesis → verification → repair → export → original shutdown → standalone verification.
5. **Stage G:** Implement DNS-resolved IP SSRF defense, redirect validation, API rate limiting, prompt-injection fencing in LLM calls, `DockerSandboxRunner` (with hardened flags), and adversarial security tests.
6. **Stage H:** Re-run full verification suite and produce all 7 audit/research deliverables + updated `README.md` and `DEVELOPMENT_STATUS.md`.
