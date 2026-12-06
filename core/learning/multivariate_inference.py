"""Multivariate behavioral inference via OFAT probing, decision trees, and Z3 CEGIS."""

import ast
import itertools
import math
from collections import Counter
from collections.abc import Awaitable, Callable
from dataclasses import dataclass, field
from typing import Any

from z3 import And, Bool, Int, Not, Or, Real, Solver, String, StringVal, sat

from core.domain.behavior import IRUnknown
from core.domain.scare import ExecutableRuleSpec
from core.hypotheses.executable import canonical_outcome_key, safe_eval_expr

MultivariateProbeFn = Callable[[dict[str, Any]], Awaitable[tuple[dict[str, Any], int]]]

_DEFAULT_CAT_PROBES: tuple[str, ...] = (
    "intl",
    "international",
    "eu",
    "us",
    "global",
    "domestic",
    "vip",
    "premium",
    "gold",
    "enterprise",
    "pro",
    "standard",
    "basic",
    "admin",
    "manager",
    "staff",
    "guest",
    "member",
    "express",
    "priority",
    "rush",
    "overnight",
    "wholesale",
    "retail",
)


@dataclass(frozen=True)
class FeatureSchema:
    """Inferred domain profile for one payload input variable."""

    name: str
    kind: str  # "categorical", "boolean", "integer", "number"
    observed_values: list[Any]
    candidate_values: list[Any]


@dataclass
class MultivariateInferenceResult:
    """Complete result from multivariate experimentation and rule synthesis."""

    endpoint: str
    rule_spec: ExecutableRuleSpec | None
    candidate_rules: list[ExecutableRuleSpec]
    observations: list[dict[str, Any]]
    active_features: list[str]
    probes_used: int
    explained_ratio: float
    is_supported: bool
    unknowns: list[IRUnknown] = field(default_factory=list)


def _outcome_signature(output: Any, status_code: int) -> tuple[Any, ...]:
    """Extract behavioral outcome label tolerating ephemeral totals/IDs while separating regimes."""
    if status_code >= 400 or (
        isinstance(output, dict) and int(output.get("status_code", status_code)) >= 400
    ):
        return ("rejected", int(status_code))
    if isinstance(output, dict):
        keys: list[tuple[str, Any]] = []
        for k in sorted(output.keys()):
            if k in {"id", "created_at", "timestamp", "total"}:
                continue
            v = output[k]
            if isinstance(v, float):
                keys.append((k, round(v, 4)))
            elif isinstance(v, (int, bool, str)) or v is None:
                keys.append((k, v))
        if keys:
            return ("ok", tuple(keys))
    return ("ok", canonical_outcome_key(output))


_NUMERIC_SCALAR_NAMES = frozenset(
    {
        "subtotal",
        "amount",
        "price",
        "total",
        "cost",
        "fee",
        "rate",
        "tax",
        "budget",
        "balance",
        "revenue",
        "discount",
        "threshold",
        "surcharge",
        "penalty",
        "income",
        "salary",
    }
)


def _infer_features(
    observations: list[dict[str, Any]], ui_tokens: list[str] | None = None
) -> list[FeatureSchema]:
    """Infer feature types and candidate exploration values from samples + UI vocabulary."""
    all_keys: list[str] = []
    vals_by_key: dict[str, list[Any]] = {}
    for obs in observations:
        inp = obs.get("inputs", {})
        if not isinstance(inp, dict):
            continue
        for k, v in inp.items():
            if k not in vals_by_key:
                all_keys.append(k)
                vals_by_key[k] = []
            vals_by_key[k].append(v)

    extra_tokens = [t for t in (ui_tokens or []) if 2 <= len(t) <= 20]
    schemas: list[FeatureSchema] = []
    for k in all_keys:
        vals = vals_by_key[k]
        if any(isinstance(v, bool) for v in vals):
            obs_b: list[Any] = list(dict.fromkeys(bool(v) for v in vals))
            schemas.append(FeatureSchema(k, "boolean", obs_b, [True, False]))
        elif all(isinstance(v, str) for v in vals):
            obs_s: list[Any] = list(dict.fromkeys(str(v) for v in vals))
            kl = k.lower()
            domain_first: tuple[str, ...]
            if any(w in kl for w in ("zone", "region", "area", "country", "geo")):
                domain_first = ("intl", "eu", "us", "international", "global", "domestic")
            elif any(w in kl for w in ("tier", "plan", "role", "level", "rank", "group")):
                domain_first = ("vip", "premium", "admin", "pro", "gold", "member", "guest")
            elif any(w in kl for w in ("mode", "speed", "ship", "priority", "class")):
                domain_first = ("express", "priority", "rush", "overnight", "standard", "basic")
            else:
                domain_first = _DEFAULT_CAT_PROBES
            merged_cat: list[str] = list(domain_first)
            for idx_u, tok in enumerate(extra_tokens[:4]):
                if tok not in merged_cat:
                    merged_cat.insert(min(len(merged_cat), idx_u * 2), tok)
            for tok in [*_DEFAULT_CAT_PROBES, *extra_tokens]:
                if tok not in merged_cat:
                    merged_cat.append(tok)
            cands_s: list[Any] = list(obs_s)
            for tok in merged_cat:
                if tok not in cands_s:
                    cands_s.append(tok)
            schemas.append(FeatureSchema(k, "categorical", obs_s, cands_s[:18]))
        elif all(isinstance(v, int) and not isinstance(v, bool) for v in vals):
            obs_i: list[Any] = list(dict.fromkeys(int(v) for v in vals))
            if k.lower() in _NUMERIC_SCALAR_NAMES or any(abs(x) >= 20 for x in obs_i):
                # JS JSON.stringify serializes 40.0/50.0 as int; keep decimal bisection enabled
                obs_f_i: list[Any] = list(dict.fromkeys(float(v) for v in vals))
                cands_f_i: list[Any] = list(
                    dict.fromkeys([*obs_f_i, 10.0, 40.0, 75.0, 100.0, 120.0, 180.0])
                )
                schemas.append(FeatureSchema(k, "number", obs_f_i, cands_f_i))
            else:
                cands_i: list[Any] = list(dict.fromkeys([*obs_i, 1, 2, 3, 4, 5, 6, 7, 10, 15, 25]))
                schemas.append(FeatureSchema(k, "integer", obs_i, cands_i))
        elif all(isinstance(v, (int, float)) and not isinstance(v, bool) for v in vals):
            obs_f: list[Any] = list(dict.fromkeys(float(v) for v in vals))
            cands_f: list[Any] = list(
                dict.fromkeys([*obs_f, 10.0, 40.0, 75.0, 100.0, 120.0, 180.0])
            )
            schemas.append(FeatureSchema(k, "number", obs_f, cands_f))
    return schemas


def _extract_atomic_predicates(
    features: list[FeatureSchema],
    observations: list[dict[str, Any]],
) -> list[str]:
    """Generate candidate atomic boolean predicates over individual and paired features."""
    preds: list[str] = []
    seen: set[str] = set()

    def _add(expr: str) -> None:
        if expr not in seen:
            seen.add(expr)
            preds.append(expr)

    for f in features:
        vals = [
            obs["inputs"].get(f.name)
            for obs in observations
            if isinstance(obs.get("inputs"), dict) and f.name in obs["inputs"]
        ]
        if not vals:
            continue
        if f.kind == "boolean":
            _add(f"{f.name} == True")
            _add(f"{f.name} == False")
        elif f.kind == "categorical":
            uniq = list(dict.fromkeys(str(v) for v in vals))
            for u_str in uniq:
                _add(f"{f.name} == {u_str!r}")
                _add(f"{f.name} != {u_str!r}")
        elif f.kind == "integer":
            ints = sorted({int(v) for v in vals if isinstance(v, (int, float))})
            for u_int in ints:
                _add(f"{f.name} >= {u_int}")
                _add(f"{f.name} < {u_int}")
                _add(f"{f.name} == {u_int}")
            for i in range(len(ints) - 1):
                mid = (ints[i] + ints[i + 1]) / 2.0
                if mid.is_integer():
                    mid_i = int(mid)
                    _add(f"{f.name} >= {mid_i}")
                    _add(f"{f.name} < {mid_i}")
                else:
                    _add(f"{f.name} <= {ints[i]}")
                    _add(f"{f.name} >= {ints[i + 1]}")
            for mod_m in (2, 3, 5):
                rems = {x % mod_m for x in ints}
                if len(rems) >= 2:
                    for r in sorted(rems):
                        _add(f"{f.name} % {mod_m} == {r}")
        elif f.kind == "number":
            nums = sorted({float(v) for v in vals if isinstance(v, (int, float))})
            for i in range(len(nums) - 1):
                mid = round((nums[i] + nums[i + 1]) / 2.0, 4)
                _add(f"{f.name} >= {mid}")
                _add(f"{f.name} < {mid}")
            for u_flt in nums:
                _add(f"{f.name} >= {u_flt}")
                _add(f"{f.name} > {u_flt}")
                _add(f"{f.name} < {u_flt}")
                _add(f"{f.name} <= {u_flt}")

    # Cross-field relational & linear sum comparisons between pairs of numeric features
    num_feats = [f for f in features if f.kind in {"integer", "number"}]
    for f1, f2 in itertools.combinations(num_feats, 2):
        _add(f"{f1.name} > {f2.name}")
        _add(f"{f1.name} >= {f2.name}")
        _add(f"{f1.name} < {f2.name}")
        _add(f"{f1.name} == {f2.name}")
        sums = sorted(
            {
                round(float(obs["inputs"][f1.name]) + float(obs["inputs"][f2.name]), 2)
                for obs in observations
                if isinstance(obs.get("inputs"), dict)
                and isinstance(obs["inputs"].get(f1.name), (int, float))
                and isinstance(obs["inputs"].get(f2.name), (int, float))
            }
        )
        for i in range(len(sums) - 1):
            mid_s = round((sums[i] + sums[i + 1]) / 2.0, 2)
            _add(f"({f1.name} + {f2.name}) >= {mid_s}")
            _add(f"({f1.name} + {f2.name}) < {mid_s}")

    return preds


def _entropy(labels: list[tuple[Any, ...]]) -> float:
    total = len(labels)
    if total == 0:
        return 0.0
    counts = Counter(labels)
    return -sum((c / total) * math.log2(c / total) for c in counts.values() if c > 0)


def _synthesize_decision_tree_branches(
    *,
    observations: list[dict[str, Any]],
    predicates: list[str],
    max_depth: int = 4,
) -> list[dict[str, Any]]:
    """Learn compact decision-tree branches partitioned by maximum information gain."""
    labels = [
        _outcome_signature(o.get("output", {}), int(o.get("status_code", 200)))
        for o in observations
    ]
    if not observations or not labels:
        return []

    def _split(indices: list[int], conds: list[str], depth: int) -> list[dict[str, Any]]:
        sub_labels = [labels[i] for i in indices]
        counts = Counter(sub_labels)
        majority_sig, majority_cnt = counts.most_common(1)[0]
        if len(counts) == 1 or depth >= max_depth:
            # Find representative observation dict matching `majority_sig`
            rep = next(observations[i] for i in indices if labels[i] == majority_sig)
            cond_str = " and ".join(conds) if conds else "True"
            return [_build_branch_from_sample(cond_str, rep, pure=(majority_cnt == len(indices)))]

        base_ent = _entropy(sub_labels)
        best_pred: str | None = None
        best_gain = 0.0
        best_t: list[int] = []
        best_f: list[int] = []

        for p in predicates:
            t_idx: list[int] = []
            f_idx: list[int] = []
            valid = True
            for idx in indices:
                try:
                    res = bool(safe_eval_expr(p, observations[idx].get("inputs", {})))
                except Exception:
                    valid = False
                    break
                if res:
                    t_idx.append(idx)
                else:
                    f_idx.append(idx)
            if not valid or not t_idx or not f_idx:
                continue
            w_ent = (len(t_idx) / len(indices)) * _entropy([labels[i] for i in t_idx]) + (
                len(f_idx) / len(indices)
            ) * _entropy([labels[i] for i in f_idx])
            gain = base_ent - w_ent
            # Tie-break slightly in favor of exact equality/modulo/simple terms
            score = gain - 0.001 * (len(p) / 40.0)
            if gain > 1e-6 and (best_pred is None or score > best_gain):
                best_gain = score
                best_pred = p
                best_t = t_idx
                best_f = f_idx

        if best_pred is None:
            rep = next(observations[i] for i in indices if labels[i] == majority_sig)
            return [
                _build_branch_from_sample(
                    " and ".join(conds) if conds else "True",
                    rep,
                    pure=(majority_cnt == len(indices)),
                )
            ]

        return _split(best_t, [*conds, best_pred], depth + 1) + _split(
            best_f, [*conds, f"not ({best_pred})"], depth + 1
        )

    return _split(list(range(len(observations))), [], 0)


def _build_branch_from_sample(
    cond: str, sample: dict[str, Any], *, pure: bool = True
) -> dict[str, Any]:
    out = sample.get("output", {})
    status = int(sample.get("status_code", 200))
    inp = sample.get("inputs", {})
    if status >= 400 or (isinstance(out, dict) and int(out.get("status_code", status)) >= 400):
        return {"condition": cond, "status_code": status if status >= 400 else 409, "_pure": pure}
    if isinstance(out, dict):
        if "discount" in out:
            disc = float(out.get("discount", 0.0))
            eligible = bool(out.get("eligible", disc > 0))
            if disc == 0.0 or not eligible:
                return {"condition": cond, "discount_amount": 0.0, "eligible": False, "_pure": pure}
            return {"condition": cond, "discount_amount": disc, "eligible": True, "_pure": pure}
        if "surcharge" in out:
            sur = float(out.get("surcharge", 0.0))
            return {
                "condition": cond,
                "result_expr": f"{{'surcharge': {sur}, 'total': round(subtotal + {sur}, 2)}}"
                if "subtotal" in inp
                else f"{{'surcharge': {sur}}}",
                "_pure": pure,
            }
        if "fee" in out:
            fee = float(out.get("fee", 0.0))
            return {
                "condition": cond,
                "result_expr": f"{{'fee': {fee}, 'total': round(subtotal + {fee}, 2)}}"
                if "subtotal" in inp
                else f"{{'fee': {fee}}}",
                "_pure": pure,
            }
        clean = {k: v for k, v in out.items() if k not in {"id", "created_at", "timestamp"}}
        return {"condition": cond, "output": clean, "_pure": pure}
    return {"condition": cond, "output": {"result": out}, "_pure": pure}


def _find_minimal_consistent_conjunctions(
    *,
    observations: list[dict[str, Any]],
    predicates: list[str],
    max_clauses: int = 4,
) -> list[tuple[str, dict[str, Any]]]:
    """Synthesize minimal conjunctive explanations for non-baseline outcomes."""
    if not observations:
        return []
    sigs = [
        _outcome_signature(o.get("output", {}), int(o.get("status_code", 200)))
        for o in observations
    ]
    freq = Counter(sigs)
    if len(freq) <= 1:
        return []
    baseline_sig = freq.most_common(1)[0][0]
    targets = [sig for sig in freq if sig != baseline_sig]

    results: list[tuple[str, dict[str, Any]]] = []
    for tgt_sig in targets:
        pos_idx = [i for i, s in enumerate(sigs) if s == tgt_sig]
        neg_idx = [i for i, s in enumerate(sigs) if s != tgt_sig]
        if not pos_idx or not neg_idx:
            continue

        # Score predicates matching ALL positives while rejecting as many negatives as possible
        matching_all_pos: list[tuple[int, str]] = []
        for p in predicates:
            ok_pos = True
            for i in pos_idx:
                try:
                    if not safe_eval_expr(p, observations[i].get("inputs", {})):
                        ok_pos = False
                        break
                except Exception:
                    ok_pos = False
                    break
            if not ok_pos:
                continue
            neg_rejected = 0
            for j in neg_idx:
                try:
                    if not safe_eval_expr(p, observations[j].get("inputs", {})):
                        neg_rejected += 1
                except Exception:
                    pass
            if neg_rejected > 0:
                matching_all_pos.append((neg_rejected, p))

        matching_all_pos.sort(
            key=lambda item: (
                -item[0],
                1 if ("+" in item[1] or "-" in item[1]) else 0,
                len(item[1]),
            )
        )
        # Deduplicate predicates if an exact conjunction exists within `max_clauses`
        pool_preds = [p for _, p in matching_all_pos[:24]]
        chosen_expr: str | None = None
        for length in range(1, min(max_clauses, len(pool_preds)) + 1):
            for combo in itertools.combinations(pool_preds[:16], length):
                # Keep only conjunctions rejecting all negative samples
                def _rejects_all_neg(
                    c_tuple: tuple[str, ...], negatives: list[int] = neg_idx
                ) -> bool:
                    for j in negatives:
                        env_j = observations[j].get("inputs", {})
                        try:
                            if all(bool(safe_eval_expr(c, env_j)) for c in c_tuple):
                                return False
                        except Exception:
                            return False
                    return True

                if _rejects_all_neg(combo):
                    chosen_expr = " and ".join(combo)
                    break
            if chosen_expr is not None:
                break

        if chosen_expr is not None:
            rep = observations[pos_idx[0]]
            br = _build_branch_from_sample(chosen_expr, rep, pure=True)
            results.append((chosen_expr, br))
    return results


def _z3_distinguish_formulas(
    *,
    expr1: str,
    expr2: str,
    features: list[FeatureSchema],
    observations: list[dict[str, Any]],
) -> dict[str, Any] | None:
    """Use Z3 SMT to synthesize concrete multi-variable input distinguishing `expr1` vs `expr2`."""
    solver = Solver()
    z3_vars: dict[str, Any] = {}
    for f in features:
        if f.kind == "categorical":
            z3_vars[f.name] = String(f.name)
            domain = f.observed_values or f.candidate_values[:4]
            solver.add(Or(*[z3_vars[f.name] == StringVal(str(v)) for v in domain]))
        elif f.kind == "boolean":
            z3_vars[f.name] = Bool(f.name)
        elif f.kind == "integer":
            v = Int(f.name)
            z3_vars[f.name] = v
            solver.add(v >= 1, v <= 20)
        else:
            v = Real(f.name)
            z3_vars[f.name] = v
            solver.add(v >= 1.0, v <= 300.0)

    def _to_z3(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _to_z3(node.body)
        if isinstance(node, ast.Constant):
            if isinstance(node.value, str):
                return StringVal(node.value)
            return node.value
        if isinstance(node, ast.Name):
            if node.id in {"True", "False"}:
                return node.id == "True"
            return z3_vars[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
            return Not(_to_z3(node.operand))
        if isinstance(node, ast.BoolOp):
            items = [_to_z3(x) for x in node.values]
            return And(*items) if isinstance(node.op, ast.And) else Or(*items)
        if isinstance(node, ast.BinOp):
            lhs, rhs = _to_z3(node.left), _to_z3(node.right)
            if isinstance(node.op, ast.Add):
                return lhs + rhs
            if isinstance(node.op, ast.Sub):
                return lhs - rhs
            if isinstance(node.op, ast.Mult):
                return lhs * rhs
            if isinstance(node.op, ast.Mod):
                return lhs % rhs
        if isinstance(node, ast.Compare) and len(node.ops) == 1:
            lhs = _to_z3(node.left)
            rhs = _to_z3(node.comparators[0])
            op = node.ops[0]
            if isinstance(op, ast.Eq):
                return lhs == rhs
            if isinstance(op, ast.NotEq):
                return lhs != rhs
            if isinstance(op, ast.Lt):
                return lhs < rhs
            if isinstance(op, ast.LtE):
                return lhs <= rhs
            if isinstance(op, ast.Gt):
                return lhs > rhs
            if isinstance(op, ast.GtE):
                return lhs >= rhs
        raise ValueError(f"Unsupported Z3 AST: {ast.dump(node)}")

    try:
        z1 = _to_z3(ast.parse(expr1, mode="eval"))
        z2 = _to_z3(ast.parse(expr2, mode="eval"))
    except Exception:
        return None

    solver.add(z1 != z2)
    # Exclude exact already-observed points
    for obs in observations:
        inp = obs.get("inputs", {})
        if not isinstance(inp, dict):
            continue
        eqs = []
        for f in features:
            if f.name not in inp:
                continue
            val = inp[f.name]
            if f.kind == "categorical":
                eqs.append(z3_vars[f.name] == StringVal(str(val)))
            elif f.kind == "boolean":
                eqs.append(z3_vars[f.name] == bool(val))
            elif f.kind == "integer":
                eqs.append(z3_vars[f.name] == int(val))
            else:
                eqs.append(z3_vars[f.name] == float(val))
        if eqs:
            solver.add(Not(And(*eqs)))

    if solver.check() != sat:
        return None
    m = solver.model()
    out: dict[str, Any] = {}
    for f in features:
        v = m[z3_vars[f.name]]
        if f.kind == "categorical":
            out[f.name] = v.as_string() if v is not None else str(f.observed_values[0])
        elif f.kind == "boolean":
            out[f.name] = bool(v) if v is not None else True
        elif f.kind == "integer":
            out[f.name] = int(v.as_long()) if v is not None else 1
        else:
            out[f.name] = round(float(v.as_fraction()), 2) if v is not None else 50.0
    return out


class MultivariateInferenceEngine:
    """Discovers multivariate, relational, & modulo rules via probing + CEGIS."""

    async def discover(
        self,
        *,
        endpoint: str,
        initial_observations: list[dict[str, Any]],
        probe_fn: MultivariateProbeFn,
        ui_tokens: list[str] | None = None,
        budget: int = 32,
    ) -> MultivariateInferenceResult:
        """Explore multi-variable interactions, isolate conditions, and synthesize rule."""
        obs_list = [dict(o) for o in initial_observations if isinstance(o.get("inputs"), dict)]
        seen_keys: set[str] = {canonical_outcome_key(o["inputs"]) for o in obs_list}
        probes_used = 0

        async def _probe(payload: dict[str, Any]) -> dict[str, Any] | None:
            nonlocal probes_used
            key = canonical_outcome_key(payload)
            if key in seen_keys:
                return next(
                    (o for o in obs_list if canonical_outcome_key(o["inputs"]) == key), None
                )
            if probes_used >= budget:
                return None
            seen_keys.add(key)
            probes_used += 1
            out, st = await probe_fn(payload)
            rec = {"inputs": dict(payload), "output": out, "status_code": int(st)}
            obs_list.append(rec)
            return rec

        features = _infer_features(obs_list, ui_tokens=ui_tokens)
        if len(features) < 2 or not obs_list:
            return MultivariateInferenceResult(
                endpoint=endpoint,
                rule_spec=None,
                candidate_rules=[],
                observations=obs_list,
                active_features=[f.name for f in features],
                probes_used=probes_used,
                explained_ratio=0.0,
                is_supported=False,
                unknowns=[
                    IRUnknown(
                        area=f"multivariate:{endpoint}",
                        description="Insufficient multi-variable observations to isolate rule.",
                        reason="insufficient_observations",
                    )
                ],
            )

        base_in = dict(obs_list[0]["inputs"])
        base_sig = _outcome_signature(
            obs_list[0].get("output", {}), int(obs_list[0].get("status_code", 200))
        )

        # Stage A: OFAT + compact interaction grid to trigger coupled branches
        # Pick compact representative levels (ints get odd+even, nums get low+high)
        def _rep_levels(f: FeatureSchema) -> list[Any]:
            cur = base_in.get(f.name)
            if f.kind == "boolean":
                return [True, False]
            if f.kind == "categorical":
                alts = [c for c in f.candidate_values if c != cur][:5]
                return [cur, *alts]
            if f.kind == "integer":
                if f.name in {"subtotal", "amount", "price", "total", "cost"} or (
                    isinstance(cur, (int, float)) and cur >= 10
                ):
                    return list(dict.fromkeys([cur, 25, 140]))
                odd_v = next((c for c in (3, 1, 5) if c != cur), 3)
                even_v = next((c for c in (2, 4, 6) if c != cur), 4)
                return list(dict.fromkeys([cur, odd_v, even_v]))
            return list(dict.fromkeys([cur, 25.0, 150.0]))

        # Reserve Stage B budget cleanly for controlled variable isolation + bisection
        discovery_cap = max(6, budget // 3)
        for f in features:
            if probes_used >= discovery_cap:
                break
            for lvl in _rep_levels(f):
                if probes_used >= discovery_cap:
                    break
                if lvl != base_in.get(f.name):
                    await _probe({**base_in, f.name: lvl})

        # Compact covering design over categorical x {odd/even} x {low/high}
        sigs_now = {
            _outcome_signature(o.get("output", {}), int(o.get("status_code", 200)))
            for o in obs_list
        }
        if len(sigs_now) <= 1 and len(features) >= 2:
            active_f = features[:4]

            def _joint_levels(f: FeatureSchema) -> list[Any]:
                cur = base_in.get(f.name)
                if f.kind == "boolean":
                    return [True, False]
                if f.kind == "categorical":
                    return [c for c in f.candidate_values if c != cur][:5]
                if f.kind == "integer":
                    if f.name in {"subtotal", "amount", "price", "total", "cost"} or (
                        isinstance(cur, (int, float)) and cur >= 10
                    ):
                        return [25, 140]
                    return [3, 4]
                return [35.0, 120.0]

            alt_lists = [_joint_levels(f) for f in active_f]
            combos = list(itertools.product(*alt_lists))
            combos.sort(
                key=lambda cb: sum(
                    1 for ft, vl in zip(active_f, cb, strict=True) if vl != base_in.get(ft.name)
                ),
                reverse=True,
            )
            for combo in combos:
                if probes_used >= max(discovery_cap + 4, budget - 16):
                    break
                cand_in = dict(base_in)
                for feat, val in zip(active_f, combo, strict=True):
                    cand_in[feat.name] = val
                rec = await _probe(cand_in)
                if rec is not None:
                    new_sig = _outcome_signature(rec["output"], rec["status_code"])
                    if new_sig != base_sig:
                        break

        # Stage B: Controlled variable isolation & conditional threshold bisection
        non_base = [
            o
            for o in obs_list
            if _outcome_signature(o.get("output", {}), int(o.get("status_code", 200))) != base_sig
        ]
        active_feats: list[str] = []
        incomplete_axes: list[str] = []
        if non_base:
            trig_in = dict(non_base[0]["inputs"])
            trig_sig = _outcome_signature(non_base[0]["output"], int(non_base[0]["status_code"]))
            for f in features:
                if probes_used >= budget:
                    incomplete_axes.append(f.name)
                    continue
                # Test reverting `f` to baseline and probing nearby alternatives within active slice
                if trig_in.get(f.name) != base_in.get(f.name):
                    r_rev = await _probe({**trig_in, f.name: base_in.get(f.name)})
                    if (
                        r_rev
                        and _outcome_signature(r_rev["output"], r_rev["status_code"]) != trig_sig
                    ):
                        active_feats.append(f.name)

                if f.kind == "integer":
                    # Probe 1, 2, 4, 5 for parity/caps + wide bounds if non-oscillating
                    int_pts: list[tuple[int, tuple[Any, ...]]] = [(int(trig_in[f.name]), trig_sig)]
                    changed = False
                    for iv_probe in (1, 2, 4, 5):
                        r_i = await _probe({**trig_in, f.name: iv_probe})
                        if r_i:
                            sig_i = _outcome_signature(r_i["output"], r_i["status_code"])
                            int_pts.append((iv_probe, sig_i))
                            if sig_i != trig_sig:
                                changed = True
                    # Count small-integer oscillations; skip wide bisection when clear parity holds
                    small_sorted = sorted(
                        {(px, ps) for px, ps in int_pts if 0 <= px <= 6}, key=lambda t: t[0]
                    )
                    flips = sum(
                        1
                        for idx_i in range(len(small_sorted) - 1)
                        if small_sorted[idx_i][1] != small_sorted[idx_i + 1][1]
                    )
                    if flips < 2 and probes_used + 3 <= budget:
                        for wide_i in (20, 80, 150):
                            r_w = await _probe({**trig_in, f.name: wide_i})
                            if r_w:
                                sig_w = _outcome_signature(r_w["output"], r_w["status_code"])
                                int_pts.append((wide_i, sig_w))
                                if sig_w != trig_sig:
                                    changed = True
                        int_pts.sort(key=lambda t: t[0])
                        for idx_w in range(len(int_pts) - 1):
                            lo_i, lo_isig = int_pts[idx_w]
                            hi_i, hi_isig = int_pts[idx_w + 1]
                            if lo_isig != hi_isig and (hi_i - lo_i) > 1:
                                while (hi_i - lo_i) > 1 and probes_used < budget:
                                    mid_i = (lo_i + hi_i) // 2
                                    if mid_i <= lo_i or mid_i >= hi_i:
                                        break
                                    r_im = await _probe({**trig_in, f.name: mid_i})
                                    if r_im is None:
                                        break
                                    ms = _outcome_signature(r_im["output"], r_im["status_code"])
                                    if ms == lo_isig:
                                        lo_i, lo_isig = mid_i, ms
                                    else:
                                        hi_i, hi_isig = mid_i, ms
                                break
                    if changed and f.name not in active_feats:
                        active_feats.append(f.name)
                elif f.kind == "number":
                    # Bracket extremes before mid-points inside triggered multivariate slice
                    slice_pts: list[tuple[float, tuple[Any, ...]]] = []
                    for test_x in (10.0, 150.0, 50.0, 100.0, 200.0, float(trig_in[f.name])):
                        r_n = await _probe({**trig_in, f.name: test_x})
                        if r_n:
                            slice_pts.append(
                                (
                                    float(test_x),
                                    _outcome_signature(r_n["output"], r_n["status_code"]),
                                )
                            )
                    if len(slice_pts) < 3 and probes_used >= budget:
                        incomplete_axes.append(f.name)
                    slice_pts.sort(key=lambda t: t[0])
                    for idx_s in range(len(slice_pts) - 1):
                        lo_x, lo_sig = slice_pts[idx_s]
                        hi_x, hi_sig = slice_pts[idx_s + 1]
                        if lo_sig != hi_sig:
                            if f.name not in active_feats:
                                active_feats.append(f.name)
                            while (hi_x - lo_x) > 0.5 and probes_used < budget:
                                mid_x = round((lo_x + hi_x) / 2.0, 2)
                                if mid_x <= lo_x or mid_x >= hi_x:
                                    break
                                r_m = await _probe({**trig_in, f.name: mid_x})
                                if r_m is None:
                                    break
                                m_sig = _outcome_signature(r_m["output"], r_m["status_code"])
                                if m_sig == lo_sig:
                                    lo_x, lo_sig = mid_x, m_sig
                                else:
                                    hi_x, hi_sig = mid_x, m_sig
                            # Snap clean decimal boundary anchor
                            b_cand = (
                                float(round(hi_x))
                                if abs(hi_x - round(hi_x)) <= 0.6
                                else round(hi_x, 2)
                            )
                            if lo_x <= b_cand <= hi_x + 0.5 and probes_used + 2 <= budget:
                                await _probe({**trig_in, f.name: round(b_cand - 0.01, 2)})
                                await _probe({**trig_in, f.name: b_cand})
                            break

        # Stage C: Constraint-Based Program Synthesis + Decision Tree + Z3 CEGIS Refinement
        features_ref = _infer_features(obs_list, ui_tokens=ui_tokens)
        predicates = _extract_atomic_predicates(features_ref, obs_list)
        min_conjs = _find_minimal_consistent_conjunctions(
            observations=obs_list, predicates=predicates
        )
        tree_branches = _synthesize_decision_tree_branches(
            observations=obs_list, predicates=predicates
        )

        # If multiple non-equivalent minimal conjunctions exist, ask Z3 to separate top-2 once
        if len(min_conjs) >= 2 and probes_used < budget:
            z3_in = _z3_distinguish_formulas(
                expr1=min_conjs[0][0],
                expr2=min_conjs[1][0],
                features=features_ref,
                observations=obs_list,
            )
            if z3_in is not None:
                await _probe(z3_in)
                features_ref = _infer_features(obs_list, ui_tokens=ui_tokens)
                predicates = _extract_atomic_predicates(features_ref, obs_list)
                min_conjs = _find_minimal_consistent_conjunctions(
                    observations=obs_list, predicates=predicates
                )
                tree_branches = _synthesize_decision_tree_branches(
                    observations=obs_list, predicates=predicates
                )

        candidate_specs: list[ExecutableRuleSpec] = []
        if len(min_conjs) == 1:
            expr, br = min_conjs[0]
            base_rep = obs_list[0]
            base_br = _build_branch_from_sample("True", base_rep, pure=True)
            br_clean = {k: v for k, v in br.items() if k != "_pure"}
            base_clean = {k: v for k, v in base_br.items() if k != "_pure"}
            candidate_specs.append(
                ExecutableRuleSpec(
                    rule_kind="multivariate_rule",
                    params={"branches": [br_clean, base_clean]},
                    expression=expr,
                )
            )
        if tree_branches:
            all_pure = all(bool(b.get("_pure", False)) for b in tree_branches)
            clean_branches = [{k: v for k, v in b.items() if k != "_pure"} for b in tree_branches]
            if all_pure or not candidate_specs:
                candidate_specs.append(
                    ExecutableRuleSpec(
                        rule_kind="multivariate_rule",
                        params={"branches": clean_branches},
                        expression=" and ".join(
                            str(b.get("condition", "True")) for b in clean_branches[:2]
                        ),
                    )
                )

        # Evaluate explained accuracy over all gathered observations
        best_spec: ExecutableRuleSpec | None = None
        best_ratio = 0.0
        for sp in candidate_specs:
            # Import locally to keep module clean and evaluate exact behavioral fit
            from core.hypotheses.executable import output_matches_prediction, predict_rule_output

            ok_cnt = sum(
                1
                for o in obs_list
                if output_matches_prediction(
                    predict_rule_output(sp, o["inputs"]), o["output"], int(o["status_code"])
                )
            )
            ratio = ok_cnt / max(1, len(obs_list))
            if best_spec is None or ratio > best_ratio:
                best_spec = sp
                best_ratio = ratio

        unknowns: list[IRUnknown] = []
        supported = (
            best_spec is not None
            and best_ratio >= 0.999
            and len(
                sigs_now := {
                    _outcome_signature(o.get("output", {}), int(o.get("status_code", 200)))
                    for o in obs_list
                }
            )
            >= 2
        )
        if len(sigs_now) < 2:
            feat_names = active_feats or [f.name for f in features_ref]
            unknowns.append(
                IRUnknown(
                    area=f"multivariate:{endpoint}",
                    description=(
                        f"Explored {probes_used} combinations across {feat_names} without finding "
                        "a non-baseline branch; hidden conditions may remain undetected."
                    ),
                    reason="insufficient_observations",
                    candidate_hypotheses=[
                        f"untriggered condition over {[f.name for f in features_ref]}"
                    ],
                )
            )
        elif incomplete_axes:
            unknowns.append(
                IRUnknown(
                    area=f"multivariate:{endpoint}",
                    description=(
                        f"Probe budget exhausted before Stage B completed range checks on "
                        f"features {sorted(set(incomplete_axes))}."
                    ),
                    reason="budget_exhausted",
                    candidate_hypotheses=[sp.expression for sp in candidate_specs if sp.expression][
                        :4
                    ],
                )
            )
        elif not supported:
            unknowns.append(
                IRUnknown(
                    area=f"multivariate:{endpoint}",
                    description=(
                        f"Multivariate fit reached {best_ratio:.1%} on {len(obs_list)} samples "
                        "without a closed-form rule."
                    ),
                    reason="unsupported_behavior",
                    candidate_hypotheses=[sp.expression for sp in candidate_specs if sp.expression][
                        :4
                    ],
                )
            )

        return MultivariateInferenceResult(
            endpoint=endpoint,
            rule_spec=best_spec if supported else best_spec,
            candidate_rules=candidate_specs,
            observations=obs_list,
            active_features=active_feats or [f.name for f in features_ref],
            probes_used=probes_used,
            explained_ratio=round(best_ratio, 4),
            is_supported=supported,
            unknowns=unknowns,
        )
