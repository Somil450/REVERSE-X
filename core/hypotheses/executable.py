"""Safe AST-validated evaluator for executable candidate hypotheses (no raw eval/exec)."""

import ast
import json
import operator
from collections.abc import Callable
from decimal import Decimal
from typing import Any

from core.domain.scare import ExecutableRuleSpec
from core.learning.arithmetic_inference import (
    apply_rounding,
    evaluate_piecewise_arithmetic,
    to_decimal,
)

_SAFE_BINOPS: dict[type[ast.operator], Any] = {
    ast.Add: operator.add,
    ast.Sub: operator.sub,
    ast.Mult: operator.mul,
    ast.Div: operator.truediv,
    ast.FloorDiv: operator.floordiv,
    ast.Mod: operator.mod,
}

_SAFE_CMPOPS: dict[type[ast.cmpop], Any] = {
    ast.Eq: operator.eq,
    ast.NotEq: operator.ne,
    ast.Lt: operator.lt,
    ast.LtE: operator.le,
    ast.Gt: operator.gt,
    ast.GtE: operator.ge,
    ast.In: lambda a, b: a in b,
    ast.NotIn: lambda a, b: a not in b,
}


_SAFE_FUNCS: dict[str, Callable[..., Any]] = {
    "min": min,
    "max": max,
    "round": round,
    "abs": abs,
    "int": int,
    "float": float,
}


def safe_eval_expr(expr: str, env: dict[str, Any]) -> Any:
    """Evaluate a pure arithmetic/boolean AST expression safely over `env`."""
    tree = ast.parse(expr, mode="eval")

    def _eval(node: ast.AST) -> Any:
        if isinstance(node, ast.Expression):
            return _eval(node.body)
        if isinstance(node, ast.Constant):
            return node.value
        if isinstance(node, ast.Name):
            if node.id in {"True", "False", "None"}:
                return {"True": True, "False": False, "None": None}[node.id]
            if node.id not in env:
                raise KeyError(f"Unknown variable '{node.id}'")
            return env[node.id]
        if isinstance(node, ast.UnaryOp) and isinstance(node.op, (ast.UAdd, ast.USub, ast.Not)):
            val = _eval(node.operand)
            if isinstance(node.op, ast.Not):
                return not val
            return +val if isinstance(node.op, ast.UAdd) else -val
        if isinstance(node, ast.BinOp) and type(node.op) in _SAFE_BINOPS:
            return _SAFE_BINOPS[type(node.op)](_eval(node.left), _eval(node.right))
        if isinstance(node, ast.BoolOp):
            vals = [_eval(v) for v in node.values]
            return all(vals) if isinstance(node.op, ast.And) else any(vals)
        if isinstance(node, ast.Compare):
            left = _eval(node.left)
            for op, comp in zip(node.ops, node.comparators, strict=True):
                if type(op) not in _SAFE_CMPOPS:
                    raise ValueError(f"Unsupported comparison operator: {type(op).__name__}")
                right = _eval(comp)
                if not _SAFE_CMPOPS[type(op)](left, right):
                    return False
                left = right
            return True
        if isinstance(node, ast.IfExp):
            return _eval(node.body) if _eval(node.test) else _eval(node.orelse)
        if isinstance(node, (ast.List, ast.Tuple)):
            return [_eval(elt) for elt in node.elts]
        if isinstance(node, ast.Dict):
            return {
                _eval(k): _eval(v)
                for k, v in zip(node.keys, node.values, strict=True)
                if k is not None
            }
        if (
            isinstance(node, ast.Call)
            and isinstance(node.func, ast.Name)
            and node.func.id in _SAFE_FUNCS
        ):
            fn = _SAFE_FUNCS[node.func.id]
            return fn(*(_eval(a) for a in node.args))
        raise ValueError(f"Disallowed AST node: {type(node).__name__}")

    return _eval(tree)


def predict_rule_output(spec: ExecutableRuleSpec, inputs: dict[str, Any]) -> dict[str, Any]:
    """Execute a candidate rule specification on `inputs` to obtain a deterministic prediction."""
    p = spec.params
    if spec.rule_kind == "percentage_discount":
        subtotal_d = to_decimal(inputs.get("subtotal", inputs.get("amount", 0.0)))
        rate_d = to_decimal(p.get("rate", 0.0))
        rounding_mode = str(p.get("rounding", "round_half_even"))
        precision = int(p.get("precision", 2))
        discount = apply_rounding(subtotal_d * rate_d, mode=rounding_mode, precision=precision)
        total = apply_rounding(
            max(Decimal("0"), subtotal_d - to_decimal(discount)), precision=precision
        )
        return {"discount": discount, "total": total, "eligible": True}

    if spec.rule_kind == "threshold_discount":
        subtotal = float(inputs.get("subtotal", inputs.get("amount", 0.0)))
        subtotal_d = to_decimal(inputs.get("subtotal", inputs.get("amount", 0.0)))
        min_spend = float(p.get("min_spend", 0.0))
        inclusive = bool(p.get("inclusive", True))
        discount_amt = to_decimal(p.get("discount_amount", 0.0))
        rate = to_decimal(p.get("rate", 0.0))
        rounding_mode = str(p.get("rounding", "round_half_even"))
        precision = int(p.get("precision", 2))
        eligible = (subtotal >= min_spend) if inclusive else (subtotal > min_spend)
        if not eligible:
            discount = 0.0
        else:
            raw_d = discount_amt if discount_amt > Decimal("0") else subtotal_d * rate
            discount = apply_rounding(raw_d, mode=rounding_mode, precision=precision)
        total = apply_rounding(
            max(Decimal("0"), subtotal_d - to_decimal(discount)), precision=precision
        )
        return {
            "discount": discount,
            "total": total,
            "eligible": eligible,
        }

    if spec.rule_kind == "tiered_discount":
        subtotal = float(inputs.get("subtotal", inputs.get("amount", 0.0)))
        rounding_mode = str(p.get("rounding", "round_half_even"))
        precision = int(p.get("precision", 2))
        inclusive = bool(p.get("inclusive", True))
        return evaluate_piecewise_arithmetic(
            x=subtotal,
            tiers=list(p.get("tiers", [])),
            rounding=rounding_mode,
            precision=precision,
            inclusive=inclusive,
        )

    if spec.rule_kind == "inventory_cap":
        raw_qty = inputs.get("qty", inputs.get("quantity", 1))
        qty = float(raw_qty)
        if "intervals" in p and isinstance(p["intervals"], list):
            accepted = any(
                (qty >= float(iv[0]) if iv[2] else qty > float(iv[0]))
                and (qty <= float(iv[1]) if iv[3] else qty < float(iv[1]))
                for iv in p["intervals"]
                if len(iv) >= 4
            )
            return {"accepted": accepted, "status_code": 200 if accepted else 409}
        min_stock = float(p.get("min_stock", 1))
        stock = float(p.get("max_stock", 10))
        inc_min = bool(p.get("inclusive_min", True))
        inc_max = bool(p.get("inclusive", True))
        low_ok = (qty >= min_stock) if inc_min else (qty > min_stock)
        high_ok = (qty <= stock) if inc_max else (qty < stock)
        accepted = low_ok and high_ok
        return {"accepted": accepted, "status_code": 200 if accepted else 409}

    if spec.rule_kind == "state_guard":
        cur = str(inputs.get("current_state", ""))
        allowed_from = [str(s) for s in p.get("allowed_from", [])]
        accepted = cur in allowed_from
        if not accepted:
            return {"accepted": False, "status_code": 409}
        return {
            "accepted": True,
            "next_state": p.get("next_state", cur),
            "status_code": 200,
        }

    if spec.rule_kind == "flat_fee":
        base_d = to_decimal(inputs.get("subtotal", inputs.get("amount", 0.0)))
        fee_d = to_decimal(p.get("fee", 0.0))
        rounding_mode = str(p.get("rounding", "round_half_even"))
        precision = int(p.get("precision", 2))
        fee_out = apply_rounding(fee_d, mode=rounding_mode, precision=precision)
        total_out = apply_rounding(base_d + fee_d, mode=rounding_mode, precision=precision)
        return {"fee": fee_out, "total": total_out}

    if spec.rule_kind == "multivariate_rule":
        env = dict(inputs) | dict(p)
        rounding_mode = str(p.get("rounding", "round_half_even"))
        precision = int(p.get("precision", 2))
        branches = p.get("branches")
        if isinstance(branches, list):
            for branch in branches:
                cond = str(branch.get("condition", "True"))
                try:
                    cond_ok = bool(safe_eval_expr(cond, env))
                except KeyError:
                    cond_ok = False
                if cond_ok:
                    if branch.get("status_code", 200) >= 400:
                        return {"accepted": False, "status_code": int(branch["status_code"])}
                    if "result_expr" in branch:
                        res = safe_eval_expr(str(branch["result_expr"]), env)
                        return res if isinstance(res, dict) else {"result": res}
                    rate = to_decimal(branch.get("rate", 0.0))
                    disc_amt = to_decimal(branch.get("discount_amount", 0.0))
                    subtotal_d = to_decimal(inputs.get("subtotal", inputs.get("amount", 0.0)))
                    if (
                        rate > Decimal("0")
                        or disc_amt > Decimal("0")
                        or branch.get("discount_rule")
                    ):
                        raw_d = disc_amt if disc_amt > Decimal("0") else subtotal_d * rate
                        disc = apply_rounding(raw_d, mode=rounding_mode, precision=precision)
                        eligible = bool(branch.get("eligible", disc > 0 or rate > Decimal("0")))
                        total = apply_rounding(
                            max(Decimal("0"), subtotal_d - to_decimal(disc)),
                            mode="round_half_even",
                            precision=precision,
                        )
                        return {"discount": disc, "total": total, "eligible": eligible}
                    if "output" in branch and isinstance(branch["output"], dict):
                        return dict(branch["output"])
        cond_expr = str(p.get("condition", spec.expression or "False"))
        try:
            matched = bool(safe_eval_expr(cond_expr, env))
        except KeyError:
            matched = False
        if p.get("effect_kind") == "guard":
            return {"accepted": matched, "status_code": 200 if matched else 409}
        subtotal_d = to_decimal(inputs.get("subtotal", inputs.get("amount", 0.0)))
        if matched:
            disc_amt = to_decimal(p.get("discount_amount", 0.0))
            rate = to_decimal(p.get("rate", 0.0))
            raw_d = disc_amt if disc_amt > Decimal("0") else subtotal_d * rate
            disc = apply_rounding(raw_d, mode=rounding_mode, precision=precision)
            total = apply_rounding(
                max(Decimal("0"), subtotal_d - to_decimal(disc)),
                mode="round_half_even",
                precision=precision,
            )
            return {"discount": disc, "total": total, "eligible": True}
        else_amt = to_decimal(p.get("else_discount_amount", 0.0))
        else_rate = to_decimal(p.get("else_rate", 0.0))
        raw_else = else_amt if else_amt > Decimal("0") else subtotal_d * else_rate
        disc_else = apply_rounding(raw_else, mode=rounding_mode, precision=precision)
        tot_else = apply_rounding(
            max(Decimal("0"), subtotal_d - to_decimal(disc_else)),
            mode="round_half_even",
            precision=precision,
        )
        return {"discount": disc_else, "total": tot_else, "eligible": disc_else > 0}

    if spec.rule_kind == "constraint_guard" and spec.expression:
        allowed = bool(safe_eval_expr(spec.expression, dict(inputs) | dict(p)))
        return {"accepted": allowed, "status_code": 200 if allowed else 409}

    if spec.rule_kind == "expression" and spec.expression:
        result = safe_eval_expr(spec.expression, dict(inputs) | dict(p))
        return result if isinstance(result, dict) else {"result": result}

    return {"result": None}


def canonical_outcome_key(output: Any) -> str:
    """Convert a structured output into a canonical hashable comparison key."""
    return json.dumps(output, sort_keys=True, default=str)


def output_matches_prediction(
    pred: dict[str, Any], observed_output: Any, status_code: int = 200
) -> bool:
    """Compare predicted behavioral output against real server response (tolerating metadata)."""
    pred_status = int(pred.get("status_code", 200))
    obs_status = int(
        observed_output.get("status_code", status_code)
        if isinstance(observed_output, dict)
        else status_code
    )
    if (pred_status >= 400) != (obs_status >= 400):
        return False
    if obs_status >= 400:
        return True
    if not isinstance(observed_output, dict):
        return canonical_outcome_key(pred) == canonical_outcome_key(observed_output)
    return all(observed_output.get(k) == v for k, v in pred.items() if k != "status_code")
