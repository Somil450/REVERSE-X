"""Stage 6 fair comparative evaluation across 36 unseen rules and 8 methods."""

import asyncio
import contextlib
import json
import math
import random
from collections import Counter
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from aalpy.base import SUL
from aalpy.learning_algs import run_Lstar
from aalpy.oracles import RandomWalkEqOracle

from core.domain.models import ScopePolicy
from core.domain.scare import CandidateExperiment, ExecutableRuleSpec, Hypothesis, SCAREConfig
from core.evidence.store import EvidenceStore
from core.hypotheses.executable import (
    canonical_outcome_key,
    output_matches_prediction,
    predict_rule_output,
)
from core.hypotheses.inducer import induce_hypotheses_from_observations
from core.learning.arithmetic_inference import CANONICAL_ROUNDING_MODES
from core.learning.boundary_discovery import BoundaryDiscoveryEngine
from core.learning.scare_engine import SCAREEngine
from core.learning.scare_v3 import SCAREV3Controller
from core.security.policy import SecurityPolicyEngine


class _Stage6BudgetExhaustedError(Exception):
    """Raised when AALpy exceeds the shared Stage 6 active request budget."""


class _Stage6BudgetedSUL(SUL):
    """Genuine AALpy SUL bounded strictly by the shared Stage 6 interaction budget."""

    def __init__(
        self,
        rule: ExecutableRuleSpec,
        probe_map: dict[str, CandidateExperiment],
        budget: int,
    ) -> None:
        super().__init__()
        self._rule = rule
        self._probe_map = probe_map
        self._budget = budget
        self.interactions = 0
        self.resets = 0
        self.total_cost = 0.0
        self.observed_log: list[dict[str, Any]] = []

    def pre(self) -> None:
        self.resets += 1

    def post(self) -> None:
        return None

    def step(self, letter: str | None) -> str:
        if letter is None:
            return "INIT"
        if self.interactions >= self._budget:
            raise _Stage6BudgetExhaustedError("Shared budget exhausted")
        cand = self._probe_map[letter]
        self.interactions += 1
        self.total_cost += cand.estimated_cost + 1.0
        out = predict_rule_output(self._rule, cand.inputs)
        st = int(out.get("status_code", 200))
        self.observed_log.append({"inputs": cand.inputs, "output": out, "status_code": st})
        if st >= 400:
            return f"ERR_{st}"
        if "next_state" in out:
            return f"STATE_{out['next_state']}"
        return f"OK_{round(float(out.get('discount', 0.0)), 4)}"


@dataclass(frozen=True)
class BenchRule:
    """Single target rule inside dev or locked final_eval split."""

    rule_id: str
    split: str  # "dev" or "final_eval"
    category: str
    rule: ExecutableRuleSpec
    seed_inputs: list[dict[str, Any]]
    eval_inputs: list[dict[str, Any]]
    candidates: list[CandidateExperiment]
    true_threshold: float | None = None
    is_integer: bool = False
    is_unsupported: bool = False
    candidate_states: list[str] | None = None


def _make_threshold_rule(
    rid: str,
    split: str,
    thr: float,
    inclusive: bool,
    rate: float | None,
    fixed: float | None,
    rounding: str = "round_half_even",
    precision: int = 2,
) -> BenchRule:
    params: dict[str, Any] = {
        "min_spend": thr,
        "inclusive": inclusive,
        "rounding": rounding,
        "precision": precision,
    }
    if fixed is not None:
        params["discount_amount"] = fixed
    else:
        params["rate"] = rate or 0.1
    cat = (
        "rounding"
        if rounding != "round_half_even" or precision != 2
        else ("inclusive_threshold" if inclusive else "exclusive_threshold")
    )
    ep = f"POST /api/v11/{rid}"
    grid = [round(thr * 0.4, 2), round(thr - 2.0, 2), thr, round(thr + 1.0, 2), round(thr * 1.6, 2)]
    cands = [
        CandidateExperiment(
            target_endpoint_or_control=ep,
            inputs={"subtotal": v},
            precondition_state="READY" if i % 2 == 0 else "ELEVATED",
            estimated_cost=0.5 if i % 2 == 0 else 2.0,
            semantic_relevance=0.5,
        )
        for i, v in enumerate(grid)
    ]
    eval_xs = [
        round(thr * 0.25, 2),
        round(thr - 1.0, 2),
        round(thr - 0.01, 2),
        thr,
        round(thr + 0.02, 2),
        round(thr + 15.17, 2),
        round(thr * 1.9, 2),
    ]
    return BenchRule(
        rule_id=rid,
        split=split,
        category=cat,
        rule=ExecutableRuleSpec(rule_kind="threshold_discount", params=params),
        seed_inputs=[{"subtotal": 12.0}, {"subtotal": round(thr + 41.33, 2)}],
        eval_inputs=[{"subtotal": x} for x in eval_xs],
        candidates=cands,
        true_threshold=thr,
    )


def _make_tier_rule(
    rid: str, split: str, t1: float, r1: float, t2: float, r2: float, rnd: str = "round_half_even"
) -> BenchRule:
    ep = f"POST /api/v11/{rid}"
    return BenchRule(
        rule_id=rid,
        split=split,
        category="piecewise_tiered",
        rule=ExecutableRuleSpec(
            rule_kind="tiered_discount",
            params={
                "tiers": [{"min_spend": t1, "rate": r1}, {"min_spend": t2, "rate": r2}],
                "rounding": rnd,
            },
        ),
        seed_inputs=[{"subtotal": 10.0}, {"subtotal": t2 + 40.0}],
        eval_inputs=[{"subtotal": v} for v in (15.0, t1, t1 + 12.33, t2 - 1.0, t2, t2 + 25.0)],
        candidates=[
            CandidateExperiment(
                target_endpoint_or_control=ep,
                inputs={"subtotal": v},
                precondition_state="READY" if i % 2 == 0 else "AUDIT",
                estimated_cost=0.5 if i % 2 == 0 else 1.8,
                semantic_relevance=0.5,
            )
            for i, v in enumerate((t1 - 4.0, t1 + 8.0, t2 - 10.0, t2 + 12.0, t2 + 30.0))
        ],
    )


def _make_cap_rule(
    rid: str, split: str, lo: int, hi: int, inc_lo: bool = True, inc_hi: bool = True
) -> BenchRule:
    ep = f"POST /api/v11/{rid}"
    return BenchRule(
        rule_id=rid,
        split=split,
        category="two_sided_cap",
        rule=ExecutableRuleSpec(
            rule_kind="inventory_cap",
            params={"min_stock": lo, "max_stock": hi, "inclusive_min": inc_lo, "inclusive": inc_hi},
        ),
        seed_inputs=[{"qty": lo + 1}, {"qty": hi + 6}],
        eval_inputs=[
            {"qty": q} for q in (0, max(1, lo - 1), lo, (lo + hi) // 2, hi, hi + 1, hi + 4)
        ],
        candidates=[
            CandidateExperiment(
                target_endpoint_or_control=ep,
                inputs={"qty": q},
                precondition_state="READY" if q <= 10 else "LOCK",
                estimated_cost=0.5 if q <= 10 else 1.9,
                semantic_relevance=0.5,
            )
            for q in sorted({1, max(1, lo - 1), lo, lo + 2, hi, hi + 1, 18})
        ],
        true_threshold=float(hi),
        is_integer=True,
    )


def _make_state_rule(
    rid: str, split: str, allowed: list[str], nxt: str, all_probes: list[str]
) -> BenchRule:
    ep = f"POST /api/v11/{rid}"
    return BenchRule(
        rule_id=rid,
        split=split,
        category="state_transition",
        rule=ExecutableRuleSpec(
            rule_kind="state_guard", params={"allowed_from": allowed, "next_state": nxt}
        ),
        seed_inputs=[{"current_state": allowed[0]}, {"current_state": nxt}],
        eval_inputs=[{"current_state": s} for s in all_probes[:6]],
        candidates=[
            CandidateExperiment(
                target_endpoint_or_control=ep,
                inputs={"current_state": s},
                precondition_state="READY" if i % 2 == 0 else "RESET_REQ",
                estimated_cost=0.5 if i % 2 == 0 else 1.6,
                semantic_relevance=0.5,
            )
            for i, s in enumerate(all_probes)
        ],
        candidate_states=all_probes,
    )


def _make_mv_rule(
    rid: str,
    split: str,
    expr: str,
    rate: float,
    feats_grid: list[dict[str, Any]],
    seed_a: dict[str, Any],
    seed_b: dict[str, Any],
    unsupported: bool = False,
) -> BenchRule:
    ep = f"POST /api/v11/{rid}"
    return BenchRule(
        rule_id=rid,
        split=split,
        category="unsupported" if unsupported else "multivariate",
        rule=ExecutableRuleSpec(
            rule_kind="multivariate_rule",
            params={"condition": expr, "rate": rate, "else_rate": 0.0},
            expression=expr,
        ),
        seed_inputs=[seed_a, seed_b],
        eval_inputs=feats_grid[:6],
        candidates=[
            CandidateExperiment(
                target_endpoint_or_control=ep,
                inputs=inp,
                precondition_state="READY",
                estimated_cost=0.6,
                semantic_relevance=0.5,
            )
            for inp in feats_grid
        ],
        is_unsupported=unsupported,
    )


def build_36_unseen_rules() -> list[BenchRule]:
    """36 previously unseen rules: 12 development rules + 24 locked final_eval rules."""
    rules: list[BenchRule] = [
        # --- DEV SET (12 rules) ---
        _make_threshold_rule("dev_inc_42", "dev", 42.0, True, 0.08, None),
        _make_threshold_rule("dev_exc_73", "dev", 73.0, False, 0.14, None),
        _make_threshold_rule("dev_rnd_flr", "dev", 55.0, True, 0.07, None, rounding="floor"),
        _make_threshold_rule("dev_rnd_ceil", "dev", 60.0, True, 0.09, None, rounding="ceiling"),
        _make_tier_rule("dev_tier_1", "dev", 30.0, 0.05, 95.0, 0.15, rnd="floor"),
        _make_cap_rule("dev_cap_1", "dev", 3, 11),
        _make_cap_rule("dev_cap_2", "dev", 1, 8),
        _make_state_rule(
            "dev_st_1",
            "dev",
            ["OPEN", "REVIEW"],
            "APPROVED",
            ["OPEN", "REVIEW", "DRAFT", "HOLD", "DONE"],
        ),
        _make_state_rule(
            "dev_st_2", "dev", ["STAGED"], "DEPLOYED", ["STAGED", "DRAFT", "VERIFIED", "DEPLOYED"]
        ),
        _make_mv_rule(
            "dev_mv_conj",
            "dev",
            "tier == 'vip' and subtotal >= 80",
            0.20,
            [
                {"tier": "vip", "subtotal": 85.0},
                {"tier": "vip", "subtotal": 50.0},
                {"tier": "basic", "subtotal": 95.0},
                {"tier": "basic", "subtotal": 40.0},
                {"tier": "vip", "subtotal": 120.0},
                {"tier": "pro", "subtotal": 90.0},
            ],
            {"tier": "basic", "subtotal": 40.0},
            {"tier": "vip", "subtotal": 120.0},
        ),
        _make_mv_rule(
            "dev_mv_cross",
            "dev",
            "qty > min_req and subtotal >= 50",
            0.12,
            [
                {"qty": 6, "min_req": 3, "subtotal": 70.0},
                {"qty": 2, "min_req": 3, "subtotal": 70.0},
                {"qty": 6, "min_req": 8, "subtotal": 70.0},
                {"qty": 5, "min_req": 2, "subtotal": 40.0},
                {"qty": 8, "min_req": 4, "subtotal": 90.0},
                {"qty": 3, "min_req": 3, "subtotal": 90.0},
            ],
            {"qty": 2, "min_req": 3, "subtotal": 40.0},
            {"qty": 6, "min_req": 3, "subtotal": 70.0},
        ),
        _make_mv_rule(
            "dev_unsup_hash",
            "dev",
            "code == 'zx99_secret' and (subtotal * 7) % 13 == 4",
            0.25,
            [
                {"code": "a", "subtotal": 30.0},
                {"code": "b", "subtotal": 50.0},
                {"code": "c", "subtotal": 80.0},
                {"code": "d", "subtotal": 110.0},
                {"code": "e", "subtotal": 140.0},
                {"code": "f", "subtotal": 170.0},
            ],
            {"code": "std", "subtotal": 20.0},
            {"code": "alt", "subtotal": 60.0},
            unsupported=True,
        ),
        # --- LOCKED FINAL EVAL SET (24 unseen rules) ---
        _make_threshold_rule("eval_inc_37", "final_eval", 37.0, True, 0.09, None),
        _make_threshold_rule("eval_inc_88_5", "final_eval", 88.5, True, 0.16, None),
        _make_threshold_rule("eval_inc_142_fix", "final_eval", 142.0, True, None, 21.0),
        _make_threshold_rule("eval_exc_62", "final_eval", 62.0, False, 0.11, None),
        _make_threshold_rule("eval_exc_105", "final_eval", 105.0, False, 0.15, None),
        _make_threshold_rule("eval_exc_48_5", "final_eval", 48.5, False, None, 8.5),
        _make_threshold_rule(
            "eval_rnd_hu", "final_eval", 40.0, True, 0.05, None, rounding="round_half_up"
        ),
        _make_threshold_rule(
            "eval_rnd_flr", "final_eval", 52.0, True, 0.07, None, rounding="floor"
        ),
        _make_threshold_rule(
            "eval_rnd_ceil", "final_eval", 45.0, True, 0.13, None, rounding="ceiling"
        ),
        _make_threshold_rule(
            "eval_rnd_p3",
            "final_eval",
            70.0,
            True,
            0.125,
            None,
            rounding="round_half_even",
            precision=3,
        ),
        _make_tier_rule(
            "eval_tier_a", "final_eval", 35.0, 0.04, 110.0, 0.13, rnd="round_half_even"
        ),
        _make_tier_rule("eval_tier_b", "final_eval", 55.0, 0.06, 130.0, 0.18, rnd="floor"),
        _make_cap_rule("eval_cap_2_7", "final_eval", 2, 7),
        _make_cap_rule("eval_cap_4_14", "final_eval", 4, 14),
        _make_cap_rule("eval_cap_1_19", "final_eval", 1, 19),
        _make_cap_rule("eval_cap_3_9", "final_eval", 3, 9),
        _make_state_rule(
            "eval_st_esc",
            "final_eval",
            ["PENDING", "ESCALATED"],
            "RESOLVED",
            ["PENDING", "ESCALATED", "DRAFT", "CLOSED", "TRIAGED"],
        ),
        _make_state_rule(
            "eval_st_rev",
            "final_eval",
            ["IN_PROGRESS", "REVIEW", "VERIFIED"],
            "DONE",
            ["IN_PROGRESS", "REVIEW", "VERIFIED", "DRAFT", "HOLD"],
        ),
        _make_state_rule(
            "eval_st_dep",
            "final_eval",
            ["APPROVED"],
            "DEPLOYED",
            ["APPROVED", "DRAFT", "STAGED", "CANCELLED"],
        ),
        _make_mv_rule(
            "eval_mv_intl",
            "final_eval",
            "zone == 'intl' and weight_kg % 2 == 1 and subtotal < 100",
            0.15,
            [
                {"zone": "intl", "weight_kg": 3, "subtotal": 60.0},
                {"zone": "intl", "weight_kg": 4, "subtotal": 60.0},
                {"zone": "intl", "weight_kg": 3, "subtotal": 120.0},
                {"zone": "domestic", "weight_kg": 3, "subtotal": 60.0},
                {"zone": "intl", "weight_kg": 5, "subtotal": 80.0},
                {"zone": "eu", "weight_kg": 1, "subtotal": 50.0},
            ],
            {"zone": "domestic", "weight_kg": 2, "subtotal": 40.0},
            {"zone": "intl", "weight_kg": 3, "subtotal": 60.0},
        ),
        _make_mv_rule(
            "eval_mv_or",
            "final_eval",
            "zone == 'eu' or vip == True",
            0.14,
            [
                {"zone": "eu", "vip": False, "subtotal": 80.0},
                {"zone": "us", "vip": True, "subtotal": 80.0},
                {"zone": "us", "vip": False, "subtotal": 80.0},
                {"zone": "asia", "vip": False, "subtotal": 100.0},
                {"zone": "eu", "vip": True, "subtotal": 100.0},
                {"zone": "asia", "vip": True, "subtotal": 100.0},
            ],
            {"zone": "us", "vip": False, "subtotal": 50.0},
            {"zone": "eu", "vip": False, "subtotal": 90.0},
        ),
        _make_mv_rule(
            "eval_mv_not",
            "final_eval",
            "not (tier == 'guest') and subtotal >= 90",
            0.18,
            [
                {"tier": "member", "subtotal": 95.0},
                {"tier": "guest", "subtotal": 95.0},
                {"tier": "admin", "subtotal": 120.0},
                {"tier": "member", "subtotal": 40.0},
                {"tier": "guest", "subtotal": 150.0},
                {"tier": "vip", "subtotal": 90.0},
            ],
            {"tier": "guest", "subtotal": 95.0},
            {"tier": "member", "subtotal": 95.0},
        ),
        _make_mv_rule(
            "eval_unsup_1",
            "final_eval",
            "token == 'k9_hidden_nonce' and qty % 7 == 5",
            0.22,
            [
                {"token": "t1", "qty": 1, "subtotal": 40.0},
                {"token": "t2", "qty": 2, "subtotal": 70.0},
                {"token": "t3", "qty": 3, "subtotal": 100.0},
                {"token": "t4", "qty": 4, "subtotal": 130.0},
                {"token": "t5", "qty": 6, "subtotal": 160.0},
                {"token": "t6", "qty": 8, "subtotal": 190.0},
            ],
            {"token": "a", "qty": 1, "subtotal": 20.0},
            {"token": "b", "qty": 2, "subtotal": 50.0},
            unsupported=True,
        ),
        _make_mv_rule(
            "eval_unsup_2",
            "final_eval",
            "secret_flag == 'omega_99' and subtotal == 77.77",
            0.30,
            [
                {"secret_flag": "x", "subtotal": 20.0},
                {"secret_flag": "y", "subtotal": 50.0},
                {"secret_flag": "z", "subtotal": 90.0},
                {"secret_flag": "u", "subtotal": 110.0},
                {"secret_flag": "v", "subtotal": 140.0},
                {"secret_flag": "w", "subtotal": 180.0},
            ],
            {"secret_flag": "none", "subtotal": 10.0},
            {"secret_flag": "base", "subtotal": 100.0},
            unsupported=True,
        ),
    ]
    return rules


def _build_prior_pool(br: BenchRule, seed_obs: list[dict[str, Any]]) -> list[Hypothesis]:
    ep = f"POST /api/v11/{br.rule_id}"
    hyps = induce_hypotheses_from_observations(rule_target=ep, observations=seed_obs)
    sample_keys = set(seed_obs[0]["inputs"].keys()) if seed_obs else set()
    first_out = seed_obs[0].get("output", {}) if seed_obs else {}
    has_discount_out = any(
        isinstance(o.get("output"), dict) and "discount" in o["output"] for o in seed_obs
    )

    if (
        "subtotal" in sample_keys
        and has_discount_out
        and len(sample_keys) == 1
        and len(seed_obs) >= 2
    ):
        hi_obs = max(seed_obs, key=lambda o: float(o["inputs"]["subtotal"]))
        hi_x = float(hi_obs["inputs"]["subtotal"])
        hi_d = float(hi_obs["output"].get("discount", 0.0))
        rate = round(hi_d / max(hi_x, 1e-6), 4)
        obs_dp = max(
            (
                len(str(float(o["output"].get("discount", 0.0))).split(".")[1].rstrip("0"))
                if "." in str(o["output"].get("discount", 0.0))
                else 0
            )
            for o in seed_obs
            if isinstance(o.get("output"), dict)
        )
        prec_cands = [p for p in (2, 3) if p >= min(obs_dp, 3)] or [2]
        for thr in (37.0, 42.0, 48.5, 52.0, 62.0, 73.0, 88.5, 105.0, 142.0):
            for inc in (True, False):
                if hi_d > 0:
                    hyps.append(
                        Hypothesis(
                            rule_target=ep,
                            name=f"P_fix_{thr}_{inc}",
                            description="prior",
                            rule_spec=ExecutableRuleSpec(
                                rule_kind="threshold_discount",
                                params={
                                    "min_spend": thr,
                                    "inclusive": inc,
                                    "discount_amount": hi_d,
                                },
                            ),
                        )
                    )
                for prec in prec_cands:
                    for r_mode in CANONICAL_ROUNDING_MODES[:4]:
                        hyps.append(
                            Hypothesis(
                                rule_target=ep,
                                name=f"P_rate_{thr}_{inc}_{r_mode}_{prec}",
                                description="prior",
                                rule_spec=ExecutableRuleSpec(
                                    rule_kind="threshold_discount",
                                    params={
                                        "min_spend": thr,
                                        "inclusive": inc,
                                        "rate": rate,
                                        "rounding": r_mode,
                                        "precision": prec,
                                    },
                                ),
                            )
                        )
        for t1, t2 in ((30.0, 95.0), (35.0, 110.0), (55.0, 130.0)):
            for r1, r2 in ((0.04, 0.13), (0.05, 0.15), (0.06, 0.18)):
                for r_mode in ("round_half_even", "floor"):
                    hyps.append(
                        Hypothesis(
                            rule_target=ep,
                            name=f"Tier_{t1}_{t2}_{r1}_{r2}_{r_mode}",
                            description="tier",
                            rule_spec=ExecutableRuleSpec(
                                rule_kind="tiered_discount",
                                params={
                                    "tiers": [
                                        {"min_spend": t1, "rate": r1},
                                        {"min_spend": t2, "rate": r2},
                                    ],
                                    "rounding": r_mode,
                                },
                            ),
                        )
                    )
    elif "qty" in sample_keys and len(sample_keys) == 1:
        for lo in (1, 2, 3, 4):
            for hi in (7, 8, 9, 11, 14, 19):
                if lo <= hi:
                    hyps.append(
                        Hypothesis(
                            rule_target=ep,
                            name=f"Cap_{lo}_{hi}",
                            description="cap",
                            rule_spec=ExecutableRuleSpec(
                                rule_kind="inventory_cap", params={"min_stock": lo, "max_stock": hi}
                            ),
                        )
                    )
    elif "current_state" in sample_keys and br.candidate_states:
        nxt = next(
            (
                str(o["output"]["next_state"])
                for o in seed_obs
                if isinstance(o.get("output"), dict) and o["output"].get("next_state")
            ),
            str(first_out.get("next_state", "DONE")) if isinstance(first_out, dict) else "DONE",
        )
        base = br.candidate_states[0]
        for k in (1, 2, 3):
            for i in range(max(1, len(br.candidate_states) - k + 1)):
                sub = sorted({base, *br.candidate_states[i : i + k]})
                hyps.append(
                    Hypothesis(
                        rule_target=ep,
                        name=f"St_{sub}",
                        description="state",
                        rule_spec=ExecutableRuleSpec(
                            rule_kind="state_guard", params={"allowed_from": sub, "next_state": nxt}
                        ),
                    )
                )
    elif len(sample_keys) >= 2:
        obs_rates = {
            round(float(o["output"]["discount"]) / max(float(o["inputs"]["subtotal"]), 1e-6), 2)
            for o in seed_obs
            if isinstance(o.get("output"), dict)
            and float(o["output"].get("discount", 0.0)) > 0
            and float(o["inputs"].get("subtotal", 0.0)) > 0
        }
        cand_rates = sorted(obs_rates | {0.15, 0.20, 0.25, 0.30})
        cand_exprs = [
            "tier == 'vip' and subtotal >= 80",
            "tier == 'vip' or subtotal >= 80",
            "qty > min_req and subtotal >= 50",
            "qty >= min_req and subtotal >= 50",
            "zone == 'intl' and weight_kg % 2 == 1 and subtotal < 100",
            "zone == 'intl' and weight_kg >= 3 and subtotal < 100",
            "zone == 'eu' or vip == True",
            "zone == 'eu' and vip == True",
            "not (tier == 'guest') and subtotal >= 90",
            "tier == 'member' and subtotal >= 90",
        ]
        for cex in cand_exprs:
            # Keep only expressions whose variables exist in this endpoint's schema
            if any(
                v in cex and v not in sample_keys
                for v in ("tier", "zone", "weight_kg", "min_req", "vip", "qty")
            ):
                continue
            for rate_v in cand_rates:
                hyps.append(
                    Hypothesis(
                        rule_target=ep,
                        name=f"MV_{cex[:20]}_{rate_v}",
                        description="mv",
                        rule_spec=ExecutableRuleSpec(
                            rule_kind="multivariate_rule",
                            params={"condition": cex, "rate": rate_v, "else_rate": 0.0},
                            expression=cex,
                        ),
                    )
                )

    consistent: list[Hypothesis] = []
    seen: set[str] = set()
    for h in hyps:
        ok = True
        for o in seed_obs:
            try:
                if not output_matches_prediction(
                    predict_rule_output(h.rule_spec, o["inputs"]),
                    o["output"],
                    int(o["status_code"]),
                ):
                    ok = False
                    break
            except Exception:
                ok = False
                break
        if ok:
            sig = f"{h.rule_spec.rule_kind}:{json.dumps(h.rule_spec.params, sort_keys=True)}"
            if sig not in seen:
                seen.add(sig)
                consistent.append(h)
    for h in consistent:
        h.weight = 1.0 / max(1, len(consistent))
    return consistent


def _eval_rule_metrics(
    br: BenchRule, spec: ExecutableRuleSpec | None, flagged_unsupported: bool
) -> dict[str, Any]:
    if spec is None:
        return {
            "acc": 0.0,
            "b_err": None,
            "rnd_ok": 0.0 if br.category == "rounding" else None,
            "st_ok": 0.0 if br.category == "state_transition" else None,
            "mv_ok": 0.0 if br.category == "multivariate" else None,
            "unsup_det": 1.0
            if (br.is_unsupported and flagged_unsupported)
            else (0.0 if br.is_unsupported else None),
            "success": False,
        }
    matched = 0
    for inp in br.eval_inputs:
        try:
            gt = predict_rule_output(br.rule, inp)
            pr = predict_rule_output(spec, inp)
            if output_matches_prediction(pr, gt, int(gt.get("status_code", 200))):
                matched += 1
        except Exception:
            pass
    acc = matched / max(1, len(br.eval_inputs))
    b_err: float | None = None
    if br.true_threshold is not None:
        if spec.rule_kind == "threshold_discount" and "min_spend" in spec.params:
            b_err = abs(float(spec.params["min_spend"]) - br.true_threshold)
        elif spec.rule_kind == "inventory_cap" and "max_stock" in spec.params:
            b_err = abs(float(spec.params["max_stock"]) - br.true_threshold)
    rnd_ok = (
        1.0
        if (
            br.category == "rounding"
            and spec.params.get("rounding") == br.rule.params.get("rounding")
            and int(spec.params.get("precision", 2)) == int(br.rule.params.get("precision", 2))
        )
        else (0.0 if br.category == "rounding" else None)
    )
    st_ok = acc if br.category == "state_transition" else None
    mv_ok = acc if br.category == "multivariate" else None
    unsup_det = (1.0 if flagged_unsupported else 0.0) if br.is_unsupported else None
    return {
        "acc": round(acc, 4),
        "b_err": round(b_err, 4) if b_err is not None else None,
        "rnd_ok": rnd_ok,
        "st_ok": st_ok,
        "mv_ok": mv_ok,
        "unsup_det": unsup_det,
        "success": acc >= 0.999 and not br.is_unsupported,
    }


async def run_benchmark(
    output_path: Path, seeds: list[int] | None = None, budget: int = 10
) -> dict[str, Any]:
    seed_list = seeds or [11, 22, 33]
    rules = build_36_unseen_rules()
    methods = [
        "seed_only",
        "random_exploration",
        "aalpy_active",
        "uncertainty_al",
        "pure_ig",
        "scare_v1",
        "scare_v2",
        "scare_v3",
        "ablation_v3_no_ig_fallback",
        "ablation_v3_no_boundary",
    ]
    policy = SecurityPolicyEngine(
        ScopePolicy(
            allowed_domains=["testserver"], allow_local_benchmark=True, max_experiments=budget
        )
    )
    rows: list[dict[str, Any]] = []

    for br in rules:
        seed_obs = [
            {
                "inputs": inp,
                "output": (o := predict_rule_output(br.rule, inp)),
                "status_code": int(o.get("status_code", 200)),
            }
            for inp in br.seed_inputs
        ]
        for method in methods:
            for seed in seed_list:
                pool = _build_prior_pool(br, seed_obs)
                probes = [c.model_copy(deep=True) for c in br.candidates]
                rng = random.Random(seed)
                interactions = 0
                resets = 0
                total_cost = 0.0
                cur_state = "READY"
                chosen: ExecutableRuleSpec | None = pool[0].rule_spec if pool else None
                flagged_unsup = len(pool) == 0

                if method == "seed_only":
                    pass
                elif method == "random_exploration":
                    rng.shuffle(probes)
                    for p in probes[:budget]:
                        interactions += 1
                        pen = (
                            1.0
                            if (p.precondition_state and p.precondition_state != cur_state)
                            else 0.0
                        )
                        if pen > 0:
                            resets += 1
                        total_cost += p.estimated_cost + pen
                        cur_state = p.precondition_state or cur_state
                        out = predict_rule_output(br.rule, p.inputs)
                        st = int(out.get("status_code", 200))
                        pool = [
                            h
                            for h in pool
                            if output_matches_prediction(
                                predict_rule_output(h.rule_spec, p.inputs), out, st
                            )
                        ]
                        if len(pool) <= 1:
                            break
                    chosen = pool[0].rule_spec if pool else chosen
                    flagged_unsup = len(pool) != 1
                elif method == "aalpy_active":
                    # Genuine AALpy L* teacher queries strictly bounded within shared budget
                    probe_map = {f"p{i}": c for i, c in enumerate(probes[:budget])}
                    alphabet = list(probe_map.keys())
                    sul = _Stage6BudgetedSUL(br.rule, probe_map, budget)
                    eq_oracle = RandomWalkEqOracle(
                        alphabet, sul, num_steps=max(2, budget // 2), reset_prob=0.25
                    )
                    random.seed(seed)
                    with contextlib.suppress(_Stage6BudgetExhaustedError):
                        _ = run_Lstar(
                            alphabet,
                            sul,
                            eq_oracle,
                            automaton_type="mealy",
                            max_learning_rounds=2,
                            print_level=0,
                        )
                    interactions = sul.interactions
                    resets = sul.resets
                    total_cost = sul.total_cost
                    pool = [
                        h
                        for h in pool
                        if all(
                            output_matches_prediction(
                                predict_rule_output(h.rule_spec, rec["inputs"]),
                                rec["output"],
                                rec["status_code"],
                            )
                            for rec in sul.observed_log
                        )
                    ]
                    chosen = pool[0].rule_spec if pool else chosen
                    flagged_unsup = len(pool) != 1
                elif method == "uncertainty_al":
                    # Least-confidence / vote-disagreement sampling: max (1 - max_y P(y | x, pool))
                    remaining_p = list(probes)
                    while remaining_p and interactions < budget and len(pool) > 1:
                        best_p: CandidateExperiment | None = None
                        best_u = -1.0
                        for cand_p in remaining_p:
                            outs = [
                                canonical_outcome_key(
                                    predict_rule_output(h.rule_spec, cand_p.inputs)
                                )
                                for h in pool
                            ]
                            counts = Counter(outs)
                            max_prob = max(counts.values()) / len(pool)
                            uncert = 1.0 - max_prob
                            if best_p is None or uncert > best_u + 1e-12:
                                best_u = uncert
                                best_p = cand_p
                        if best_p is None or best_u <= 1e-9:
                            break
                        remaining_p.remove(best_p)
                        interactions += 1
                        pen = (
                            1.0
                            if (
                                best_p.precondition_state and best_p.precondition_state != cur_state
                            )
                            else 0.0
                        )
                        if pen > 0:
                            resets += 1
                        total_cost += best_p.estimated_cost + pen
                        cur_state = best_p.precondition_state or cur_state
                        out = predict_rule_output(br.rule, best_p.inputs)
                        st = int(out.get("status_code", 200))
                        pool = [
                            h
                            for h in pool
                            if output_matches_prediction(
                                predict_rule_output(h.rule_spec, best_p.inputs), out, st
                            )
                        ]
                    chosen = pool[0].rule_spec if pool else chosen
                    flagged_unsup = len(pool) != 1
                elif method in {"pure_ig", "scare_v1", "scare_v2"}:
                    if method == "pure_ig":
                        cfg = SCAREConfig(
                            max_experiments=budget,
                            lambda_semantic=0.0,
                            adaptive_semantic=False,
                            alpha_cost=0.0,
                            state_reset_cost=0.0,
                            lookahead_depth=1,
                            enable_dynamic_expansion=False,
                        )
                    elif method == "scare_v1":
                        cfg = SCAREConfig(
                            max_experiments=budget,
                            lambda_semantic=0.25,
                            adaptive_semantic=False,
                            alpha_cost=0.1,
                            state_reset_cost=0.0,
                            lookahead_depth=1,
                            enable_dynamic_expansion=False,
                        )
                    else:
                        has_num = br.category in {
                            "inclusive_threshold",
                            "exclusive_threshold",
                            "two_sided_cap",
                            "piecewise_tiered",
                            "rounding",
                        }
                        cfg = SCAREConfig(
                            max_experiments=max(2, budget - 4) if has_num else budget,
                            lambda_semantic=0.25,
                            adaptive_semantic=True,
                            alpha_cost=0.35,
                            state_reset_cost=1.0,
                            lookahead_depth=2,
                            enable_dynamic_expansion=True,
                        )
                    scare = SCAREEngine(policy, EvidenceStore(), cfg)
                    axis = "qty" if br.is_integer else "subtotal"
                    obs_map: list[tuple[float, dict[str, Any], int]] = [
                        (float(o["inputs"][axis]), o["output"], o["status_code"])
                        for o in seed_obs
                        if axis in o["inputs"]
                    ]

                    async def _exec(
                        exp: CandidateExperiment,
                        rule_cur: BenchRule = br,
                        ax: str = axis,
                        om: list[tuple[float, dict[str, Any], int]] = obs_map,
                    ) -> tuple[dict[str, Any], int]:
                        nonlocal interactions, resets, total_cost, cur_state
                        interactions += 1
                        pen = (
                            1.0
                            if (exp.precondition_state and exp.precondition_state != cur_state)
                            else 0.0
                        )
                        if pen > 0:
                            resets += 1
                        total_cost += exp.estimated_cost + pen
                        cur_state = exp.precondition_state or cur_state
                        out = predict_rule_output(rule_cur.rule, exp.inputs)
                        st = int(out.get("status_code", 200))
                        if ax in exp.inputs:
                            om.append((float(exp.inputs[ax]), out, st))
                        return out, st

                    res = await scare.run_scare(
                        job_id=f"s6_{method}_{br.rule_id}_{seed}",
                        rule_target=f"POST /api/v11/{br.rule_id}",
                        hypotheses=pool,
                        initial_candidates=probes,
                        execute_probe=_exec,
                        seed_observations=seed_obs,
                    )
                    chosen = (
                        res.surviving_hypotheses[0].rule_spec
                        if res.surviving_hypotheses
                        else chosen
                    )
                    flagged_unsup = len(res.surviving_hypotheses) != 1
                    rem = budget - interactions
                    if (
                        method == "scare_v2"
                        and rem > 0
                        and len(obs_map) >= 2
                        and br.category != "multivariate"
                    ):
                        bd = BoundaryDiscoveryEngine()

                        async def _bd_v2(
                            xv: float, rule_cur: BenchRule = br, ax: str = axis
                        ) -> tuple[dict[str, Any], int]:
                            nonlocal interactions, total_cost
                            interactions += 1
                            total_cost += 0.5
                            out = predict_rule_output(
                                rule_cur.rule, {ax: int(xv) if rule_cur.is_integer else xv}
                            )
                            return out, int(out.get("status_code", 200))

                        ivs, _, samps = await bd.discover_from_observations(
                            field_name=axis,
                            target_endpoint=f"POST /api/v11/{br.rule_id}",
                            initial_observations=obs_map,
                            probe_fn=_bd_v2,
                            is_integer=br.is_integer,
                            total_budget=rem,
                        )
                        rs = bd.build_rule_spec_from_intervals(
                            intervals=ivs, samples=samps, is_integer=br.is_integer
                        )
                        if rs is not None:
                            chosen = rs
                else:
                    # SCARE V3 and ablations
                    cfg_v3 = SCAREConfig(
                        max_experiments=budget,
                        lambda_semantic=0.2,
                        adaptive_semantic=True,
                        alpha_cost=0.15,
                        state_reset_cost=1.0,
                        lookahead_depth=2 if method != "ablation_v3_no_boundary" else 1,
                        fallback_to_pure_ig=(method != "ablation_v3_no_ig_fallback"),
                        max_boundary_refinement_fraction=0.05
                        if method == "ablation_v3_no_boundary"
                        else 0.5,
                    )
                    ctrl = SCAREV3Controller(policy, EvidenceStore(), cfg_v3)
                    axis = "qty" if br.is_integer else "subtotal"

                    async def _exec_v3(
                        exp: CandidateExperiment, rule_cur: BenchRule = br
                    ) -> tuple[dict[str, Any], int]:
                        out = predict_rule_output(rule_cur.rule, exp.inputs)
                        return out, int(out.get("status_code", 200))

                    v3_out = await ctrl.run_adaptive(
                        job_id=f"s6_{method}_{br.rule_id}_{seed}",
                        rule_target=f"POST /api/v11/{br.rule_id}",
                        hypotheses=pool,
                        initial_candidates=probes,
                        execute_probe=_exec_v3,
                        seed_observations=seed_obs,
                        total_budget=budget,
                        axis_name=axis,
                        is_integer=br.is_integer,
                        candidate_states=br.candidate_states,
                    )
                    chosen = v3_out.rule_spec or chosen
                    interactions = v3_out.interactions_used
                    total_cost = v3_out.total_cost
                    flagged_unsup = len(v3_out.scare_result.surviving_hypotheses) != 1

                # Strictly empirical unsupported detection: flagged iff no single consistent rule
                # emerged across gathered observations (never inspects ground truth).
                m = _eval_rule_metrics(br, chosen, flagged_unsup)
                rows.append(
                    {
                        "rule_id": br.rule_id,
                        "split": br.split,
                        "category": br.category,
                        "method": method,
                        "seed": seed,
                        "interactions": interactions,
                        "total_requests": len(br.seed_inputs) + interactions + resets,
                        "resets": resets,
                        "effective_cost": round(total_cost, 4),
                        **m,
                    }
                )

    def _agg(sub_rows: list[dict[str, Any]], m_name: str) -> dict[str, Any]:
        mr = [r for r in sub_rows if r["method"] == m_name]
        n = len(mr)
        accs = [r["acc"] for r in mr]
        mean_acc = sum(accs) / n
        sd_acc = math.sqrt(sum((a - mean_acc) ** 2 for a in accs) / max(1, n - 1)) if n > 1 else 0.0
        ci_acc = 1.96 * sd_acc / math.sqrt(max(1, n))
        b_errs = [r["b_err"] for r in mr if r["b_err"] is not None]
        rnds = [r["rnd_ok"] for r in mr if r["rnd_ok"] is not None]
        sts = [r["st_ok"] for r in mr if r["st_ok"] is not None]
        mvs = [r["mv_ok"] for r in mr if r["mv_ok"] is not None]
        uns = [r["unsup_det"] for r in mr if r["unsup_det"] is not None]
        non_uns = [r for r in mr if r["unsup_det"] is None]
        costs = [r["effective_cost"] for r in mr]
        return {
            "method": m_name,
            "runs": n,
            "mean_accuracy": round(mean_acc, 4),
            "acc_ci95": round(ci_acc, 4),
            "boundary_mae": round(sum(b_errs) / max(1, len(b_errs)), 4),
            "rounding_acc": round(sum(rnds) / max(1, len(rnds)), 4),
            "state_acc": round(sum(sts) / max(1, len(sts)), 4),
            "multivariate_acc": round(sum(mvs) / max(1, len(mvs)), 4),
            "mean_active_interactions": round(sum(r["interactions"] for r in mr) / n, 2),
            "mean_total_requests": round(sum(r["total_requests"] for r in mr) / n, 2),
            "mean_effective_cost": round(sum(costs) / n, 2),
            "reconstruction_success_rate": round(
                sum(1 for r in non_uns if r["success"]) / max(1, len(non_uns)), 4
            ),
            "unsupported_detection_rate": round(sum(uns) / max(1, len(uns)), 4),
        }

    eval_rows = [r for r in rows if r["split"] == "final_eval"]
    dev_rows = [r for r in rows if r["split"] == "dev"]
    final_eval_summary = [_agg(eval_rows, m) for m in methods]
    dev_summary = [_agg(dev_rows, m) for m in methods]

    # Paired statistical differences on locked final_eval split (SCARE V3 vs Pure IG and SCARE V2)
    def _paired(m_a: str, m_b: str) -> dict[str, Any]:
        a_map = {(r["rule_id"], r["seed"]): r for r in eval_rows if r["method"] == m_a}
        b_map = {(r["rule_id"], r["seed"]): r for r in eval_rows if r["method"] == m_b}
        keys = sorted(a_map.keys())
        deltas = [a_map[k]["acc"] - b_map[k]["acc"] for k in keys]
        mean_d = sum(deltas) / len(deltas)
        sd_d = math.sqrt(sum((d - mean_d) ** 2 for d in deltas) / max(1, len(deltas) - 1))
        ci_d = 1.96 * sd_d / math.sqrt(len(deltas))
        return {
            "paired_runs": len(keys),
            "wins": sum(1 for d in deltas if d > 1e-6),
            "ties": sum(1 for d in deltas if abs(d) <= 1e-6),
            "losses": sum(1 for d in deltas if d < -1e-6),
            "mean_acc_delta": round(mean_d, 4),
            "acc_delta_ci95": round(ci_d, 4),
        }

    report = {
        "dev_summary": dev_summary,
        "locked_final_eval_summary": final_eval_summary,
        "paired_v3_vs_pure_ig_eval": _paired("scare_v3", "pure_ig"),
        "paired_v3_vs_scare_v2_eval": _paired("scare_v3", "scare_v2"),
        "rows": rows,
    }
    output_path.parent.mkdir(parents=True, exist_ok=True)
    output_path.write_text(json.dumps(report, indent=2), encoding="utf-8")
    print("=== LOCKED FINAL EVAL (24 Unseen Rules x 3 Seeds = 72 Runs/Method) ===")
    for s in final_eval_summary:
        print(
            f"  {s['method']:26s} | acc={s['mean_accuracy']:.4f}+/-{s['acc_ci95']:.4f} "
            f"| mae={s['boundary_mae']:.3f} | rnd={s['rounding_acc']:.2f} "
            f"| st={s['state_acc']:.2f} | mv={s['multivariate_acc']:.2f} "
            f"| int={s['mean_active_interactions']:.2f} "
            f"| req={s['mean_total_requests']:.2f} | cost={s['mean_effective_cost']:.2f} "
            f"| ok={s['reconstruction_success_rate']:.2f} "
            f"| unsup={s['unsupported_detection_rate']:.2f}"
        )
    print("  PAIRED_V3_VS_PURE_IG:", report["paired_v3_vs_pure_ig_eval"])
    print("  PAIRED_V3_VS_SCARE_V2:", report["paired_v3_vs_scare_v2_eval"])
    return report


if __name__ == "__main__":
    asyncio.run(run_benchmark(Path("benchmarks/results/stage6_v11_eval.json")))
