# ADR-003: Epistemic Labeling & Untrusted Target Isolation

- **Status:** Accepted
- **Date:** 2026-12-06

## Context
Autonomous reverse engineering carries two severe integrity and security risks: (a) hallucinating unverified business logic as observed fact, and (b) executing malicious instructions embedded in target web pages (prompt injection, SSRF) or generated code.

## Decision
1. Tag every Behavioral IR element, evidence record, and generated rule with an explicit `EpistemicStatus` (`observed`, `inferred`, `unresolved`) and mandatory `evidence_refs`.
2. Enforce a deterministic `SecurityPolicyEngine` gate before every browser navigation, action, HTTP probe, and sandbox execution.
3. Isolate generated applications strictly under `generated_projects/<project_id>/` and execute verification only inside restricted subprocess/container sandboxes with zero access to host secrets or reconstruction engine internals.

## Consequences
- **Positive:** Auditable reconstruction outputs, explicit honesty on under-determined behavior, and defense-in-depth against target-borne attacks.
- **Negative:** Some complex targets with heavy anti-automation or out-of-policy endpoints will surface `unresolved` sections rather than guessing behavior.
