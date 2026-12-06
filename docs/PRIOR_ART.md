# Prior Art Analysis — REVERSE-X

This document examines established research systems, open-source frameworks, and engineering references relevant to autonomous black-box behavioral reverse engineering, active automata learning, API fuzzing, and software reconstruction.

All licenses below were verified against official project repositories/publications prior to design decisions. No external code has been copied verbatim; any future library integration must adhere strictly to its license terms.

---

## 1. Summary Matrix

| System / Project | Primary Domain | License | Core Technique | Key Strengths | Key Limitations for REVERSE-X |
| :--- | :--- | :--- | :--- | :--- | :--- |
| **AALpy** | Active & passive automata learning (Python) | **MIT** | $L^*$, $L^\#$, $k$-tails, stochastic & MDP learning | Native Python, clean Mealy/Moore/DFA/MDP abstractions, fast equivalence oracles | Assumes a pre-defined finite input alphabet and reliable reset; lacks semantic UI/API discovery, constraint/data rule synthesis, and full-stack code generation |
| **LearnLib** | Active automata learning framework (Java) | **Apache-2.0** | $L^*$, TTT, Kearns–Vazirani, tree/table learners | Battle-tested formal algorithms, rich equivalence oracles (W-method, Wp-method, random walk) | JVM ecosystem; models control-flow alphabets rather than rich HTTP JSON schemas, relational persistence, or frontend DOM semantics |
| **ALEX** | Web & REST active learning tool (Java/Angular) | **Apache-2.0** | Built on LearnLib + Selenium browser/HTTP symbols | Demonstrates mapping web UI actions & REST calls into abstract LearnLib symbols | Requires manual symbol/action engineering by the user; does not autonomously discover UIs, generate competing business-logic hypotheses, or reconstruct standalone apps |
| **Microsoft RESTler** | Stateful REST API fuzzing (Python/F#) | **MIT** | OpenAPI parsing + producer-consumer dependency inference + stateful fuzzing | Discovers multi-step API request dependencies from specs and response feedback | Requires an existing OpenAPI/Swagger spec; targets crash/security bug discovery rather than reconstructing business rules, frontend UI, or persistence |
| **Konure** | Active learning for DB-backed apps (PLDI '19) | Academic research | Active black-box input/DB observation to synthesize relational domain models | Infers data-dependent application models over relational state without original source code | Assumes direct visibility/control over database queries/contents; does not perform autonomous browser UI discovery, network correlation, or modern React/FastAPI reconstruction |
| **Agentic Automata Learning** | LLM-based active environment inference | Academic research (arXiv) | ReAct-style LLM agents issuing membership & equivalence queries | Shows LLMs can leverage semantic priors when paired with explicit state-tracking scaffolds | Demonstrates that raw LLMs fail long-horizon $L^*$ execution, issue redundant queries, and struggle to integrate counterexamples without formal algorithmic scaffolding |
| **LangGraph** | Stateful agent workflow orchestration (Python) | **MIT** | Typed state graphs, conditional edges, durable checkpointing | Explicit control flow, human-in-the-loop interrupts, persistence, deterministic/LLM hybrid nodes | Orchestration substrate only; supplies no domain algorithms for DOM discovery, active learning, or verification |
| **Playwright** | Cross-browser automation & CDP (Node/Python) | **Apache-2.0** | Out-of-process browser control, accessibility tree, network interception, CDP | Reliable auto-waiting, network request/response hooks, storage & WebSocket inspection | Execution driver only; does not plan exploration, model state machines, or synthesize software |
| **Ghidra** | Binary/bytecode static & decompilation suite | **Apache-2.0** | Disassembly, P-Code IR, decompilation, extensible loader/analyzer APIs | Reference architecture for IR-centric multi-target analysis (native binaries, DEX/bytecode) | Designed for static white-box binary/bytecode inspection, whereas current REVERSE-X targets authorized live black-box web/API systems; informs future extension interfaces |

---

## 2. Detailed Prior-Art Review

### 2.1 Active Automata Learning: AALpy, LearnLib, and ALEX
Classic active automata learning (Angluin's $L^*$ and modern successors such as TTT and $L^\#$) models a black-box System Under Learning (SUL) as a Deterministic Finite Automaton (DFA), Moore machine, or Mealy machine via **Membership Queries** (reset + input sequence -> output sequence) and **Equivalence Queries** (approximated via conformance testing such as W-method or random walk).

- **AALpy (TU Graz, MIT License)** provides an accessible Python implementation supporting deterministic, non-deterministic, and stochastic systems. It is directly compatible with REVERSE-X's Python core and serves both as an integrable deterministic learner for finite-control fragments and as a baseline in ReverseBench.
- **LearnLib (TU Dortmund, Apache-2.0)** sets the formal algorithmic gold standard in Java, and **ALEX (Apache-2.0)** proved that LearnLib can drive Selenium browsers and HTTP APIs to learn web application models.
- **Fundamental limitation:** Both AALpy and ALEX require a manually curated **abstract input alphabet** (e.g., `login_valid`, `add_item_A`) and an explicit **reset oracle**. Real-world web applications expose dynamic DOMs, continuous/structured form payloads (numbers, quantities, coupons, dates), hidden preconditions, and persistent database side effects that violate finite-alphabet assumptions.

### 2.2 Stateful API Analysis: Microsoft RESTler
**Microsoft RESTler (MIT License)** analyzes OpenAPI specifications to infer producer-consumer relationships (e.g., `POST /orders` yields an `orderId` consumed by `GET /orders/{id}`), dynamically building request sequences.
- **Relevance:** Demonstrates deterministic schema-driven dependency graph construction and dynamic resource-ID tracking across HTTP calls.
- **Limitation:** RESTler assumes an OpenAPI specification already exists and focuses on finding 500s or security violations, whereas REVERSE-X must often *infer* the OpenAPI spec from browser-observed traffic and synthesize the underlying business rules (e.g., pricing formulas, inventory decrements, state guards).

### 2.3 Database-Backed Behavioral Synthesis: Konure
**Konure (Shen & Rinard, PLDI '19)** actively interacts with applications backed by relational databases, inferring a high-level relational model capable of regenerating cleaner implementations.
- **Relevance:** Directly inspires REVERSE-X's separation between observed behavior and synthesized persistence/logic, as well as bounded-data active experimentation.
- **Limitation:** Konure observes SQL/DB traffic directly at the database boundary. In black-box web reverse engineering, the database is completely hidden behind the HTTP API and browser UI; persistence relationships must instead be inferred from cross-request observable state and restart persistence tests.

### 2.4 Agentic Automata Learning
Recent benchmarks evaluating LLM agents on DFA inference reveal a crucial empirical finding: **frontier LLMs exhibit a "knowing vs. executing" gap**. While LLMs recognize $L^*$ concepts and bring valuable semantic intuition (guessing what a button or parameter likely means), pure LLM agents:
1. Issue redundant or uninformative queries,
2. Fail to systematically track counterexamples over long horizons, and
3. Hallucinate transitions unsupported by observations.

This directly motivates REVERSE-X's hybrid design: **never rely on unguided LLM reasoning for state tracking or model verification**. Use formal graph/automata/constraint engines for bookkeeping and verification, and restrict LLMs to structured hypothesis proposal, semantic labeling, and complex rule synthesis backed by executable falsification.

### 2.5 Future Software Extensions Reference: Ghidra
**Ghidra (Apache-2.0)** separates front-end target loaders and instruction lifters from a unified **Intermediate Representation (P-Code)** and downstream analysis passes. REVERSE-X adopts an analogous architectural separation via `BehavioralIR` and pluggable `TargetAdapter` / `ArtifactGenerator` interfaces so future extensions (Android apps, desktop UI automation, bytecode/binary inspection) can emit evidence into the same Behavioral IR without rewriting the inference or verification pipelines.

---

## 3. Licensing & Reuse Policy

- **Core dependencies planned:** Python ecosystem packages with permissive licenses (MIT, BSD, Apache-2.0, PSF) including FastAPI (MIT), Pydantic (MIT), SQLAlchemy (MIT), LangChain/LangGraph (MIT), Playwright (Apache-2.0), AALpy (MIT), NetworkX (BSD-3-Clause), Z3 (MIT), NumPy/SciPy (BSD-3-Clause), React/Vite/Tailwind (MIT).
- **No GPL/AGPL copyleft dependencies** will be introduced into core runtime modules without explicit review.
- **No proprietary/benchmark code leakage:** Benchmark target apps in ReverseBench are authored cleanly in-house as controlled synthetic targets.
