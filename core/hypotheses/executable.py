"""Safe AST-validated evaluator for executable candidate hypotheses (no raw eval/exec)."""

import ast
import json
import math
import operator
from collections.abc import Callable
from typing import Any

from core.domain.scare import ExecutableRuleSpec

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
        subtotal = float(inputs.get("subtotal", inputs.get("amount", 0.0)))
        rate = float(p.get("rate", 0.0))
        discount = round(subtotal * rate, 2)
        return {"discount": discount, "total": round(subtotal - discount, 2), "eligible": True}

    if spec.rule_kind == "threshold_discount":
        subtotal = float(inputs.get("subtotal", inputs.get("amount", 0.0)))
        min_spend = float(p.get("min_spend", 0.0))
        inclusive = bool(p.get("inclusive", True))
        discount_amt = float(p.get("discount_amount", 0.0))
        rate = float(p.get("rate", 0.0))
        rounding_mode = str(p.get("rounding", "round_2dp"))
        eligible = (subtotal >= min_spend) if inclusive else (subtotal > min_spend)
        if not eligible:
            discount = 0.0
        else:
            raw_d = discount_amt if discount_amt > 0 else subtotal * rate
            if rounding_mode == "floor_2dp":
                discount = math.floor(raw_d * 100.0) / 100.0
            else:
                discount = round(raw_d, 2)
        return {
            "discount": discount,
            "total": round(max(0.0, subtotal - discount), 2),
            "eligible": eligible,
        }

    if spec.rule_kind == "tiered_discount":
        subtotal = float(inputs.get("subtotal", inputs.get("amount", 0.0)))
        tiers = sorted(p.get("tiers", []), key=lambda t: float(t["min_spend"]), reverse=True)
        rate = 0.0
        for t in tiers:
            if subtotal >= float(t["min_spend"]):
                rate = float(t["rate"])
                break
        discount = round(subtotal * rate, 2)
        return {"discount": discount, "total": round(subtotal - discount, 2), "eligible": rate > 0}

    if spec.rule_kind == "inventory_cap":
        qty = int(inputs.get("qty", inputs.get("quantity", 1)))
        min_stock = int(p.get("min_stock", 1))
        stock = int(p.get("max_stock", 10))
        inclusive_max = bool(p.get("inclusive", True))
        accepted = (min_stock <= qty <= stock) if inclusive_max else (min_stock <= qty < stock)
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
        base = float(inputs.get("subtotal", inputs.get("amount", 0.0)))
        fee = float(p.get("fee", 0.0))
        return {"fee": fee, "total": round(base + fee, 2)}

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
