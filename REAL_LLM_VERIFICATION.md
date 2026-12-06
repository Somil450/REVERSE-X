# Real LLM Execution Verification (Stage 3)

This report strictly separates mock, simulated HTTP wire-protocol, actual local daemon, and external cloud LLM tests produced by [`scripts/verify_real_llm.py`](file:///c:/Users/anand/REVERSE-X/scripts/verify_real_llm.py) ([`benchmarks/results/real_llm_verification.json`](file:///c:/Users/anand/REVERSE-X/benchmarks/results/real_llm_verification.json)) and [`tests/integration/test_langchain_real_provider.py`](file:///c:/Users/anand/REVERSE-X/tests/integration/test_langchain_real_provider.py).

## 1. Clear Execution Tier Separation

| Tier | Description | Host Status | Measured Metrics / Behavior |
| :--- | :--- | :---: | :--- |
| **1. Mock Provider (`MockLLMProvider`)** | Deterministic in-memory fixture response (`llm_provider="mock"`). | **PASSED** | `tokens=11`, `latency_ms=0.08` (used only in isolated unit tests, never for real model claims). |
| **2. Simulated HTTP Wire Server (OpenAI & Ollama)** | Real LangChain `BaseChatModel` subclasses (`HttpOpenAICompatChatModel`, `HttpOllamaChatModel`) sending HTTP POST requests over loopback to `/v1/chat/completions` & `/api/chat`, plus HTTP 500 error testing. | **PASSED** | OpenAI wire: `53` tokens, `887.62 ms`; Ollama wire: `60` tokens, `720.98 ms`; full LangGraph workflow E2E tests consumed `77`–`210` tokens across OpenAI/Ollama HTTP schemas; HTTP 500 raised `HTTPStatusError` cleanly with **zero silent mock fallback**. |
| **3. Actual Local Model (`Ollama` Daemon)** | Live call to `OLLAMA_BASE_URL` (`http://localhost:11434/api/chat`). | **BLOCKED (Host)** | `ConnectError` / timeout — `ollama` binary is absent on Windows & WSL2; `Win32_VideoController` reports `Intel(R) Iris(R) Xe Graphics` (`nvidia-smi` absent) with `15.65 GB` RAM; non-admin `winget` install stalled at `0 B` and CDN download throughput measured `~74 KB/s` vs `2.02 GB` `OllamaSetup.exe`. |
| **4. Actual External Provider (OpenAI / Anthropic / Google)** | Live inference via external API key. | **BLOCKED (Host)** | `OPENAI_API_KEY`, `ANTHROPIC_API_KEY`, `GOOGLE_API_KEY`, `GEMINI_API_KEY`, `OLLAMA_HOST`, `OPENROUTER_API_KEY`, and `GROQ_API_KEY` are unset; `build_llm_provider` raises `ValidationError` rather than falling back to mocks. |

## 2. Fail-Closed Guarantees Verified

- [`adapters/llm/providers.py`](file:///c:/Users/anand/REVERSE-X/adapters/llm/providers.py) rejects missing credentials (`ValidationError`) and missing optional provider packages (`RuntimeError`) unconditionally.
- HTTP transport errors (`HTTPStatusError`) and malformed JSON outputs propagate cleanly into `call_history` error telemetry without silent mock substitution or credential leakage.
- Full E2E reconstruction tests in Stages 1 and 4 executed real HTTP `/v1/chat/completions` turns against local loopback OpenAI-compatible wire endpoints alongside `induce_hypotheses_from_observations` and `BoundaryDiscoveryEngine` (confirming `180` tokens consumed in `test_e2e_unseen_reconstruction.py`), while live external/Ollama model quality benchmarking awaits a host with Ollama or API keys configured.
