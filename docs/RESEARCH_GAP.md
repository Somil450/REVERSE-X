# Research Gap & Original Contribution Analysis — REVERSE-X

## 1. The Gap in Existing Literature & Tooling

Reviewing `PRIOR_ART.md` reveals four concrete gaps that prevent existing tools from performing end-to-end autonomous behavioral reconstruction of modern web applications:

1. **Manual Abstraction Bottleneck (LearnLib / ALEX / AALpy):**
   Traditional active automata learning requires a human engineer to hand-craft the finite input alphabet, UI selectors, and reset hooks before learning can begin. Existing learners also model control states well ($q_0 \to q_1$) but struggle with **extended state** (e.g., `cart_total >= 100` unlocks free shipping, or `stock = stock - qty`).

2. **Open-Loop Code Generation (LLM Wrappers / Screenshot-to-Code):**
   Conventional LLM code generators or UI cloners produce visually plausible static templates or generic guessed backends from a single prompt or screenshot. They do not run controlled experiments, cannot distinguish competing business rules (e.g., percentage discount vs. tiered threshold discount), and do not verify equivalence against live execution traces.

3. **Unreliable Long-Horizon LLM Agents (Agentic Automata Learning):**
   Pure LLM agents struggle to maintain consistent state hypotheses over dozens of interactions and frequently confuse plausible explanations with verified facts.

4. **Disconnected Analysis vs. Reconstruction Pipelines (RESTler / Crawlers):**
   API fuzzers and web crawlers map endpoints or DOM pages, while program synthesizers operate on formal specs. None integrate **browser discovery + action-to-network correlation + active hypothesis discrimination + full-stack reconstruction + differential counterexample repair** in a single evidence-tracked loop.

---

## 2. Working Research Contribution: SCARE

**SCARE (Semantic-Causal Active Reconstruction Engine)** is REVERSE-X's working research architecture designed to bridge these gaps. We make no premature claim of broad academic novelty merely from combining tools; rather, the measurable research hypothesis is that coupling **semantic hypothesis generation** with **information-theoretic active experiment selection** and **counterexample-guided differential repair** reduces interaction budget while increasing behavioral equivalence accuracy over pure active automata learning, pure crawling, and pure LLM synthesis.

### Core Mechanisms of SCARE

1. **Autonomous Interface-to-Alphabet Grounding:**
   Converts discovered DOM/accessibility controls and correlated API schemas into typed, parameterized action templates with deterministic selectors and boundary-aware synthetic payloads.

2. **Competing Executable Hypothesis Pool ($\mathcal{H}$):**
   Rather than committing to a single LLM-guessed explanation, SCARE generates multiple **executable candidate rule models** (e.g., $h_1$: 10% flat discount; $h_2$: \$10 off orders $\ge \$100$; $h_3$: tiered coupon code) represented as evaluable Python/Z3/Extended-FSM predicates.

3. **Cost-Aware Expected Information Gain Selection:**
   For each candidate experiment $e$ permitted by the Security Policy Engine, SCARE computes:
   $$\text{IG}(e) = H(M) - \mathbb{E}_{o \sim P(O_e \mid M)}[H(M \mid O_e = o)]$$
   where predictions $P(O_e \mid h_i)$ come from **executing the candidate models themselves**, not from uncalibrated LLM confidence scores. Candidates are ranked by:
   $$\text{Score}(e) = \frac{\text{IG}(e) + \lambda S(e)}{1 + \alpha C(e) + \beta T(e)}$$
   subject to hard safety/budget constraints.

4. **Strict Epistemic Labeling & Evidence Traceability:**
   Every node, transition, rule, and generated code block in the **Behavioral IR** links directly to immutable `EvidenceRecord` IDs (`observed`, `inferred`, or `unresolved`). Unfalsified ambiguity or blocked paths are explicitly surfaced as `unresolved` rather than fabricated.

5. **Closed-Loop Differential Counterexample Repair:**
   After synthesizing an isolated backend, database schema, and frontend, REVERSE-X executes differential test traces against both the controlled original target and the reconstructed sandbox. Mismatches produce structured counterexamples that refine the Behavioral IR and trigger bounded code repair with regression checks.

---

## 3. Falsifiable Research Questions (Evaluated in Stage 14 — ReverseBench)

1. **RQ1 (Sample Efficiency):** Does SCARE require fewer target interactions (target aspiration: $\ge 30\%$ reduction) than random exploration, BFS crawling, AALpy-only learning, and unguided information gain to reach comparable held-out behavioral accuracy?
2. **RQ2 (Reconstruction Accuracy):** What held-out behavioral equivalence rate does REVERSE-X achieve across diverse controlled web apps (state machines, pricing/discount rules, inventory persistence, booking conflicts) compared to LLM-only reconstruction?
3. **RQ3 (Ablation Impact):** How much does each component (semantic priors, competing hypotheses, IG selection, Z3 constraint solving, differential repair) contribute to final accuracy and token/wall-clock cost?
4. **RQ4 (Epistemic Honesty & Safety):** Does REVERSE-X accurately flag `unresolved` behaviors when budgets or policy constraints prevent disambiguation, while maintaining 0 unauthorized policy violations?
