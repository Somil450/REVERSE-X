# Sequence Diagrams — REVERSE-X

## 1. End-to-End Discovery, SCARE Learning, and Verification

```mermaid
sequenceDiagram
    actor User
    participant API as FastAPI Control Plane
    participant Policy as Security Policy Engine
    participant LG as LangGraph Workflow
    participant PW as Playwright / CDP Worker
    participant EV as Evidence Store
    participant SCARE as SCARE Engine
    participant Synth as Reconstruction Engine
    participant SB as Isolated Sandbox
    participant Target as Authorized Target App

    User->>API: POST /api/v1/projects & /jobs (target_url, policy)
    API->>Policy: Validate domain allowlist, SSRF, budgets
    Policy-->>API: Approved (Job VALIDATING -> EXPLORING)
    API->>LG: Start workflow with checkpointing

    loop Discovery Budget
        LG->>PW: Discover pages & interactive controls
        PW->>Target: Navigate & inspect DOM / A11y / Network
        Target-->>PW: HTML, DOM, API responses
        PW->>Policy: Redact secrets & fence untrusted text
        Policy->>EV: Persist EvidenceRecords
    end

    LG->>SCARE: Build initial Behavioral IR & competing hypotheses
    loop Until Stopping Condition
        SCARE->>SCARE: Compute cost-aware IG(e) over surviving hypotheses
        SCARE->>Policy: Request approval for probe e*
        Policy->>PW: Execute permitted probe e*
        PW->>Target: Perform UI/API action
        Target-->>PW: Observed response & new state
        PW->>EV: Store experiment outcome
        SCARE->>SCARE: Falsify contradicted models & update Behavioral IR
    end

    LG->>Synth: Synthesize FastAPI + SQLAlchemy + React/TS
    Synth->>SB: Build & launch in isolated sandbox
    SB-->>Synth: Healthy sandbox URL

    loop Bounded Differential Repair
        LG->>SB: Replay held-out/differential trace
        LG->>PW: Replay same trace on original target
        LG->>LG: Normalize dynamic fields & compare
        alt Mismatch found
            LG->>EV: Record Counterexample
            LG->>SCARE: Refine rule / Behavioral IR
            LG->>Synth: Patch affected module & re-test regressions
        else All traces pass
            LG->>API: Mark COMPLETED & package export bundle
        end
    end
```
