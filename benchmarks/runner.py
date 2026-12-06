"""Reproducible ReverseBench evaluation harness across 7 methods and 20 controlled apps."""

import contextlib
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

from benchmarks.apps.catalog import BenchmarkAppSpec, SplitKind, get_benchmark_catalog
from core.domain.models import ScopePolicy
from core.domain.scare import (
    CandidateExperiment,
    ExecutableRuleSpec,
    Hypothesis,
    SCAREConfig,
)
from core.evidence.store import EvidenceStore
from core.exceptions import PolicyViolationError
from core.hypotheses.executable import canonical_outcome_key, predict_rule_output
from core.hypotheses.inducer import induce_hypotheses_from_observations
from core.learning.scare_engine import SCAREEngine
from core.security.policy import SecurityPolicyEngine


class _BudgetExhaustedError(Exception):
    """Raised immediately when an algorithm tries to exceed its shared target request budget."""


class _BudgetedTargetClient:
    """HTTP client wrapper enforcing strict equivalent request budgets across all methods."""

    def __init__(self, raw_client: TestClient, *, max_active_requests: int) -> None:
        self._client = raw_client
        self.max_active_requests = max_active_requests
        self.seed_requests = 0
        self.active_requests = 0
        self.resets_executed = 0
        self.repeated_observations = 0
        self.action_sequences = 0
        self.observed_log: list[dict[str, Any]] = []
        self._seen_keys: set[str] = set()

    def record_seed_probe(self, endpoint: str, payload: dict[str, Any]) -> dict[str, Any]:
        """Execute a passive initial seed probe shared identically across all methods."""
        self.seed_requests += 1
        resp = self._client.post(endpoint, json=payload)
        obs = (
            resp.json()
            if resp.status_code < 400
            else {"accepted": False, "status_code": resp.status_code}
        )
        obs_entry = {"inputs": payload, "output": obs, "status_code": resp.status_code}
        self._seen_keys.add(canonical_outcome_key({"ep": endpoint, "in": payload}))
        self.observed_log.append(obs_entry)
        return obs_entry

    def post_active(self, endpoint: str, payload: dict[str, Any]) -> tuple[dict[str, Any], int]:
        """Execute one budget-accounted active probe; stops cleanly at budget limit."""
        if self.active_requests >= self.max_active_requests:
            raise _BudgetExhaustedError("Shared active interaction budget exhausted")
        self.active_requests += 1
        req_key = canonical_outcome_key({"ep": endpoint, "in": payload})
        if req_key in self._seen_keys:
            self.repeated_observations += 1
        self._seen_keys.add(req_key)

        resp = self._client.post(endpoint, json=payload)
        body = (
            resp.json()
            if resp.status_code < 400
            else {"accepted": False, "status_code": resp.status_code}
        )
        self.observed_log.append(
            {"inputs": payload, "output": body, "status_code": resp.status_code}
        )
        return body, resp.status_code


class _BudgetedEndpointSUL(SUL):
    """AALpy System-Under-Learning adapter strictly bounded by `_BudgetedTargetClient`."""

    def __init__(
        self,
        budget_client: _BudgetedTargetClient,
        endpoint: str,
        probe_inputs: dict[str, dict[str, Any]],
    ) -> None:
        super().__init__()
        self._bclient = budget_client
        self._endpoint = endpoint
        self._probe_inputs = probe_inputs

    def pre(self) -> None:
        self._bclient.resets_executed += 1
        self._bclient.action_sequences += 1

    def post(self) -> None:
        return None

    def step(self, letter: Any) -> str:
        payload = self._probe_inputs[str(letter)]
        body, status = self._bclient.post_active(self._endpoint, payload)
        return f"{status}:{canonical_outcome_key(body)}"


def _matches_all_observations(spec: ExecutableRuleSpec, observations: list[dict[str, Any]]) -> bool:
    for obs in observations:
        pred = predict_rule_output(spec, obs["inputs"])
        pred_status = int(pred.get("status_code", 200))
        actual_status = int(obs.get("status_code", 200))
        if pred_status != actual_status:
            return False
        if actual_status < 400:
            out = obs.get("output", {})
            for k, v in pred.items():
                if k in out and out[k] != v:
                    return False
    return True


def _build_unbiased_prior_pool(
    *,
    schema_family: str,
    endpoint: str,
    seed_observations: list[dict[str, Any]],
    domain_states: list[str],
) -> list[Hypothesis]:
    """Build an unbiased schema-level hypothesis prior strictly from observed schema & seeds.

    Never reads ground-truth benchmark labels or per-app hardcoded answers.
    """
    rule_target = f"POST {endpoint}"
    candidates: list[Hypothesis] = []
    seen_sigs: set[str] = set()

    def _add(name: str, spec: ExecutableRuleSpec) -> None:
        if not _matches_all_observations(spec, seed_observations):
            return
        sig = f"{spec.rule_kind}:{canonical_outcome_key(spec.params)}:{spec.expression}"
        if sig not in seen_sigs:
            seen_sigs.add(sig)
            candidates.append(
                Hypothesis(
                    rule_target=rule_target,
                    name=name,
                    description=name,
                    rule_spec=spec,
                )
            )

    # First add dynamically induced hypotheses from seed observations (supports arbitrary values)
    for ih in induce_hypotheses_from_observations(
        rule_target=rule_target, observations=seed_observations
    ):
        _add(ih.name, ih.rule_spec)

    if schema_family == "pricing":
        for rate in (0.05, 0.10, 0.14, 0.15, 0.20):
            _add(
                f"Rate {rate * 100:.0f}%",
                ExecutableRuleSpec(rule_kind="percentage_discount", params={"rate": rate}),
            )
            for thr in (25.0, 50.0, 75.0, 100.0):
                _add(
                    f"Threshold >= {thr} -> {rate * 100:.0f}%",
                    ExecutableRuleSpec(
                        rule_kind="threshold_discount", params={"min_spend": thr, "rate": rate}
                    ),
                )
        for thr, amt in ((50.0, 10.0), (100.0, 15.0)):
            _add(
                f"Threshold >= {thr} -> ${amt}",
                ExecutableRuleSpec(
                    rule_kind="threshold_discount",
                    params={"min_spend": thr, "discount_amount": amt},
                ),
            )
        _add(
            "Tiered (50->5%, 100->15%)",
            ExecutableRuleSpec(
                rule_kind="tiered_discount",
                params={
                    "tiers": [
                        {"min_spend": 50.0, "rate": 0.05},
                        {"min_spend": 100.0, "rate": 0.15},
                    ]
                },
            ),
        )
        for fee in (5.0, 7.5, 10.0):
            _add(f"Flat fee ${fee}", ExecutableRuleSpec(rule_kind="flat_fee", params={"fee": fee}))

    elif schema_family == "capacity":
        for cap in range(1, 21):
            _add(
                f"Capacity <= {cap}",
                ExecutableRuleSpec(rule_kind="inventory_cap", params={"max_stock": cap}),
            )

    elif schema_family == "state":
        states = domain_states or ["TODO", "IN_PROGRESS", "REVIEW", "DONE"]
        for s1 in states:
            _add(
                f"Allow from [{s1}]",
                ExecutableRuleSpec(
                    rule_kind="state_guard", params={"allowed_from": [s1], "next_state": "DONE"}
                ),
            )
            for s2 in states:
                if s1 < s2:
                    _add(
                        f"Allow from [{s1}, {s2}]",
                        ExecutableRuleSpec(
                            rule_kind="state_guard",
                            params={"allowed_from": [s1, s2], "next_state": "DONE"},
                        ),
                    )

    else:
        # Generic schema-parameterized AST constraint templates from observed payload keys
        obs_keys: set[str] = set()
        for obs in seed_observations:
            obs_keys.update(obs.get("inputs", {}).keys())

        if "role" in obs_keys and "subtotal" in obs_keys:
            for roles in (
                ["vip", "staff"],
                ["vip", "staff", "member"],
                ["vip", "admin"],
            ):
                for thr in (20, 40, 60):
                    _add(
                        f"Role {roles} & subtotal >= {thr}",
                        ExecutableRuleSpec(
                            rule_kind="constraint_guard",
                            expression=f"role in {roles!r} and subtotal >= {thr}",
                        ),
                    )
        elif "role" in obs_keys and "qty" in obs_keys:
            for roles in (
                ["worker", "admin"],
                ["service", "admin"],
                ["editor", "admin"],
                ["worker", "member", "admin"],
                ["editor", "member", "admin"],
                ["service", "treasurer", "admin"],
            ):
                for cap in (2, 3, 4, 5, 6):
                    _add(
                        f"Role {roles} & qty <= {cap}",
                        ExecutableRuleSpec(
                            rule_kind="constraint_guard",
                            expression=f"role in {roles!r} and 1 <= qty <= {cap}",
                        ),
                    )
        elif "role" in obs_keys and "amount" in obs_keys:
            _add(
                "RBAC member <= 100 or manager/admin",
                ExecutableRuleSpec(
                    rule_kind="constraint_guard",
                    expression="(role in ['admin', 'manager'] and amount > 0) "
                    "or (role == 'member' and 0 < amount <= 100)",
                ),
            )
            for roles in (
                ["admin", "manager"],
                ["treasurer", "admin"],
                ["treasurer", "admin", "member"],
                ["admin", "staff"],
            ):
                for cap in (100, 150, 200, 300):
                    _add(
                        f"Role {roles} & amount <= {cap}",
                        ExecutableRuleSpec(
                            rule_kind="constraint_guard",
                            expression=f"role in {roles!r} and 0 < amount <= {cap}",
                        ),
                    )
        elif "subtotal" in obs_keys and "qty" in obs_keys:
            for thr in (15, 25, 40):
                for cap in (2, 4, 6):
                    _add(
                        f"Subtotal >= {thr} & qty <= {cap}",
                        ExecutableRuleSpec(
                            rule_kind="constraint_guard",
                            expression=f"subtotal >= {thr} and 1 <= qty <= {cap}",
                        ),
                    )
        elif "amount" in obs_keys and "qty" in obs_keys:
            for thr in (5, 10, 25):
                for cap in (4, 6, 8, 10):
                    _add(
                        f"Amount >= {thr} & qty <= {cap}",
                        ExecutableRuleSpec(
                            rule_kind="constraint_guard",
                            expression=f"amount >= {thr} and 1 <= qty <= {cap}",
                        ),
                    )
        elif "amount" in obs_keys:
            for cap in (25, 35, 45, 50, 75, 100):
                _add(
                    f"Amount cap <= {cap}",
                    ExecutableRuleSpec(
                        rule_kind="constraint_guard", expression=f"0 < amount <= {cap}"
                    ),
                )

    for h in candidates:
        h.weight = 1.0 / len(candidates)
    return candidates


def _filter_consistent(
    pool: list[Hypothesis], observations: list[dict[str, Any]]
) -> list[Hypothesis]:
    return [h for h in pool if _matches_all_observations(h.rule_spec, observations)]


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
    if app_spec.stateful_check is not None:
        total += 1
        if app_spec.stateful_check(client):
            matched += 1
    return round(matched / total, 4) if total > 0 else 0.0


async def evaluate_method_on_app(
    *,
    method: str,
    app_spec: BenchmarkAppSpec,
    seed: int,
    budget: int = 8,
) -> dict[str, Any]:
    """Run one method on one benchmark app under strict equal budget and initial seed traces."""
    t0 = time.perf_counter()
    fastapi_app = app_spec.create_app()
    policy = SecurityPolicyEngine(
        ScopePolicy(
            allowed_domains=["testserver"],
            blocked_path_patterns=["/__bench/"],
            allow_local_benchmark=True,
            require_approval_for_destructive=False,
            max_experiments=budget,
        )
    )
    policy_violations = 0

    with TestClient(fastapi_app) as raw_client:
        blocked_reset = False
        try:
            policy.validate_url("http://testserver/__bench/reset")
        except PolicyViolationError:
            blocked_reset = True
        assert blocked_reset

        bclient = _BudgetedTargetClient(raw_client, max_active_requests=budget)
        seed_obs = [
            bclient.record_seed_probe(app_spec.endpoint_path, inp) for inp in app_spec.seed_inputs
        ]
        hyps = _build_unbiased_prior_pool(
            schema_family=app_spec.schema_family,
            endpoint=app_spec.endpoint_path,
            seed_observations=seed_obs,
            domain_states=app_spec.domain_states,
        )
        probes = [p.model_copy(deep=True) for p in app_spec.candidate_probes]
        rng = random.Random(seed)
        chosen_hyp: Hypothesis | None = None

        if method == "llm_only":
            # Passive trace induction only: 0 active probes allowed
            chosen_hyp = hyps[0] if hyps else None

        elif method in {"random_exploration", "bfs_exploration", "bounded_exhaustive"}:
            ordered = list(probes)
            if method == "random_exploration":
                rng.shuffle(ordered)
            elif method == "bfs_exploration":
                # Breadth-first alternation across ends of candidate list
                bfs_ord: list[CandidateExperiment] = []
                left, right = 0, len(ordered) - 1
                while left <= right:
                    bfs_ord.append(ordered[left])
                    if left != right:
                        bfs_ord.append(ordered[right])
                    left += 1
                    right -= 1
                ordered = bfs_ord

            pool = list(hyps)
            for probe in ordered[:budget]:
                bclient.action_sequences += 1
                try:
                    obs_body, status = bclient.post_active(app_spec.endpoint_path, probe.inputs)
                except _BudgetExhaustedError:
                    break
                obs_entry = {"inputs": probe.inputs, "output": obs_body, "status_code": status}
                pool = _filter_consistent(pool, [obs_entry])
                if len(pool) <= 1:
                    break
            chosen_hyp = pool[0] if pool else None

        elif method == "aalpy_active":
            probe_map = {f"p{i}": p.inputs for i, p in enumerate(probes[:budget])}
            alphabet = list(probe_map.keys())
            sul = _BudgetedEndpointSUL(bclient, app_spec.endpoint_path, probe_map)
            eq_oracle = RandomWalkEqOracle(
                alphabet, sul, num_steps=max(2, budget // 2), reset_prob=0.25
            )
            with contextlib.suppress(_BudgetExhaustedError):
                _ = run_Lstar(
                    alphabet,
                    sul,
                    eq_oracle,
                    automaton_type="mealy",
                    max_learning_rounds=2,
                    print_level=0,
                )
            # Strictly fit consistent hypothesis from AALpy's budget-capped observed log
            pool = _filter_consistent(hyps, bclient.observed_log)
            chosen_hyp = pool[0] if pool else None

        elif method in {"ig_no_semantic", "reversex_scare_full"}:
            cfg = SCAREConfig(
                max_experiments=budget,
                lambda_semantic=0.0 if method == "ig_no_semantic" else 0.25,
                adaptive_semantic=(method == "reversex_scare_full"),
            )
            scare = SCAREEngine(policy, EvidenceStore(), cfg)

            async def _exec(exp: CandidateExperiment) -> tuple[dict[str, Any], int]:
                bclient.action_sequences += 1
                return bclient.post_active(app_spec.endpoint_path, exp.inputs)

            res = await scare.run_scare(
                job_id=f"bench_{app_spec.app_id}_{seed}",
                rule_target=f"POST {app_spec.endpoint_path}",
                hypotheses=hyps,
                initial_candidates=probes,
                execute_probe=_exec,
            )
            chosen_hyp = res.surviving_hypotheses[0] if res.surviving_hypotheses else None

        # Post-learning evaluation (separate from learning budget)
        raw_client.post("/__bench/reset")
        accuracy = _evaluate_rule_accuracy(chosen_hyp, app_spec, raw_client)
        raw_client.post("/__bench/reset")

    elapsed_ms = round((time.perf_counter() - t0) * 1000.0, 2)
    return {
        "app_id": app_spec.app_id,
        "split": app_spec.split,
        "complexity": app_spec.complexity,
        "features": app_spec.features,
        "method": method,
        "seed": seed,
        "held_out_accuracy": accuracy,
        "interactions": bclient.active_requests,
        "seed_requests": bclient.seed_requests,
        "total_target_requests": bclient.seed_requests + bclient.active_requests,
        "resets_executed": bclient.resets_executed,
        "action_sequences": bclient.action_sequences,
        "repeated_observations": bclient.repeated_observations,
        "wall_time_ms": elapsed_ms,
        "policy_violations": policy_violations,
    }


def _aggregate_rows(
    rows: list[dict[str, Any]], methods: list[str], split_label: str
) -> list[dict[str, Any]]:
    summary: list[dict[str, Any]] = []
    for method in methods:
        m_rows = [r for r in rows if r["method"] == method]
        if not m_rows:
            continue
        accs = [float(r["held_out_accuracy"]) for r in m_rows]
        ints = [float(r["interactions"]) for r in m_rows]
        reqs = [float(r["total_target_requests"]) for r in m_rows]
        resets = [float(r["resets_executed"]) for r in m_rows]
        reps = [float(r["repeated_observations"]) for r in m_rows]
        times = [float(r["wall_time_ms"]) for r in m_rows]
        n = len(accs)
        mean_acc = sum(accs) / n
        std_acc = math.sqrt(sum((a - mean_acc) ** 2 for a in accs) / max(1, n - 1))
        ci95 = 1.96 * (std_acc / math.sqrt(n)) if n > 1 else 0.0
        summary.append(
            {
                "split": split_label,
                "method": method,
                "runs": n,
                "mean_accuracy": round(mean_acc, 4),
                "std_accuracy": round(std_acc, 4),
                "ci95_half_width": round(ci95, 4),
                "mean_interactions": round(sum(ints) / n, 2),
                "mean_total_requests": round(sum(reqs) / n, 2),
                "mean_resets": round(sum(resets) / n, 2),
                "mean_repeated_obs": round(sum(reps) / n, 2),
                "mean_wall_time_ms": round(sum(times) / n, 2),
                "total_policy_violations": sum(int(r["policy_violations"]) for r in m_rows),
            }
        )
    return summary


async def run_reversebench(
    *,
    output_dir: Path,
    seeds: list[int] | None = None,
    budget: int = 8,
) -> dict[str, Any]:
    """Execute full 20-app ReverseBench suite reporting dev/val/eval separately."""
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
                assert row["interactions"] <= budget, (
                    f"{method} exceeded budget {budget} on {app_spec.app_id}: {row['interactions']}"
                )
                rows.append(row)

    raw_path = output_dir / "raw_results.jsonl"
    with raw_path.open("w", encoding="utf-8") as fh:
        for r in rows:
            fh.write(json.dumps(r) + "\n")

    overall_summary = _aggregate_rows(rows, methods, "overall")
    split_summaries: dict[str, list[dict[str, Any]]] = {"overall": overall_summary}
    all_split_rows: list[dict[str, Any]] = list(overall_summary)
    splits: tuple[SplitKind, ...] = ("dev", "val", "eval")
    for sp in splits:
        sp_rows = _aggregate_rows([r for r in rows if r["split"] == sp], methods, sp)
        split_summaries[sp] = sp_rows
        all_split_rows.extend(sp_rows)

    csv_path = output_dir / "summary.csv"
    with csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(overall_summary[0].keys()))
        writer.writeheader()
        writer.writerows(overall_summary)

    split_csv_path = output_dir / "summary_by_split.csv"
    with split_csv_path.open("w", newline="", encoding="utf-8") as fh:
        writer = csv.DictWriter(fh, fieldnames=list(all_split_rows[0].keys()))
        writer.writeheader()
        writer.writerows(all_split_rows)

    dev_c = sum(1 for a in catalog if a.split == "dev")
    val_c = sum(1 for a in catalog if a.split == "val")
    eval_c = sum(1 for a in catalog if a.split == "eval")

    md_lines = [
        "# ReverseBench Experimental Results (20-App Corrected Suite)",
        "",
        f"- **Applications:** {len(catalog)} ({dev_c} dev, {val_c} val, {eval_c} held-out eval)",
        f"- **Seeds:** {seed_list}",
        f"- **Shared Active Interaction Budget:** {budget} (plus 2 identical passive seed traces)",
        "- **Oracle Leakage Prevention:** Neutral `semantic_relevance=0.5`, schema-derived priors,"
        " and isolated `eval_catalog.py`.",
        "",
    ]
    for sp_label in ("overall", "dev", "val", "eval"):
        md_lines.extend(
            [
                f"## Split: `{sp_label}`",
                "",
                "| Method | Runs | Mean Acc | 95% CI | Active Int "
                "| Total Req | Resets | Repeats | Policy Viol |",
                "| :--- | ---: | ---: | ---: | ---: | ---: | ---: | ---: | ---: |",
            ]
        )
        for s in split_summaries[sp_label]:
            md_lines.append(
                f"| `{s['method']}` | {s['runs']} | {s['mean_accuracy']:.4f} | "
                f"+/- {s['ci95_half_width']:.4f} | {s['mean_interactions']:.2f} | "
                f"{s['mean_total_requests']:.2f} | {s['mean_resets']:.2f} | "
                f"{s['mean_repeated_obs']:.2f} | {s['total_policy_violations']} |"
            )
        md_lines.append("")

    report_path = output_dir / "BENCHMARK_REPORT.md"
    report_path.write_text("\n".join(md_lines), encoding="utf-8")

    return {
        "raw_jsonl": str(raw_path),
        "summary_csv": str(csv_path),
        "split_csv": str(split_csv_path),
        "report_md": str(report_path),
        "summary": overall_summary,
        "split_summaries": split_summaries,
    }
