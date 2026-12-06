# Database Entity-Relationship Diagram — REVERSE-X

```mermaid
erDiagram
    PROJECTS ||--o{ ANALYSIS_JOBS : owns
    PROJECTS ||--o{ SCOPE_POLICIES : enforces
    ANALYSIS_JOBS ||--o{ JOB_EVENTS : logs
    ANALYSIS_JOBS ||--o{ CHECKPOINTS : saves
    ANALYSIS_JOBS ||--o{ EVIDENCE_RECORDS : collects
    ANALYSIS_JOBS ||--o{ HYPOTHESES : generates
    ANALYSIS_JOBS ||--o{ EXPERIMENTS : schedules
    ANALYSIS_JOBS ||--o{ BEHAVIORAL_IRS : produces
    ANALYSIS_JOBS ||--o{ RECONSTRUCTION_ARTIFACTS : builds
    ANALYSIS_JOBS ||--o{ VERIFICATION_RUNS : executes
    EXPERIMENTS ||--o| EVIDENCE_RECORDS : yields
    VERIFICATION_RUNS ||--o{ COUNTEREXAMPLES : finds

    PROJECTS {
        string id PK
        string name
        string target_url
        string description
        datetime created_at
        datetime updated_at
    }

    SCOPE_POLICIES {
        string id PK
        string project_id FK
        json allowed_domains
        json allowed_methods
        boolean allow_local_benchmark
        int max_pages
        int max_actions
        int max_experiments
        int max_llm_tokens
    }

    ANALYSIS_JOBS {
        string id PK
        string project_id FK
        string status
        string current_node
        int actions_executed
        int experiments_executed
        int llm_tokens_used
        string error_message
        datetime created_at
        datetime updated_at
    }

    JOB_EVENTS {
        string id PK
        string job_id FK
        string from_status
        string to_status
        string event_type
        json payload
        datetime created_at
    }

    CHECKPOINTS {
        string id PK
        string job_id FK
        string node_name
        int step_index
        json state_snapshot
        datetime created_at
    }

    EVIDENCE_RECORDS {
        string id PK
        string job_id FK
        string kind
        string epistemic_status
        string payload_hash
        json payload
        datetime created_at
    }

    HYPOTHESES {
        string id PK
        string job_id FK
        string rule_target
        string status
        float weight
        json candidate_model
        datetime created_at
    }

    EXPERIMENTS {
        string id PK
        string job_id FK
        float info_gain
        float score
        json action_spec
        string outcome_evidence_id FK
        datetime created_at
    }

    BEHAVIORAL_IRS {
        string id PK
        string job_id FK
        int version
        json ir_document
        datetime created_at
    }

    RECONSTRUCTION_ARTIFACTS {
        string id PK
        string job_id FK
        string target_layer
        string output_path
        boolean build_passed
        datetime created_at
    }

    VERIFICATION_RUNS {
        string id PK
        string job_id FK
        int repair_iteration
        int total_traces
        int passed_traces
        float match_rate
        datetime created_at
    }

    COUNTEREXAMPLES {
        string id PK
        string verification_run_id FK
        string rule_id
        json trace_input
        json expected_output
        json actual_output
        boolean resolved
    }
```
