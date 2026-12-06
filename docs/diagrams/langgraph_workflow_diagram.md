# LangGraph 17-Node Workflow Diagram — REVERSE-X

```mermaid
flowchart TD
    N1["1. Scope Validation"] -->|"valid"| N2["2. Application Discovery"]
    N1 -->|"invalid / blocked"| END_FAIL["End (FAILED / NEEDS_REVIEW)"]

    N2 --> N3["3. Semantic Analysis"]
    N3 --> N4["4. Action Planning"]
    N4 --> N5["5. Policy Validation"]

    N5 -->|"approved"| N6["6. Browser Execution"]
    N5 -->|"consequential / blocked"| PAUSE["Pause (NEEDS_REVIEW)"]
    PAUSE -->|"human approved"| N6
    PAUSE -->|"rejected"| N17["17. Artifact Export (Partial)"]

    N6 --> N7["7. Evidence Collection"]
    N7 -->|"more pages in budget"| N4
    N7 --> N8["8. Behavioral Model Construction"]

    N8 --> N9["9. Hypothesis Generation"]
    N9 --> N10["10. Experiment Selection (Cost-Aware IG)"]
    N10 -->|"stopping condition met"| N12["12. Code Synthesis"]
    N10 -->|"probe e* selected"| N5_PROBE["Policy Check for Probe"]
    N5_PROBE -->|"approved"| N6_PROBE["Execute Probe & Record"]
    N6_PROBE --> N11["11. Hypothesis Refinement"]
    N11 -->|"all falsified"| N9
    N11 -->|"surviving > 1 & budget left"| N10
    N11 -->|"converged or budget exhausted"| N12

    N12 --> N13["13. Sandbox Execution"]
    N13 -->|"build failed"| N16["16. Code Repair"]
    N13 -->|"healthy"| N14["14. Differential Verification"]

    N14 -->|"mismatches & repairs left"| N15["15. Counterexample Analysis"]
    N15 --> N16
    N16 --> N13

    N14 -->|"pass or repair budget exhausted"| N17["17. Artifact Export"]
    N17 --> END_OK["End (COMPLETED)"]
```
