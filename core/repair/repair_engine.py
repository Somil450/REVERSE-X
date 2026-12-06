"""Bounded counterexample-driven repair engine for Behavioral IR and synthesized code."""

from collections.abc import Callable
from pathlib import Path
from typing import Any

from core.domain.behavior import BehavioralIR, IRRule
from core.domain.models import EpistemicStatus
from core.domain.network import NetworkIntelligenceReport
from core.domain.scare import ExecutableRuleSpec
from core.domain.verification import (
    CounterexampleRecord,
    DifferentialTrace,
    RepairAttempt,
    RepairSummary,
)
from core.hypotheses.executable import predict_rule_output
from core.hypotheses.inducer import induce_hypotheses_from_observations
from core.synthesis.backend_generator import FastAPIBackendGenerator
from core.verification.differential import DifferentialVerifier
from core.verification.sandbox import IsolatedSandboxRunner


def _synthesize_rule_from_counterexamples(
    cxs: list[CounterexampleRecord],
) -> tuple[ExecutableRuleSpec, str] | None:
    """Induce an executable business rule directly from observed counterexample I/O pairs."""
    if not cxs:
        return None

    observations = [
        {
            "inputs": cx.input_payload,
            "output": cx.original_body,
            "status_code": cx.original_status,
        }
        for cx in cxs
    ]
    ep_target = f"{cxs[0].method} {cxs[0].path}"
    induced = induce_hypotheses_from_observations(
        rule_target=ep_target,
        observations=observations,
    )
    for hyp in induced:
        all_match = True
        total_overlaps = 0
        for cx in cxs:
            pred = predict_rule_output(hyp.rule_spec, cx.input_payload)
            orig = cx.original_body
            pred_status = int(pred.get("status_code", 200))
            if pred_status != cx.original_status:
                all_match = False
                break
            if isinstance(orig, dict):
                overlaps = 0
                for k, v in pred.items():
                    if k in orig:
                        overlaps += 1
                        if orig[k] != v:
                            all_match = False
                            break
                total_overlaps += overlaps
            elif cx.original_status < 400:
                all_match = False
            if not all_match:
                break
        if all_match and (total_overlaps > 0 or any(cx.original_status >= 400 for cx in cxs)):
            return hyp.rule_spec, hyp.name
    return None


class BoundedRepairEngine:
    """Iteratively repairs Behavioral IR and regenerated backends up to a strict iteration cap."""

    def __init__(
        self,
        *,
        verifier: DifferentialVerifier | None = None,
        sandbox: IsolatedSandboxRunner | None = None,
        backend_gen: FastAPIBackendGenerator | None = None,
        max_iterations: int = 3,
    ) -> None:
        self._verifier = verifier or DifferentialVerifier()
        self._sandbox = sandbox or IsolatedSandboxRunner()
        self._backend_gen = backend_gen or FastAPIBackendGenerator()
        self._max_iterations = max_iterations

    async def verify_and_repair(
        self,
        *,
        original_url: str,
        backend_dir: Path,
        ir: BehavioralIR,
        network_report: NetworkIntelligenceReport,
        traces: list[DifferentialTrace],
        reset_original_hook: Callable[[], Any] | None = None,
    ) -> RepairSummary:
        """Run initial verification and repair up to `max_iterations` if progress is observed."""
        if reset_original_hook is not None:
            reset_original_hook()
        async with self._sandbox.run_backend(backend_dir) as sb_url:
            initial_report = await self._verifier.verify(
                original_url=original_url,
                reconstructed_url=sb_url,
                traces=traces,
                behavioral_ir=ir,
            )

        current_report = initial_report
        attempts: list[RepairAttempt] = []
        observed_cxs_by_ep: dict[str, list[CounterexampleRecord]] = {}
        stopped_reason = (
            "all_traces_passed" if not current_report.counterexamples else "budget_exhausted"
        )

        for iteration in range(1, self._max_iterations + 1):
            if not current_report.counterexamples:
                stopped_reason = "all_traces_passed"
                break

            for cx in current_report.counterexamples:
                ep_key = f"{cx.method} {cx.path}"
                observed_cxs_by_ep.setdefault(ep_key, []).append(cx)

            patched_rules: list[str] = []
            for ep_key, cxs in observed_cxs_by_ep.items():
                match = _synthesize_rule_from_counterexamples(cxs)
                if match is None:
                    continue
                spec, name = match
                ir.rules = [r for r in ir.rules if r.target_endpoint != ep_key]
                ir.rules.append(
                    IRRule(
                        name=name,
                        category="business_logic",
                        description=f"Repaired from {len(cxs)} differential counterexample(s)",
                        predicate_expr=f"{spec.rule_kind}({spec.params})",
                        target_endpoint=ep_key,
                        epistemic_status=EpistemicStatus.INFERRED,
                        confidence_basis=f"repaired_on_{len(cxs)}_counterexamples",
                        evidence_refs=[c.counterexample_id for c in cxs],
                    )
                )
                patched_rules.append(ep_key)

            if not patched_rules:
                stopped_reason = "no_repair_candidate_found"
                break

            # Regenerate backend with updated Behavioral IR and re-run regression verification
            self._backend_gen.generate(output_dir=backend_dir, ir=ir, network_report=network_report)
            if reset_original_hook is not None:
                reset_original_hook()
            async with self._sandbox.run_backend(backend_dir) as sb_url:
                next_report = await self._verifier.verify(
                    original_url=original_url,
                    reconstructed_url=sb_url,
                    traces=traces,
                    behavioral_ir=ir,
                )

            improved = next_report.match_rate > current_report.match_rate
            regressed = next_report.match_rate < current_report.match_rate
            attempts.append(
                RepairAttempt(
                    iteration=iteration,
                    match_rate_before=current_report.match_rate,
                    match_rate_after=next_report.match_rate,
                    counterexamples_before=len(current_report.counterexamples),
                    counterexamples_after=len(next_report.counterexamples),
                    patched_rules=patched_rules,
                    regressed=regressed,
                    improved=improved,
                )
            )
            current_report = next_report
            if not current_report.counterexamples:
                stopped_reason = "all_traces_passed"
                break
            if not improved:
                stopped_reason = "no_further_progress"
                break

        return RepairSummary(
            initial_report=initial_report,
            final_report=current_report,
            attempts=attempts,
            stopped_reason=stopped_reason,
        )
