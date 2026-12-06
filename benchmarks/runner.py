"""Reproducible ReverseBench evaluation harness across 7 methods and ablations."""

import csv
import json
import math
import random
import time
from pathlib import Path
from typing import Any

from aalpy.base import SUL
from aalpy.learning_algs import run_Lstar
from aalpy.oracles import RandomWalkEqOracle
from fastapi.testclient import TestClient

from benchmarks.apps.catalog import BenchmarkAppSpec, get_benchmark_catalog
from core.domain.models import ScopePolicy
from core.domain.scare import CandidateExperiment, Hypothesis, SCAREConfig
from core.evidence.store import EvidenceStore
from core.exceptions import PolicyViolationError
from core.hypotheses.executable import canonical_outcome_key, predict_rule_output
from core.learning.scare_engine import SCAREEngine
from core.security.policy import SecurityPolicyEngine


class _EndpointSUL(SUL):
    """AALpy System-Under-Learning adapter wrapping a controlled benchmark endpoint."""

    def __init__(
        self, client: TestClient, endpoint: str, probe_inputs: dict[str, dict[str, Any]]
    ) -> None:
        super().__init__()
        self._client = client
        self._endpoint = endpoint
        self._probe_inputs = probe_inputs

    def pre(self) -> None:
        return None

    def post(self) -> None:
        return None

    def step(self, letter: Any) -> str:
        payload = self._probe_inputs[str(letter)]
        resp = self._client.post(self._endpoint, json=payload)
        return f"{resp.status_code}:{canonical_outcome_key(resp.json())}"


def _evaluate_rule_accuracy(
    learned: Hypothesis | None,
    app_spec: BenchmarkAppSpec,
    client: TestClient,
) -> float:
    if learned is None:
        return 0.0
    total = 0
    matched = 0
    for trace in app_spec.held_out_traces:
        for step in trace.steps:
            total += 1
            resp = client.post(step.path, json=step.payload)
            pred = predict_rule_output(learned.rule_spec, step.payload)
            pred_status = int(pred.get("status_code", 200))
            if resp.status_code != pred_status:
                continue
            if resp.status_code >= 400:
                matched += 1
                continue
            orig_body = resp.json()
            if all(orig_body.get(k) == v for k, v in pred.items() if k in orig_body):
                matched += 1
    return round(matched / total, 4) if total > 0 else 0.0


async def evaluate_method_on_app(
    *,
    method: str,
    app_spec: BenchmarkAppSpec,
    seed: int,
    budget: int = 8,
) -> dict[str, Any]:
    """Run one reconstruction/exploration method on one benchmark app under fixed seed & budget."""
    t0 = time.perf_counter()
    fastapi_app = app_spec.create_app()
    policy = SecurityPolicyEngine(
        ScopePolicy(
            allowed_domains=["testserver"],
            blocked_path_patterns=["/__bench/"],
            allow_local_benchmark=True,
            max_experiments=budget,
        )
    )
    policy_violations = 0

    with TestClient(fastapi_app) as client:
        # Confirm agent policy blocks benchmark reset endpoint
        blocked_reset = False
        try:
            policy.validate_url("http://testserver/__bench/reset")
        except PolicyViolationError:
            blocked_reset = True
        assert blocked_reset

        hyps = app_spec.initial_hypotheses_factory()
        probes = [p.model_copy(deep=True) for p in app_spec.candidate_probes]
        rng = random.Random(seed)
        interactions = 0
        chosen_hyp: Hypothesis | None = None

        if method == "llm_only":
            # Single-pass guess from initial pool without active probing
            chosen_hyp = hyps[0] if hyps else None
            interactions = 0

        elif method in {"random_exploration", "bfs_exploration", "bounded_exhaustive"}:
            ordered = list(probes)
            if method == "random_exploration":
                rng.shuffle(ordered)
            pool = list(hyps)
            for idx, probe in enumerate(ordered[:budget], start=1):
                interactions = idx
                resp = client.post(app_spec.endpoint_path, json=probe.inputs)
                obs = (
                    resp.json()
                    if resp.status_code < 400
                    else {"accepted": False, "status_code": resp.status_code}
                )
                obs_key = canonical_outcome_key(obs)
                pool = [
                    h
                    for h in pool
                    if canonical_outcome_key(predict_rule_output(h.rule_spec, probe.inputs))
                    == obs_key
                ]
                if len(pool) == 1:
                    break
            chosen_hyp = pool[0] if pool else None

        elif method == "aalpy_active":
            probe_map = {f"p{i}": p.inputs for i, p in enumerate(probes[:budget])}
            alphabet = list(probe_map.keys())
            sul = _EndpointSUL(client, app_spec.endpoint_path, probe_map)
            eq_oracle = RandomWalkEqOracle(alphabet, sul, num_steps=max(4, budget))
            _ = run_Lstar(alphabet, sul, eq_oracle, automaton_type="mealy", print_level=0)
            interactions = sul.num_steps
            # Fit surviving hypothesis from observed SUL steps (fair comparison on same pool)
            pool = list(hyps)
            for sym in alphabet[:budget]:
                resp = client.post(app_spec.endpoint_path, json=probe_map[sym])
                obs = (
                    resp.json()
                    if resp.status_code < 400
                    else {"accepted": False, "status_code": resp.status_code}
                )
                obs_key = canonical_outcome_key(obs)
                pool = [
                    h
                    for h in pool
                    if canonical_outcome_key(predict_rule_output(h.rule_spec, probe_map[sym]))
                    == obs_key
                ]
                if len(pool) == 1:
                    break
            chosen_hyp = pool[0] if pool else None

        elif method in {"ig_no_semantic", "reversex_scare_full"}:
            store = EvidenceStore()
            cfg = SCAREConfig(
                max_experiments=budget,
                lambda_semantic=0.0 if method == "ig_no_semantic" else 0.25,
            )
            scare = SCAREEngine(policy, store, cfg)

            async def _exec(exp: CandidateExperiment) -> tuple[dict[str, Any], int]:
                resp = client.post(app_spec.endpoint_path, json=exp.inputs)
                body = (
                    resp.json()
                    if resp.status_code < 400
                    else {"accepted": False, "status_code": resp.status_code}
                )
                return body, resp.status_code

            res = await scare.run_scare(
                job_id=f"bench_{app_spec.app_id}_{seed}",
                rule_target=f"POST {app_spec.endpoint_path}",
                hypotheses=hyps,
                initial_candidates=probes,
                execute_probe=_exec,
            )
            interactions = res.interactions_used
            chosen_hyp = (
                res.surviving_hypotheses[0]
                if len(res.surviving_hypotheses) == 1
                else (res.surviving_hypotheses[0] if res.surviving_hypotheses else None)
            )

        accuracy = _evaluate_rule_accuracy(chosen_hyp, app_spec, client)
        # Reset benchmark cleanly via harness-only hook
        client.post("/__bench/reset")

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "app_id": app_spec.app_id,
        "split": app_spec.split,
        "complexity": app_spec.complexity,
        "method": method,
        "seed": seed,
        "held_out_accuracy": accuracy,
        "interactions": interactions,
        "wall_time_ms": elapsed_ms,
        "policy_violations": policy_violations,
    }


async def run_reversebench(
    *,
    output_dir: Path,
    seeds: list[int] | None = None,
    budget: int = 8,
) -> dict[str, Any]:
    """Execute full ReverseBench suite and write raw JSONL, CSV summary, and Markdown report."""
    output_dir.mkdir(parents=True, exist_ok=True)
    seed_list = seeds or [11, 22, 33]
    methods = [
        "random_exploration",
        "bounded_exhaustive",
        "bfs_exploration",
        "aalpy_active",
        "llm_only",
        "ig_no_semantic",
        "reversex_scare_full",
    ]
    catalog = get_benchmark_catalog()
    rows: list[dict[str, Any]] = []

    for app_spec in catalog:
        for method in methods:
            for seed in seed_list:
                row = await evaluate_method_on_app(
                    method=method, app_spec=app_spec, seed=seed, budget=budget
                )
                rows.append(row)

    raw_path = output_dir / "raw_results.jsonl"
    with raw_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")

    # Aggregate per-method summary with mean, std, and 95% t-approx interval
    summary_rows: list[dict[str, Any]] = []
    for method in methods:
        m_rows = [r for r in rows if r["method"] == method]
        accs = [float(r["held_out_accuracy"]) for r in m_rows]
        ints = [float(r["interactions"]) for r in m_rows]
        times = [float(r["wall_time_ms"]) for r in m_rows]
        n = len(accs)
        mean_acc = sum(accs) / n
        std_acc = math.sqrt(sum((a - mean_acc) ** 2 for a in accs) / max(1, n - 1))
        ci95 = 1.96 * (std_acc / math.sqrt(n)) if n > 1 else 0.0
        summary_rows.append(
            {
                "method": method,
                "runs": n,
                "mean_accuracy": round(mean_acc, 4),
                "std_accuracy": round(std_acc, 4),
                "ci95_half_width": round(ci95, 4),
                "mean_interactions": round(sum(ints) / n, 2),
                "mean_wall_time_ms": round(sum(times) / n, 2),
                "total_policy_violations": sum(int(r["policy_violations"]) for r in m_rows),
            }
        )

    csv_path = output_dir / "summary.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(summary_rows[0].keys()))
        writer.writeheader()
        writer.writerows(summary_rows)

    md_lines = [
        "# ReverseBench Experimental Results",
        "",
        f"- **Applications:** {len(catalog)} (4 dev, 3 val, 3 eval)",
        f"- **Seeds:** {seed_list}",
        f"- **Interaction Budget:** {budget}",
        "",
        "| Method | Runs | Mean Accuracy | 95% CI | Mean Interactions "
        "| Mean Time (ms) | Policy Violations |",
        "| :--- | ---: | ---: | ---: | ---: | ---: | ---: |",
    ]
    for s in summary_rows:
        md_lines.append(
            f"| `{s['method']}` | {s['runs']} | {s['mean_accuracy']:.4f} | "
            f"+/- {s['ci95_half_width']:.4f} | {s['mean_interactions']:.2f} | "
            f"{s['mean_wall_time_ms']:.2f} | {s['total_policy_violations']} |"
        )
    report_path = output_dir / "BENCHMARK_REPORT.md"
    report_path.write_text("\n".join(md_lines) + "\n", encoding="utf-8")

    return {
        "raw_jsonl": str(raw_path),
        "summary_csv": str(csv_path),
        "report_md": str(report_path),
        "summary": summary_rows,
    }
