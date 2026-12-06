# Analysis Job Lifecycle Diagram — REVERSE-X

```mermaid
stateDiagram-v2
    [*] --> CREATED
    CREATED --> VALIDATING : start_job
    CREATED --> CANCELLED : cancel

    VALIDATING --> EXPLORING : scope_approved
    VALIDATING --> NEEDS_REVIEW : ambiguous_scope
    VALIDATING --> FAILED : policy_rejected
    VALIDATING --> CANCELLED : cancel

    EXPLORING --> LEARNING : discovery_complete
    EXPLORING --> PAUSED : pause
    EXPLORING --> NEEDS_REVIEW : consequential_action
    EXPLORING --> FAILED : fatal_error
    EXPLORING --> CANCELLED : cancel

    LEARNING --> RECONSTRUCTING : learning_converged
    LEARNING --> EXPLORING : missing_surface
    LEARNING --> PAUSED : pause
    LEARNING --> NEEDS_REVIEW : needs_authorization
    LEARNING --> FAILED : fatal_error
    LEARNING --> CANCELLED : cancel

    RECONSTRUCTING --> VERIFYING : build_succeeded
    RECONSTRUCTING --> PAUSED : pause
    RECONSTRUCTING --> NEEDS_REVIEW : unresolved_critical_rule
    RECONSTRUCTING --> FAILED : build_failed_fatal
    RECONSTRUCTING --> CANCELLED : cancel

    VERIFYING --> COMPLETED : equivalence_verified_or_bounded_export
    VERIFYING --> LEARNING : counterexample_requires_probe
    VERIFYING --> RECONSTRUCTING : repair_code
    VERIFYING --> PAUSED : pause
    VERIFYING --> NEEDS_REVIEW : repair_exhausted
    VERIFYING --> FAILED : sandbox_fatal
    VERIFYING --> CANCELLED : cancel

    PAUSED --> VALIDATING : resume
    PAUSED --> EXPLORING : resume
    PAUSED --> LEARNING : resume
    PAUSED --> RECONSTRUCTING : resume
    PAUSED --> VERIFYING : resume
    PAUSED --> CANCELLED : cancel

    NEEDS_REVIEW --> EXPLORING : approve
    NEEDS_REVIEW --> LEARNING : approve
    NEEDS_REVIEW --> RECONSTRUCTING : approve
    NEEDS_REVIEW --> VERIFYING : approve
    NEEDS_REVIEW --> COMPLETED : accept_partial
    NEEDS_REVIEW --> CANCELLED : reject

    COMPLETED --> [*]
    FAILED --> [*]
    CANCELLED --> [*]
```
