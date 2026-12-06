"""SCARE (Semantic-Causal Active Reconstruction Engine) learning loop."""

from collections.abc import Awaitable, Callable
from typing import Any

from core.domain.behavior import BehavioralIR, IRRule, IRUnknown
from core.domain.evidence import EvidenceKind
from core.domain.models import EpistemicStatus
from core.domain.scare import (
    CandidateExperiment,
    ExperimentOutcome,
    Hypothesis,
    HypothesisStatus,
    SCAREConfig,
    SCAREResult,
    StoppingReason,
)
from core.evidence.store import EvidenceStore
from core.experiments.selector import ExperimentSelector, shannon_entropy
from core.hypotheses.executable import (
    canonical_outcome_key,
    output_matches_prediction,
    predict_rule_output,
)
from core.hypotheses.inducer import induce_hypotheses_from_observations
from core.learning.constraint_solver import Z3DistinguishingSolver
from core.security.policy import SecurityPolicyEngine

ProbeExecutor = Callable[[CandidateExperiment], Awaitable[tuple[Any, int]]]


class SCAREEngine:
    """Active hypothesis generation, IG experiment selection, falsification, and IR refinement."""

    def __init__(
        self,
        policy_engine: SecurityPolicyEngine,
        evidence_store: EvidenceStore,
        config: SCAREConfig | None = None,
    ) -> None:
        self._policy = policy_engine
        self._evidence = evidence_store
        self._config = config or SCAREConfig()
        self._selector = ExperimentSelector(policy_engine, self._config)

    async def run_scare(
        self,
        *,
        job_id: str,
        rule_target: str,
        hypotheses: list[Hypothesis],
        initial_candidates: list[CandidateExperiment],
        execute_probe: ProbeExecutor,
        behavioral_ir: BehavioralIR | None = None,
        seed_observations: list[dict[str, Any]] | None = None,
    ) -> SCAREResult:
        """Run active learning until convergence, indistinguishability, or budget limit."""
        pool = [h.model_copy(deep=True) for h in hypotheses]
        candidates = list(initial_candidates)
        executed_keys: set[str] = set()
        history: list[ExperimentOutcome] = []
        observations: list[dict[str, Any]] = list(seed_observations or [])
        current_state: str | None = None

        initial_entropy = shannon_entropy([h.weight for h in pool if h.weight > 0])
        stopping_reason = StoppingReason.BUDGET_EXHAUSTED

        for _step in range(self._config.max_experiments):
            surviving = [
                h for h in pool if h.status in {HypothesisStatus.ACTIVE, HypothesisStatus.SURVIVING}
            ]
            if not surviving and self._config.enable_dynamic_expansion and observations:
                expanded = induce_hypotheses_from_observations(
                    rule_target=rule_target, observations=observations
                )
                if expanded:
                    for eh in expanded:
                        eh.weight = 1.0 / len(expanded)
                    pool.extend(expanded)
                    surviving = list(expanded)

            if len(surviving) <= 1 and not (
                len(surviving) == 0 and self._config.enable_dynamic_expansion and observations
            ):
                stopping_reason = StoppingReason.HYPOTHESES_CONVERGED
                break

            # Augment candidate pool with Z3 distinguishing inputs for top-2 surviving hypotheses
            z3_exp = Z3DistinguishingSolver.find_distinguishing_experiment(
                surviving[0],
                surviving[1],
                endpoint=rule_target,
            )
            if z3_exp is not None:
                candidates.append(z3_exp)

            # Filter out previously executed exact inputs
            unseen_candidates = [
                c
                for c in candidates
                if canonical_outcome_key({"ep": c.target_endpoint_or_control, "in": c.inputs})
                not in executed_keys
            ]
            if not unseen_candidates:
                stopping_reason = StoppingReason.ACTION_SPACE_EXHAUSTED
                break

            selection = self._selector.select_best(
                unseen_candidates, surviving, current_state=current_state
            )
            if selection is None:
                stopping_reason = StoppingReason.REQUIRES_HUMAN_AUTHORIZATION
                break

            chosen_exp, exp_score = selection
            if exp_score.expected_info_gain < self._config.min_info_gain_threshold:
                stopping_reason = StoppingReason.INDISTINGUISHABLE_HYPOTHESES
                break

            executed_keys.add(
                canonical_outcome_key(
                    {"ep": chosen_exp.target_endpoint_or_control, "in": chosen_exp.inputs}
                )
            )
            entropy_before = shannon_entropy([h.weight for h in surviving])

            observed_output, status_code = await execute_probe(chosen_exp)
            obs_key = canonical_outcome_key(observed_output)
            observations.append(
                {
                    "inputs": chosen_exp.inputs,
                    "output": observed_output,
                    "status_code": status_code,
                }
            )
            if chosen_exp.result_state:
                current_state = chosen_exp.result_state
            elif chosen_exp.precondition_state:
                current_state = chosen_exp.precondition_state

            ev_rec = self._evidence.record(
                job_id=job_id,
                kind=EvidenceKind.EXPERIMENT_OUTCOME,
                epistemic_status=EpistemicStatus.OBSERVED,
                source_ref=f"scare://{rule_target}",
                data={
                    "inputs": chosen_exp.inputs,
                    "observed_output": observed_output,
                    "status_code": status_code,
                    "info_gain": exp_score.expected_info_gain,
                },
            )

            falsified_ids: list[str] = []
            surviving_ids: list[str] = []
            eps = self._config.stochastic_noise_epsilon

            for h in surviving:
                pred = predict_rule_output(h.rule_spec, chosen_exp.inputs)
                h.evidence_refs.append(ev_rec.evidence_id)
                if output_matches_prediction(pred, observed_output, status_code):
                    h.confirmations += 1
                    h.weight *= 1.0 - eps if eps > 0 else 1.0
                    surviving_ids.append(h.hypothesis_id)
                else:
                    h.contradictions += 1
                    if h.contradictions >= self._config.max_contradictions_before_prune:
                        h.status = HypothesisStatus.FALSIFIED
                        h.weight = 0.0
                        falsified_ids.append(h.hypothesis_id)
                    else:
                        h.weight *= max(1e-6, eps)
                        surviving_ids.append(h.hypothesis_id)

            # Re-normalize surviving weights
            rem_surviving = [h for h in pool if h.status != HypothesisStatus.FALSIFIED]
            w_sum = sum(h.weight for h in rem_surviving)
            if w_sum > 0:
                for h in rem_surviving:
                    h.weight = h.weight / w_sum

            entropy_after = shannon_entropy([h.weight for h in rem_surviving])
            history.append(
                ExperimentOutcome(
                    experiment=chosen_exp,
                    observed_output=observed_output,
                    normalized_key=obs_key,
                    status_code=status_code,
                    evidence_id=ev_rec.evidence_id,
                    falsified_hypothesis_ids=falsified_ids,
                    surviving_hypothesis_ids=surviving_ids,
                    entropy_before=round(entropy_before, 6),
                    entropy_after=round(entropy_after, 6),
                )
            )

            if len(rem_surviving) <= 1:
                if (
                    len(rem_surviving) == 0
                    and self._config.enable_dynamic_expansion
                    and observations
                ):
                    expanded = induce_hypotheses_from_observations(
                        rule_target=rule_target, observations=observations
                    )
                    if len(expanded) > 1:
                        for eh in expanded:
                            eh.weight = 1.0 / len(expanded)
                        pool.extend(expanded)
                        continue
                stopping_reason = StoppingReason.HYPOTHESES_CONVERGED
                break

        surviving_final = [h for h in pool if h.status != HypothesisStatus.FALSIFIED]
        for h in surviving_final:
            h.status = HypothesisStatus.SURVIVING
        falsified_final = [h for h in pool if h.status == HypothesisStatus.FALSIFIED]
        final_entropy = shannon_entropy([h.weight for h in surviving_final])
        is_ambiguous = len(surviving_final) != 1

        if behavioral_ir is not None:
            self._update_behavioral_ir(
                behavioral_ir=behavioral_ir,
                rule_target=rule_target,
                surviving=surviving_final,
                falsified=falsified_final,
                stopping_reason=stopping_reason,
            )

        return SCAREResult(
            rule_target=rule_target,
            surviving_hypotheses=surviving_final,
            falsified_hypotheses=falsified_final,
            experiment_history=history,
            stopping_reason=stopping_reason,
            initial_entropy=round(initial_entropy, 6),
            final_entropy=round(final_entropy, 6),
            interactions_used=len(history),
            is_ambiguous=is_ambiguous,
        )

    @staticmethod
    def _update_behavioral_ir(
        *,
        behavioral_ir: BehavioralIR,
        rule_target: str,
        surviving: list[Hypothesis],
        falsified: list[Hypothesis],
        stopping_reason: StoppingReason,
    ) -> None:
        falsified_names = [h.name for h in falsified]
        if len(surviving) == 1:
            winner = surviving[0]
            behavioral_ir.rules.append(
                IRRule(
                    name=winner.name,
                    category="business_logic",
                    description=winner.description,
                    predicate_expr=(
                        winner.rule_spec.expression
                        or f"{winner.rule_spec.rule_kind}({winner.rule_spec.params})"
                    ),
                    target_endpoint=rule_target,
                    epistemic_status=EpistemicStatus.INFERRED,
                    confidence_basis=f"survived_{winner.confirmations}_experiments_pruned_{len(falsified)}",
                    evidence_refs=sorted(set(winner.evidence_refs)),
                    falsified_hypotheses=falsified_names,
                )
            )
        else:
            behavioral_ir.unknowns.append(
                IRUnknown(
                    area=rule_target,
                    description=(
                        f"{len(surviving)} surviving hypotheses could not be uniquely resolved "
                        f"({stopping_reason.value})."
                    ),
                    reason=(
                        "indistinguishable_hypotheses"
                        if stopping_reason == StoppingReason.INDISTINGUISHABLE_HYPOTHESES
                        else "insufficient_observations"
                    ),
                    candidate_hypotheses=[h.name for h in surviving],
                    evidence_refs=sorted({ref for h in surviving for ref in h.evidence_refs}),
                )
            )
