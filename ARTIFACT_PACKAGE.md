# REVERSE-X v1.1 — Research Artifact Package & Reproducibility Manifest

This document packages the complete research, algorithmic, and software engineering deliverables of **REVERSE-X v1.1** for independent artifact evaluation (`Artifacts Available`, `Artifacts Evaluated — Functional & Reusable`, `Results Reproduced`).

---

## 1. Core Architectural & Algorithmic Components

| Component | Module / Entrypoint | Purpose |
| :--- | :--- | :--- |
| **Orchestration Graph** | [`core/orchestration/graph.py`](core/orchestration/graph.py) | Durable 17-node LangGraph workflow with SQLAlchemy checkpointing |
| **SCARE V3 Controller** | [`core/learning/scare_v3.py`](core/learning/scare_v3.py) | 6-arm contextual EVOI scheduler with anti-starvation & pure-IG fallback |
| **Boundary Discovery** | [`core/learning/boundary_discovery.py`](core/learning/boundary_discovery.py) | Z3 interior probing, binary bisection, two-sided/disjoint bounds |
| **Arithmetic & Rounding** | [`core/learning/arithmetic_inference.py`](core/learning/arithmetic_inference.py) | Exact `Decimal` quantization (`round_half_even`, `round_half_up`, `floor`, `ceiling`, `truncate`), configurable precision, greedy pairwise probe selection |
| **State Explorer** | [`core/learning/state_explorer.py`](core/learning/state_explorer.py) | Multi-source EFSM coverage matrix, reset hooks, open-world `IRUnknown` |
| **Multivariate CEGIS** | [`core/learning/multivariate_inference.py`](core/learning/multivariate_inference.py) | OFAT + covering design, in-slice bisection, ID3 trees, Z3 CEGIS |
| **Safe Codegen & AST Scan** | [`core/synthesis/backend_generator.py`](core/synthesis/backend_generator.py), [`core/security/code_scanner.py`](core/security/code_scanner.py) | FastAPI + SQLAlchemy + React/TS reconstruction scanned statically prior to sandbox execution |

---

## 2. Claim-to-Evidence Reproduction Commands

| Research / Engineering Claim | Reproduction Command | Expected Output Artifact |
| :--- | :--- | :--- |
| **Stage 6: SCARE V3 vs 7 Baselines + 2 Ablations (`36` Unseen Rules, `24` Locked Eval)** | `.venv\Scripts\python.exe scripts\run_stage6_v11_benchmark.py` | [`benchmarks/results/stage6_v11_eval.json`](benchmarks/results/stage6_v11_eval.json) (`SCARE V3` `0.9798 ± 0.0127`, `rnd = 1.00`, `mae = 0.006`) |
| **20-App Equal-Budget ReverseBench (`420` Runs)** | `.venv\Scripts\python.exe scripts\run_reversebench.py` | [`benchmarks/results/BENCHMARK_REPORT.md`](benchmarks/results/BENCHMARK_REPORT.md) (`1.0000` accuracy @ `3.22–3.32` active int) |
| **Stage 7: 5-App Regression Suite (`TicketBox`..`ParcelMesh`)** | `.venv\Scripts\pytest.exe tests\integration\test_final_five_unseen_apps.py -vv` | [`benchmarks/results/live_five_apps_validation.json`](benchmarks/results/live_five_apps_validation.json) (`5/5` apps passing post-shutdown) |
| **Stage 7: 4 Brand-New Independent Apps (`FreightGrid`..`LabQuota`)** | `.venv\Scripts\pytest.exe tests\integration\test_v11_independent_apps.py -vv` | [`benchmarks/results/stage7_v11_independent_apps.json`](benchmarks/results/stage7_v11_independent_apps.json) (`25/25` checks passing post-shutdown) |
| **Security & Prompt-Injection Adversarial Suite** | `.venv\Scripts\pytest.exe tests\integration\test_security_adversarial.py -vv` | `6/6` SSRF, redirect, traversal (`403`), rate limit (`429`), and injection checks |
| **Unit & Engine Invariants** | `.venv\Scripts\pytest.exe tests\unit\ -vv` | All unit tests across config, state machine, boundary, arithmetic, state explorer, multivariate, and SCARE V3 |
| **Live Host LLM & Docker Checkers** | `.venv\Scripts\python.exe scripts\verify_real_llm.py ; .venv\Scripts\python.exe scripts\verify_docker_sandbox.py` | [`real_llm_verification.json`](benchmarks/results/real_llm_verification.json), [`docker_isolation_verification.json`](benchmarks/results/docker_isolation_verification.json) |
| **UI Demonstration Video Capture** | `.venv\Scripts\python.exe scripts\record_demo.py` | [`docs/assets/reversex_v11_demo.webm`](docs/assets/reversex_v11_demo.webm) |

---

## 3. Architecture, Diagrams & Visual Assets Included

- **Architecture & Design Docs:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md), [`docs/HLD.md`](docs/HLD.md), [`docs/LLD.md`](docs/LLD.md), [`docs/THREAT_MODEL.md`](docs/THREAT_MODEL.md), [`docs/REQUIREMENTS.md`](docs/REQUIREMENTS.md)
- **Visual Diagrams & Demo:**
  - [`docs/assets/architecture-overview.svg`](docs/assets/architecture-overview.svg)
  - [`docs/assets/component-flow.svg`](docs/assets/component-flow.svg)
  - [`docs/assets/database-er.svg`](docs/assets/database-er.svg)
  - [`docs/assets/langgraph-workflow.svg`](docs/assets/langgraph-workflow.svg)
  - [`docs/assets/job-lifecycle.svg`](docs/assets/job-lifecycle.svg)
  - [`docs/assets/reversebench-chart.svg`](docs/assets/reversebench-chart.svg)
  - [`docs/assets/reversex_v11_demo.webm`](docs/assets/reversex_v11_demo.webm)

---

## 4. Honest Host Constraints & Explicit Non-Claims

- Live external LLM inference and local Ollama execution are **BLOCKED** on this validation host (`BLOCKED_NO_API_KEY`, `BLOCKED_HOST_UNAVAILABLE`); simulated loopback HTTP tests are strictly segregated from real-model claims.
- Live Docker kernel namespace/cgroup isolation is **BLOCKED** on this non-admin Windows host (`BLOCKED_NO_DOCKER_DAEMON`); production public deployment remains gated (`public_deployment_allowed: false`).
