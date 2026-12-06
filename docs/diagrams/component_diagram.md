# Component Diagram — REVERSE-X

```mermaid
flowchart TB
    subgraph Presentation["Presentation and Control Plane"]
        UI["Dashboard (React + TS + React Flow + Monaco)"]
        API["FastAPI Control Plane (REST + WebSocket)"]
    end

    subgraph Security["Security Boundary"]
        Policy["Security Policy Engine (Allowlist + SSRF + Redaction)"]
    end

    subgraph Orchestration["Orchestration Plane"]
        JobSM["Job State Machine and Budget Manager"]
        LG["LangGraph 17-Node Workflow Engine"]
        CP["Checkpoint Persistence"]
    end

    subgraph Observation["Observation Plane"]
        Browser["Playwright and CDP Worker"]
        Discovery["UI Discovery Engine (BFS / DFS / Hash)"]
        Network["Network and API Intelligence"]
    end

    subgraph Intelligence["Inference and SCARE Plane"]
        Evidence["Immutable Evidence Store"]
        Behavior["Behavioral Inference (AALpy + EFSM)"]
        Hypotheses["Hypothesis Generator (LLM + Templates)"]
        IG["IG Experiment Selector"]
        Z3["Z3 Constraint Solver"]
    end

    subgraph Synthesis["Reconstruction and Verification Plane"]
        BackendGen["Backend Synthesizer (FastAPI)"]
        DBGen["Persistence Synthesizer (SQLAlchemy + Alembic)"]
        FrontendGen["Frontend Synthesizer (React + TS)"]
        Sandbox["Isolated Sandbox Runner"]
        Verifier["Differential Verifier and Repair"]
        Exporter["Artifact Export Service"]
    end

    UI <-->|"HTTP / WS"| API
    API --> Policy
    API --> JobSM
    JobSM --> LG
    LG --> CP
    LG --> Policy
    Policy --> Browser
    Browser --> Discovery
    Browser --> Network
    Discovery --> Evidence
    Network --> Evidence
    Evidence --> Behavior
    Evidence --> Hypotheses
    Behavior --> IG
    Hypotheses --> IG
    Z3 --> Hypotheses
    IG -->|"Selected Probe"| Policy
    Behavior --> BackendGen
    Behavior --> DBGen
    Behavior --> FrontendGen
    BackendGen --> Sandbox
    DBGen --> Sandbox
    FrontendGen --> Sandbox
    Sandbox --> Verifier
    Browser -->|"Original Traces"| Verifier
    Verifier -->|"Counterexamples"| Hypotheses
    Behavior --> Exporter
    Sandbox --> Exporter
```
