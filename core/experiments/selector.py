"""Information-theoretic, cost-aware experiment selection engine for SCARE."""

import math
from collections import defaultdict

from core.domain.scare import (
    CandidateExperiment,
    ExperimentScore,
    Hypothesis,
    HypothesisStatus,
    SCAREConfig,
)
from core.hypotheses.executable import canonical_outcome_key, predict_rule_output
from core.security.policy import SecurityPolicyEngine


def shannon_entropy(weights: list[float]) -> float:
    """Compute base-2 Shannon entropy of a non-negative weight vector."""
    total = sum(w for w in weights if w > 0.0)
    if total <= 0.0:
        return 0.0
    entropy = 0.0
    for w in weights:
        if w > 0.0:
            p = w / total
            entropy -= p * math.log2(p)
    return entropy


class ExperimentSelector:
    """Scores permitted candidate experiments via expected information gain and cost."""

    def __init__(
        self,
        policy_engine: SecurityPolicyEngine,
        config: SCAREConfig | None = None,
    ) -> None:
        self._policy = policy_engine
        self._config = config or SCAREConfig()

    def filter_safe_experiments(
        self, candidates: list[CandidateExperiment]
    ) -> list[CandidateExperiment]:
        """Enforce safety and policy boundaries as hard constraints prior to scoring."""
        safe: list[CandidateExperiment] = []
        for exp in candidates:
            if not exp.is_safe:
                continue
            try:
                self._policy.validate_http_method(exp.method)
                if exp.target_endpoint_or_control.startswith(("http://", "https://")):
                    self._policy.validate_url(exp.target_endpoint_or_control)
                if self._policy.is_consequential_action(
                    exp.target_endpoint_or_control, method=exp.method
                ):
                    continue
                safe.append(exp)
            except Exception:
                continue
        return safe

    def score_experiment(
        self,
        experiment: CandidateExperiment,
        hypotheses: list[Hypothesis],
        *,
        current_state: str | None = None,
    ) -> ExperimentScore:
        """Estimate IG(e) = H(M) - E[H(M | Oe)] strictly from candidate model predictions."""
        active = [
            h
            for h in hypotheses
            if h.status in {HypothesisStatus.ACTIVE, HypothesisStatus.SURVIVING} and h.weight > 0
        ]
        total_w = sum(h.weight for h in active)
        if not active or total_w <= 0.0:
            return ExperimentScore(
                experiment_id=experiment.experiment_id,
                expected_info_gain=0.0,
                semantic_relevance=experiment.semantic_relevance,
                cost=experiment.estimated_cost,
                time_sec=experiment.estimated_time_sec,
                total_score=0.0,
                prior_entropy=0.0,
                expected_posterior_entropy=0.0,
            )

        prior_weights = [h.weight / total_w for h in active]
        h_prior = shannon_entropy(prior_weights)

        # Group hypotheses by their predicted discrete/normalized outcome for experiment `e`
        outcome_buckets: dict[str, list[float]] = defaultdict(list)
        for h, p_h in zip(active, prior_weights, strict=True):
            pred = predict_rule_output(h.rule_spec, experiment.inputs)
            key = canonical_outcome_key(pred)
            outcome_buckets[key].append(p_h)

        eps = self._config.stochastic_noise_epsilon
        expected_post_entropy = 0.0

        # If eps == 0 (deterministic), each bucket yields exact posterior over matching hypotheses.
        # With noise eps > 0, non-matching hypotheses retain small likelihood `eps`.
        for bucket_key, matching_probs in outcome_buckets.items():
            p_outcome = sum(matching_probs)
            if p_outcome <= 0.0:
                continue
            if eps <= 0.0:
                h_post = shannon_entropy(matching_probs)
            else:
                posterior_weights: list[float] = []
                for h, p_h in zip(active, prior_weights, strict=True):
                    pred_key = canonical_outcome_key(
                        predict_rule_output(h.rule_spec, experiment.inputs)
                    )
                    likelihood = (1.0 - eps) if pred_key == bucket_key else eps
                    posterior_weights.append(p_h * likelihood)
                h_post = shannon_entropy(posterior_weights)
            expected_post_entropy += p_outcome * h_post

        info_gain = max(0.0, h_prior - expected_post_entropy)

        if self._config.adaptive_semantic:
            # Uncertainty-decayed & IG-gated semantic weighting:
            # 1) Never promote probes with zero information gain.
            # 2) Decay semantic influence smoothly as hypothesis entropy shrinks.
            max_entropy = math.log2(len(active)) if len(active) > 1 else 1.0
            uncertainty = min(1.0, h_prior / max_entropy) if max_entropy > 0 else 0.0
            eff_lambda = (
                self._config.lambda_semantic * uncertainty * min(1.0, info_gain)
                if info_gain > self._config.min_info_gain_threshold
                else 0.0
            )
        else:
            eff_lambda = self._config.lambda_semantic

        state_penalty = (
            self._config.state_reset_cost
            if (
                current_state is not None
                and experiment.precondition_state is not None
                and experiment.precondition_state != current_state
            )
            else 0.0
        )
        effective_cost = experiment.estimated_cost + state_penalty
        numerator = info_gain + eff_lambda * experiment.semantic_relevance
        denom = (
            1.0
            + self._config.alpha_cost * effective_cost
            + self._config.beta_time * experiment.estimated_time_sec
        )
        total_score = numerator / denom if denom > 0 else numerator

        return ExperimentScore(
            experiment_id=experiment.experiment_id,
            expected_info_gain=round(info_gain, 6),
            semantic_relevance=experiment.semantic_relevance,
            cost=round(effective_cost, 6),
            time_sec=experiment.estimated_time_sec,
            total_score=round(total_score, 6),
            prior_entropy=round(h_prior, 6),
            expected_posterior_entropy=round(expected_post_entropy, 6),
        )

    def _lookahead_two_step_gain(
        self,
        first_exp: CandidateExperiment,
        other_candidates: list[CandidateExperiment],
        hypotheses: list[Hypothesis],
    ) -> float:
        """Estimate 2-step Bellman expected entropy reduction H(M) - E_o1[min_e2 E_o2[H|o1,o2]]."""
        active = [
            h
            for h in hypotheses
            if h.status in {HypothesisStatus.ACTIVE, HypothesisStatus.SURVIVING} and h.weight > 0
        ]
        if len(active) <= 2 or not other_candidates:
            return 0.0
        total_w = sum(h.weight for h in active)
        priors = [h.weight / total_w for h in active]
        h_prior = shannon_entropy(priors)

        buckets: dict[str, list[Hypothesis]] = defaultdict(list)
        bucket_probs: dict[str, float] = defaultdict(float)
        for h, p_h in zip(active, priors, strict=True):
            key = canonical_outcome_key(predict_rule_output(h.rule_spec, first_exp.inputs))
            buckets[key].append(h.model_copy(update={"weight": p_h}))
            bucket_probs[key] += p_h

        expected_2step_post = 0.0
        top_second = other_candidates[:6]
        next_state = first_exp.result_state or first_exp.precondition_state
        for bkey, sub_hyps in buckets.items():
            p_b = bucket_probs[bkey]
            if len(sub_hyps) <= 1:
                continue
            best_sub_post = shannon_entropy([sh.weight for sh in sub_hyps])
            for e2 in top_second:
                sc2 = self.score_experiment(e2, sub_hyps, current_state=next_state)
                if sc2.expected_posterior_entropy < best_sub_post:
                    best_sub_post = sc2.expected_posterior_entropy
            expected_2step_post += p_b * best_sub_post
        return max(0.0, round(h_prior - expected_2step_post, 6))

    def select_best(
        self,
        candidates: list[CandidateExperiment],
        hypotheses: list[Hypothesis],
        *,
        current_state: str | None = None,
    ) -> tuple[CandidateExperiment, ExperimentScore] | None:
        """Select the highest-scoring safe experiment, or None if none are permitted."""
        safe = self.filter_safe_experiments(candidates)
        if not safe:
            return None
        scored = [
            (exp, self.score_experiment(exp, hypotheses, current_state=current_state))
            for exp in safe
        ]
        if self._config.lookahead_depth >= 2 and len(safe) > 1 and len(hypotheses) > 2:
            # Refine top-5 1-step candidates using 2-step Bellman lookahead
            scored.sort(key=lambda p: (p[1].total_score, p[1].expected_info_gain), reverse=True)
            refined: list[tuple[CandidateExperiment, ExperimentScore]] = []
            top_pool = [e for e, _ in scored[:6]]
            for exp, base_sc in scored[:5]:
                others = [e for e in top_pool if e.experiment_id != exp.experiment_id]
                la_gain = self._lookahead_two_step_gain(exp, others, hypotheses)
                denom = (
                    1.0
                    + self._config.alpha_cost * base_sc.cost
                    + self._config.beta_time * base_sc.time_sec
                )
                combined_gain = 0.65 * base_sc.expected_info_gain + 0.35 * la_gain
                if combined_gain <= self._config.min_info_gain_threshold:
                    la_score = 0.0
                else:
                    la_score = round(combined_gain / denom, 6)
                refined.append(
                    (
                        exp,
                        base_sc.model_copy(
                            update={
                                "expected_info_gain": max(
                                    base_sc.expected_info_gain, round(combined_gain, 6)
                                ),
                                "total_score": la_score,
                            }
                        ),
                    )
                )
            scored = refined + scored[5:]
        scored.sort(
            key=lambda pair: (pair[1].total_score, pair[1].expected_info_gain), reverse=True
        )
        return scored[0]
