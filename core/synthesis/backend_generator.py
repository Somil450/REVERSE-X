"""Autonomous FastAPI backend synthesizer from Behavioral IR and SCARE rules."""

import ast
import json
from pathlib import Path
from typing import Any

from core.domain.behavior import BehavioralIR, IRRule
from core.domain.discovery import DiscoveryResult
from core.domain.network import NetworkIntelligenceReport
from core.synthesis.db_generator import (
    SQLAlchemyPersistenceGenerator,
    _entity_name_from_path_hint,
    _safe_identifier,
    _table_name,
)


def _py_type(json_type: Any) -> str:
    if isinstance(json_type, list):
        json_type = json_type[0] if json_type else "Any"
    return {
        "string": "str",
        "integer": "int",
        "number": "float",
        "boolean": "bool",
        "array": "list[Any]",
        "object": "dict[str, Any]",
    }.get(str(json_type), "Any")


def _parse_rule_params(expr: str) -> tuple[str, dict[str, Any]]:
    """Safely parse `rule_kind({params_dict})` expressions via `ast.literal_eval`."""
    idx = expr.find("(")
    if idx > 0 and expr.endswith(")"):
        kind = expr[:idx].strip()
        inner = expr[idx + 1 : -1].strip()
        try:
            parsed = ast.literal_eval(inner)
            if isinstance(parsed, dict):
                return kind, parsed
        except (ValueError, SyntaxError):
            pass
    return "", {}


def _extract_rule_code(rule: IRRule) -> tuple[str | None, bool]:
    """Translate structured SCARE rule predicates into `(python_body, is_guard_only)`."""
    expr = rule.predicate_expr.strip()
    kind, p = _parse_rule_params(expr)

    if kind == "percentage_discount":
        rate = float(p.get("rate", 0.1))
        rnd = str(p.get("rounding", "round_half_even"))
        prec = int(p.get("precision", 2))
        body = (
            f"    subtotal_d = _rx_dec(payload.get('subtotal', payload.get('amount', 0.0)))\n"
            f"    discount = _rx_round(subtotal_d * _rx_dec({rate!r}), {rnd!r}, {prec})\n"
            f"    total = _rx_round(max(_rx_dec(0), subtotal_d - _rx_dec(discount)), 'round_half_even', {prec})\n"
            f"    return {{'discount': discount, 'total': total, 'eligible': True}}"
        )
        return body, False

    if kind == "threshold_discount":
        min_s = float(p.get("min_spend", 100.0))
        amt = float(p.get("discount_amount", 0.0))
        rate = float(p.get("rate", 0.0))
        cmp_op = ">" if p.get("inclusive", True) is False else ">="
        rnd = str(p.get("rounding", "round_half_even"))
        prec = int(p.get("precision", 2))
        body = (
            f"    subtotal = float(payload.get('subtotal', payload.get('amount', 0.0)))\n"
            f"    subtotal_d = _rx_dec(payload.get('subtotal', payload.get('amount', 0.0)))\n"
            f"    eligible = subtotal {cmp_op} {min_s}\n"
            f"    raw_d = _rx_dec({amt!r}) if {amt} > 0 else subtotal_d * _rx_dec({rate!r})\n"
            f"    discount = _rx_round(raw_d, {rnd!r}, {prec}) if eligible else 0.0\n"
            f"    total = _rx_round(max(_rx_dec(0), subtotal_d - _rx_dec(discount)), 'round_half_even', {prec})\n"
            f"    return {{'discount': discount, 'total': total, 'eligible': eligible}}"
        )
        return body, False

    if kind == "tiered_discount":
        tiers = list(p.get("tiers", [{"min_spend": 50.0, "rate": 0.05}]))
        rnd = str(p.get("rounding", "round_half_even"))
        prec = int(p.get("precision", 2))
        inc_default = bool(p.get("inclusive", True))
        body = (
            f"    subtotal = float(payload.get('subtotal', payload.get('amount', 0.0)))\n"
            f"    subtotal_d = _rx_dec(payload.get('subtotal', payload.get('amount', 0.0)))\n"
            f"    tiers = sorted({tiers!r}, key=lambda t: float(t['min_spend']), reverse=True)\n"
            f"    rate = 0.0\n"
            f"    for t in tiers:\n"
            f"        t_inc = bool(t.get('inclusive', {inc_default!r}))\n"
            f"        if (subtotal >= float(t['min_spend'])) if t_inc else (subtotal > float(t['min_spend'])):\n"
            f"            rate = float(t['rate'])\n"
            f"            break\n"
            f"    discount = _rx_round(subtotal_d * _rx_dec(rate), {rnd!r}, {prec})\n"
            f"    total = _rx_round(max(_rx_dec(0), subtotal_d - _rx_dec(discount)), 'round_half_even', {prec})\n"
            f"    return {{'discount': discount, 'total': total, 'eligible': rate > 0}}"
        )
        return body, False

    if kind == "inventory_cap":
        if "intervals" in p and isinstance(p["intervals"], list):
            ivs = p["intervals"]
            body = (
                f"    qty = float(payload.get('qty', payload.get('quantity', 1)))\n"
                f"    valid = any(\n"
                f"        (qty >= float(iv[0]) if iv[2] else qty > float(iv[0]))\n"
                f"        and (qty <= float(iv[1]) if iv[3] else qty < float(iv[1]))\n"
                f"        for iv in {ivs!r}\n"
                f"    )\n"
                f"    if not valid:\n"
                f"        raise HTTPException(status_code=409, detail='Quantity outside valid disjoint intervals')"
            )
            return body, True
        min_s = float(p.get("min_stock", 1))
        cap = float(p.get("max_stock", 10))
        inc_min = bool(p.get("inclusive_min", True))
        inc_max = bool(p.get("inclusive", True))
        op_lo = ">=" if inc_min else ">"
        op_hi = "<=" if inc_max else "<"
        min_val = int(min_s) if min_s.is_integer() else min_s
        max_val = int(cap) if cap.is_integer() else cap
        body = (
            f"    qty = float(payload.get('qty', payload.get('quantity', 1)))\n"
            f"    if not (qty {op_lo} {min_val} and qty {op_hi} {max_val}):\n"
            f"        raise HTTPException(status_code=409, detail='Requested quantity outside learned range')"
        )
        return body, True

    if kind == "flat_fee":
        fee = float(p.get("fee", 0.0))
        rnd = str(p.get("rounding", "round_half_even"))
        prec = int(p.get("precision", 2))
        body = (
            f"    base_d = _rx_dec(payload.get('subtotal', payload.get('amount', 0.0)))\n"
            f"    fee_d = _rx_dec({fee!r})\n"
            f"    return {{'fee': _rx_round(fee_d, {rnd!r}, {prec}), 'total': _rx_round(base_d + fee_d, {rnd!r}, {prec})}}"
        )
        return body, False

    if kind == "state_guard":
        allowed_lit = [str(s) for s in p.get("allowed_from", [])]
        next_st = str(p.get("next_state", "ACTIVE"))
        body = (
            f"    cur = str(payload.get('current_state', ''))\n"
            f"    if cur not in {allowed_lit!r}:\n"
            f"        raise HTTPException(status_code=409, detail=f'State transition rejected from {{cur}}')\n"
            f"    return {{'accepted': True, 'next_state': {next_st!r}, 'status_code': 200}}"
        )
        return body, False

    if kind == "multivariate_rule":
        rnd = str(p.get("rounding", "round_half_even"))
        prec = int(p.get("precision", 2))
        lines = [
            "    env = dict(payload)",
            "    subtotal_d = _rx_dec(payload.get('subtotal', payload.get('amount', 0.0)))",
        ]
        branches = p.get("branches")
        if isinstance(branches, list) and branches:
            is_guard = all(int(b.get("status_code", 200)) >= 400 for b in branches[:1]) and any(
                b.get("accepted") is True for b in branches
            )
            for idx_b, br in enumerate(branches):
                cond = str(br.get("condition", "True"))
                kw = "if" if idx_b == 0 else "elif"
                lines.append(f"    {kw} _rx_eval({cond!r}, env):")
                if int(br.get("status_code", 200)) >= 400:
                    lines.append(
                        f"        raise HTTPException(status_code={int(br['status_code'])}, detail='Constraint rejected')"
                    )
                elif "result_expr" in br:
                    lines.append(f"        res = _rx_eval({str(br['result_expr'])!r}, env)")
                    lines.append("        return res if isinstance(res, dict) else {'result': res}")
                elif "output" in br and isinstance(br["output"], dict):
                    lines.append(f"        return {dict(br['output'])!r}")
                else:
                    r_val = float(br.get("rate", 0.0))
                    a_val = float(br.get("discount_amount", 0.0))
                    lines.append(
                        f"        raw_d = _rx_dec({a_val!r}) if {a_val} > 0 else subtotal_d * _rx_dec({r_val!r})"
                    )
                    lines.append(f"        disc = _rx_round(raw_d, {rnd!r}, {prec})")
                    lines.append(
                        f"        tot = _rx_round(max(_rx_dec(0), subtotal_d - _rx_dec(disc)), 'round_half_even', {prec})"
                    )
                    if "eligible" in br:
                        lines.append(
                            f"        return {{'discount': disc, 'total': tot, 'eligible': {bool(br['eligible'])!r}}}"
                        )
                    else:
                        lines.append(
                            "        return {'discount': disc, 'total': tot, 'eligible': disc > 0}"
                        )
            lines.append(
                "    return {'discount': 0.0, 'total': _rx_round(subtotal_d, 'round_half_even', 2), 'eligible': False}"
            )
            return "\n".join(lines), bool(is_guard)

        cond_expr = str(p.get("condition", "False"))
        if p.get("effect_kind") == "guard":
            body = (
                f"    if not _rx_eval({cond_expr!r}, dict(payload)):\n"
                f"        raise HTTPException(status_code=409, detail='Multivariate constraint rejected')"
            )
            return body, True
        r_val = float(p.get("rate", 0.0))
        a_val = float(p.get("discount_amount", 0.0))
        er_val = float(p.get("else_rate", 0.0))
        ea_val = float(p.get("else_discount_amount", 0.0))
        body = (
            f"    subtotal_d = _rx_dec(payload.get('subtotal', payload.get('amount', 0.0)))\n"
            f"    if _rx_eval({cond_expr!r}, dict(payload)):\n"
            f"        raw_d = _rx_dec({a_val!r}) if {a_val} > 0 else subtotal_d * _rx_dec({r_val!r})\n"
            f"        disc = _rx_round(raw_d, {rnd!r}, {prec})\n"
            f"        tot = _rx_round(max(_rx_dec(0), subtotal_d - _rx_dec(disc)), 'round_half_even', {prec})\n"
            f"        return {{'discount': disc, 'total': tot, 'eligible': True}}\n"
            f"    raw_e = _rx_dec({ea_val!r}) if {ea_val} > 0 else subtotal_d * _rx_dec({er_val!r})\n"
            f"    disc_e = _rx_round(raw_e, {rnd!r}, {prec})\n"
            f"    tot_e = _rx_round(max(_rx_dec(0), subtotal_d - _rx_dec(disc_e)), 'round_half_even', {prec})\n"
            f"    return {{'discount': disc_e, 'total': tot_e, 'eligible': disc_e > 0}}"
        )
        return body, False

    if kind == "constraint_guard" or (
        rule.category == "validation"
        and (" and " in expr or " or " in expr or ">=" in expr or "<=" in expr)
    ):
        guard_expr = str(p.get("expression", expr))
        if guard_expr and "in payload" not in guard_expr:
            body = (
                f"    if not _rx_eval({guard_expr!r}, dict(payload)):\n"
                f"        raise HTTPException(status_code=409, detail='Constraint validation rejected')"
            )
            return body, True

    return None, False


class FastAPIBackendGenerator:
    """Synthesizes a runnable standalone FastAPI + SQLAlchemy backend from Behavioral IR."""

    def __init__(self, persistence_gen: SQLAlchemyPersistenceGenerator | None = None) -> None:
        self._db_gen = persistence_gen or SQLAlchemyPersistenceGenerator()

    @property
    def target_framework(self) -> str:
        return "fastapi"

    def generate(
        self,
        *,
        output_dir: Path,
        ir: BehavioralIR,
        network_report: NetworkIntelligenceReport,
        discovery: DiscoveryResult | None = None,
    ) -> dict[str, object]:
        output_dir.mkdir(parents=True, exist_ok=True)
        db_meta = self._db_gen.generate(output_dir=output_dir, ir=ir, discovery=discovery)

        endpoints = network_report.endpoints
        rules_by_ep: dict[str, list[IRRule]] = {}
        for rule in ir.rules:
            if rule.target_endpoint:
                rules_by_ep.setdefault(rule.target_endpoint, []).append(rule)

        # Build schemas.py
        schema_lines = [
            '"""Synthesized Pydantic request/response schemas."""',
            "",
            "from typing import Any",
            "from pydantic import BaseModel, ConfigDict",
            "",
            "",
            "class GenericPayload(BaseModel):",
            "    model_config = ConfigDict(extra='allow')",
            "",
        ]
        for idx, ep in enumerate(endpoints):
            if ep.request_schema.get("properties"):
                cls_name = f"RequestModel_{idx}"
                schema_lines.append(f"class {cls_name}(BaseModel):")
                schema_lines.append("    model_config = ConfigDict(extra='allow')")
                req_set = set(ep.request_schema.get("required", []))
                for fname, fmeta in ep.request_schema["properties"].items():
                    sname = _safe_identifier(fname)
                    ptype = _py_type(fmeta.get("type"))
                    if fname in req_set:
                        schema_lines.append(f"    {sname}: {ptype}")
                    else:
                        schema_lines.append(f"    {sname}: {ptype} | None = None")
                schema_lines.append("")

        # Build services.py
        service_lines = [
            '"""Synthesized domain service logic backed by evidence-linked Behavioral IR."""',
            "",
            "import ast",
            "import operator",
            "from decimal import ROUND_CEILING, ROUND_DOWN, ROUND_FLOOR, ROUND_HALF_EVEN, ROUND_HALF_UP, Decimal",
            "from typing import Any",
            "from fastapi import HTTPException",
            "from sqlalchemy.orm import Session",
            "import models",
            "",
            "_RX_DEC_MODES = {",
            "    'round_2dp': ROUND_HALF_EVEN, 'half_even': ROUND_HALF_EVEN, 'round_half_even': ROUND_HALF_EVEN,",
            "    'half_up': ROUND_HALF_UP, 'round_half_up': ROUND_HALF_UP, 'half_up_2dp': ROUND_HALF_UP,",
            "    'floor': ROUND_FLOOR, 'floor_2dp': ROUND_FLOOR,",
            "    'ceil': ROUND_CEILING, 'ceiling': ROUND_CEILING, 'ceil_2dp': ROUND_CEILING,",
            "    'truncate': ROUND_DOWN, 'truncate_2dp': ROUND_DOWN,",
            "}",
            "",
            "def _rx_dec(val: Any) -> Decimal:",
            "    return val if isinstance(val, Decimal) else Decimal(str(val))",
            "",
            "def _rx_round(val: Any, mode: str = 'round_half_even', precision: int = 2) -> float:",
            "    q = Decimal('1') if precision <= 0 else Decimal(f'1e-{precision}')",
            "    rm = _RX_DEC_MODES.get(str(mode).lower(), ROUND_HALF_EVEN)",
            "    return float(_rx_dec(val).quantize(q, rounding=rm))",
            "",
            "def _rx_eval(expr: str, env: dict[str, Any]) -> Any:",
            "    bops = {ast.Add: operator.add, ast.Sub: operator.sub, ast.Mult: operator.mul, ast.Div: operator.truediv, ast.FloorDiv: operator.floordiv, ast.Mod: operator.mod}",
            "    cops = {ast.Eq: operator.eq, ast.NotEq: operator.ne, ast.Lt: operator.lt, ast.LtE: operator.le, ast.Gt: operator.gt, ast.GtE: operator.ge, ast.In: lambda a, b: a in b, ast.NotIn: lambda a, b: a not in b}",
            "    fns = {'min': min, 'max': max, 'round': round, 'abs': abs, 'int': int, 'float': float}",
            "    def _ev(n: ast.AST) -> Any:",
            "        if isinstance(n, ast.Expression): return _ev(n.body)",
            "        if isinstance(n, ast.Constant): return n.value",
            "        if isinstance(n, ast.Name): return {'True': True, 'False': False, 'None': None}[n.id] if n.id in {'True', 'False', 'None'} else env.get(n.id)",
            "        if isinstance(n, ast.UnaryOp):",
            "            v = _ev(n.operand)",
            "            return (not v) if isinstance(n.op, ast.Not) else (-v if isinstance(n.op, ast.USub) else +v)",
            "        if isinstance(n, ast.BinOp) and type(n.op) in bops: return bops[type(n.op)](_ev(n.left), _ev(n.right))",
            "        if isinstance(n, ast.BoolOp): return all(_ev(x) for x in n.values) if isinstance(n.op, ast.And) else any(_ev(x) for x in n.values)",
            "        if isinstance(n, ast.Compare):",
            "            l = _ev(n.left)",
            "            for op, c in zip(n.ops, n.comparators):",
            "                r = _ev(c)",
            "                if not cops[type(op)](l, r): return False",
            "                l = r",
            "            return True",
            "        if isinstance(n, (ast.List, ast.Tuple)): return [_ev(e) for e in n.elts]",
            "        if isinstance(n, ast.Dict): return {_ev(k): _ev(v) for k, v in zip(n.keys, n.values) if k is not None}",
            "        if isinstance(n, ast.Call) and isinstance(n.func, ast.Name) and n.func.id in fns: return fns[n.func.id](*(_ev(a) for a in n.args))",
            "        raise ValueError(type(n).__name__)",
            "    return _ev(ast.parse(expr, mode='eval'))",
            "",
        ]

        # Build routes.py
        route_lines = [
            '"""Synthesized API routes operating independently of the original target."""',
            "",
            "from typing import Any",
            "from fastapi import APIRouter, Body, Depends, HTTPException",
            "from sqlalchemy.orm import Session",
            "from database import get_db",
            "import services",
            "",
            "router = APIRouter()",
            "",
        ]

        entity_models = db_meta.get("entities_generated", [])
        entity_orm_map = (
            {str(e).lower(): f"{_safe_identifier(str(e)).capitalize()}ORM" for e in entity_models}
            if isinstance(entity_models, list)
            else {}
        )
        default_orm_cls = next(iter(entity_orm_map.values())) if entity_orm_map else "ApprecordORM"

        evidence_mapping: list[dict[str, Any]] = []
        seen_routes: set[tuple[str, str]] = set()

        for idx, ep in enumerate(endpoints):
            route_key = (ep.method, ep.path_template)
            if route_key in seen_routes:
                continue
            seen_routes.add(route_key)
            sig = f"{ep.method} {ep.path_template}"
            fn_name = f"handle_{ep.method.lower()}_{idx}"
            ep_rules = rules_by_ep.get(sig, [])
            orm_cls = entity_orm_map.get(
                _entity_name_from_path_hint(ep.path_template).lower(), default_orm_cls
            )

            # Service method
            service_lines.append(
                f"def {fn_name}(db: Session, payload: dict[str, Any], item_id: str | None = None) -> dict[str, Any]:"
            )
            custom_body = None
            is_guard_only = False
            for r in ep_rules:
                custom_body, is_guard_only = _extract_rule_code(r)
                if custom_body:
                    break

            if custom_body and not is_guard_only:
                service_lines.append(custom_body)
            elif custom_body and is_guard_only and ep.method == "POST":
                service_lines.append(custom_body)
                service_lines.append(
                    f"    valid_cols = {{c.name for c in models.{orm_cls}.__table__.columns if c.name not in {{'id', 'created_at'}}}}"
                )
                service_lines.append(
                    "    kwargs = {k: v for k, v in payload.items() if k in valid_cols}"
                )
                service_lines.append(f"    row = models.{orm_cls}(**kwargs)")
                service_lines.append("    db.add(row)")
                service_lines.append("    db.commit()")
                service_lines.append("    db.refresh(row)")
                service_lines.append(
                    "    out = {c.name: getattr(row, c.name) for c in row.__table__.columns}"
                )
                service_lines.append("    out.update(payload)")
                service_lines.append("    out['accepted'] = True")
                service_lines.append("    return out")
            elif ep.method == "GET" and "{id}" in ep.path_template:
                service_lines.append(
                    f"    row = db.get(models.{orm_cls}, int(item_id)) if item_id and item_id.isdigit() else None"
                )
                service_lines.append("    if row is None:")
                service_lines.append(
                    "        raise HTTPException(status_code=404, detail='Record not found')"
                )
                service_lines.append(
                    "    return {c.name: getattr(row, c.name) for c in row.__table__.columns}"
                )
            elif ep.method == "GET":
                service_lines.append(
                    "    q = str(payload.get('q', payload.get('query', payload.get('search_query', '')))).strip().lower()"
                )
                service_lines.append(f"    rows = db.query(models.{orm_cls}).all()")
                service_lines.append(
                    "    items = [{c.name: getattr(r, c.name) for c in r.__table__.columns} for r in rows]"
                )
                service_lines.append("    cat_rows = db.query(models.PageCatalogORM).all()")
                service_lines.append(
                    "    catalog = [{c.name: getattr(r, c.name) for c in r.__table__.columns} for r in cat_rows]"
                )
                service_lines.append("    if q:")
                service_lines.append(
                    "        items = [it for it in items if any(q in str(v).lower() for v in it.values())] or items"
                )
                service_lines.append(
                    "        catalog = [c for c in catalog if q in str(c.get('title', '')).lower() or q in str(c.get('summary', '')).lower()]"
                )
                service_lines.append(
                    "    return {'items': items[:50], 'catalog': catalog[:30], 'total': len(items) + len(catalog)}"
                )
            elif ep.method == "POST":
                service_lines.append(
                    "    q = str(payload.get('q', payload.get('query', payload.get('search_query', '')))).strip().lower()"
                )
                service_lines.append(
                    f"    valid_cols = {{c.name for c in models.{orm_cls}.__table__.columns if c.name not in {{'id', 'created_at'}}}}"
                )
                service_lines.append(
                    "    kwargs = {k: v for k, v in payload.items() if k in valid_cols}"
                )
                service_lines.append(f"    row = models.{orm_cls}(**kwargs)")
                service_lines.append("    db.add(row)")
                service_lines.append("    db.commit()")
                service_lines.append("    db.refresh(row)")
                service_lines.append(
                    "    out = {c.name: getattr(row, c.name) for c in row.__table__.columns}"
                )
                service_lines.append("    out.update(payload)")
                service_lines.append("    if q:")
                service_lines.append("        cat_rows = db.query(models.PageCatalogORM).all()")
                service_lines.append(
                    "        out['catalog'] = [{c.name: getattr(r, c.name) for c in r.__table__.columns} "
                    "for r in cat_rows if q in str(r.title).lower() or q in str(r.summary).lower()][:30]"
                )
                service_lines.append("    return out")
            elif ep.method in {"PUT", "PATCH"}:
                service_lines.append(
                    f"    row = db.get(models.{orm_cls}, int(item_id)) if item_id and item_id.isdigit() else None"
                )
                service_lines.append("    if row is None:")
                service_lines.append(
                    "        raise HTTPException(status_code=404, detail='Record not found')"
                )
                service_lines.append("    for k, v in payload.items():")
                service_lines.append("        if hasattr(row, k) and k != 'id':")
                service_lines.append("            setattr(row, k, v)")
                service_lines.append("    db.commit()")
                service_lines.append("    db.refresh(row)")
                service_lines.append(
                    "    return {c.name: getattr(row, c.name) for c in row.__table__.columns}"
                )
            else:
                service_lines.append(
                    "    raise HTTPException(status_code=501, detail='Unresolved operation: insufficient observations')"
                )
            service_lines.append("")

            # Route handler
            method_dec = ep.method.lower()
            status_code = 201 if ep.method == "POST" and 201 in ep.status_codes else 200
            has_id = "{id}" in ep.path_template
            if ep.method == "GET":
                sig_args = (
                    "id: str, db: Session = Depends(get_db)"
                    if has_id
                    else "q: str = '', db: Session = Depends(get_db)"
                )
                route_lines.append(
                    f"@router.{method_dec}('{ep.path_template}', status_code={status_code})"
                )
                route_lines.append(f"def route_{fn_name}({sig_args}) -> dict[str, Any]:")
                route_lines.append(
                    f"    return services.{fn_name}(db, {{}}, item_id=id)"
                    if has_id
                    else f"    return services.{fn_name}(db, {{'q': q}}, item_id=None)"
                )
            else:
                sig_args = (
                    "id: str, payload: dict[str, Any] = Body(default={}), db: Session = Depends(get_db)"
                    if has_id
                    else "payload: dict[str, Any] = Body(default={}), db: Session = Depends(get_db)"
                )
                route_lines.append(
                    f"@router.{method_dec}('{ep.path_template}', status_code={status_code})"
                )
                route_lines.append(f"def route_{fn_name}({sig_args}) -> dict[str, Any]:")
                route_lines.append(
                    f"    return services.{fn_name}(db, payload, item_id={'id' if has_id else 'None'})"
                )
            route_lines.append("")

            evidence_mapping.append(
                {
                    "endpoint": sig,
                    "epistemic_status": ep.epistemic_status.value,
                    "evidence_event_ids": ep.evidence_event_ids,
                    "rules": [
                        {
                            "rule_id": r.rule_id,
                            "name": r.name,
                            "epistemic_status": r.epistemic_status.value,
                            "evidence_refs": r.evidence_refs,
                        }
                        for r in ep_rules
                    ],
                }
            )

        # Synthesize independent CRUD + search/pagination routes for every inferred DB entity
        for ent_name_raw in entity_models if isinstance(entity_models, list) else []:
            ent_key = str(ent_name_raw).lower()
            crud_orm_cls = entity_orm_map.get(ent_key)
            tbl = _table_name(str(ent_name_raw))
            if not crud_orm_cls:
                continue
            coll_path = f"/api/{tbl}"
            item_path = f"/api/{tbl}/{{item_id}}"
            if ("GET", coll_path) not in seen_routes:
                seen_routes.add(("GET", coll_path))
                fn_list = f"crud_list_{tbl}"
                service_lines.extend(
                    [
                        f"def {fn_list}("
                        "db: Session, q: str = '', limit: int = 50, offset: int = 0"
                        ") -> dict[str, Any]:",
                        f"    rows = db.query(models.{crud_orm_cls}).all()",
                        "    items = ["
                        "{c.name: getattr(r, c.name) for c in r.__table__.columns} for r in rows"
                        "]",
                        "    if q:",
                        "        ql = q.lower()",
                        "        items = ["
                        "it for it in items if any(ql in str(v).lower() for v in it.values())"
                        "]",
                        "    return {'items': items[offset : offset + limit], 'total': len(items)}",
                        "",
                    ]
                )
                route_lines.extend(
                    [
                        f"@router.get('{coll_path}')",
                        f"def route_{fn_list}("
                        "q: str = '', limit: int = 50, offset: int = 0, "
                        "db: Session = Depends(get_db)"
                        ") -> dict[str, Any]:",
                        f"    return services.{fn_list}(db, q=q, limit=limit, offset=offset)",
                        "",
                    ]
                )
            if ("POST", coll_path) not in seen_routes:
                seen_routes.add(("POST", coll_path))
                fn_create = f"crud_create_{tbl}"
                service_lines.extend(
                    [
                        f"def {fn_create}(db: Session, payload: dict[str, Any]) -> dict[str, Any]:",
                        f"    valid_cols = {{c.name for c in models.{crud_orm_cls}.__table__.columns "
                        "if c.name not in {'id', 'created_at'}}",
                        "    kwargs = {k: v for k, v in payload.items() if k in valid_cols}",
                        f"    row = models.{crud_orm_cls}(**kwargs)",
                        "    db.add(row)",
                        "    db.commit()",
                        "    db.refresh(row)",
                        "    return {c.name: getattr(row, c.name) for c in row.__table__.columns}",
                        "",
                    ]
                )
                route_lines.extend(
                    [
                        f"@router.post('{coll_path}', status_code=201)",
                        f"def route_{fn_create}("
                        "payload: dict[str, Any] = Body(default={}), "
                        "db: Session = Depends(get_db)"
                        ") -> dict[str, Any]:",
                        f"    return services.{fn_create}(db, payload)",
                        "",
                    ]
                )
            if ("GET", item_path) not in seen_routes and (
                "GET",
                f"/api/{tbl}/{{id}}",
            ) not in seen_routes:
                seen_routes.add(("GET", item_path))
                fn_get = f"crud_get_{tbl}"
                service_lines.extend(
                    [
                        f"def {fn_get}(db: Session, item_id: int) -> dict[str, Any]:",
                        f"    row = db.get(models.{crud_orm_cls}, item_id)",
                        "    if row is None:",
                        "        raise HTTPException(status_code=404, detail='Record not found')",
                        "    return {c.name: getattr(row, c.name) for c in row.__table__.columns}",
                        "",
                    ]
                )
                route_lines.extend(
                    [
                        f"@router.get('{item_path}')",
                        f"def route_{fn_get}("
                        "item_id: int, db: Session = Depends(get_db)"
                        ") -> dict[str, Any]:",
                        f"    return services.{fn_get}(db, item_id)",
                        "",
                    ]
                )

        # Always expose searchable /api/catalog backed by observed SQLite catalog
        if ("GET", "/api/catalog") not in seen_routes:
            seen_routes.add(("GET", "/api/catalog"))
            service_lines.extend(
                [
                    "def crud_list_catalog(db: Session, q: str = '', limit: int = 50, offset: int = 0) -> dict[str, Any]:",
                    "    rows = db.query(models.PageCatalogORM).all()",
                    "    items = [{c.name: getattr(r, c.name) for c in r.__table__.columns} for r in rows]",
                    "    if q:",
                    "        ql = q.lower()",
                    "        items = [it for it in items if ql in str(it.get('title', '')).lower() or ql in str(it.get('summary', '')).lower() or ql in str(it.get('href', '')).lower()]",
                    "    return {'items': items[offset : offset + limit], 'total': len(items)}",
                    "",
                ]
            )
            route_lines.extend(
                [
                    "@router.get('/api/catalog')",
                    "def route_crud_list_catalog(q: str = '', limit: int = 50, offset: int = 0, db: Session = Depends(get_db)) -> dict[str, Any]:",
                    "    return services.crud_list_catalog(db, q=q, limit=limit, offset=offset)",
                    "",
                ]
            )
        if ("POST", "/api/catalog") not in seen_routes:
            seen_routes.add(("POST", "/api/catalog"))
            service_lines.extend(
                [
                    "def crud_create_catalog(db: Session, payload: dict[str, Any]) -> dict[str, Any]:",
                    "    row = models.PageCatalogORM(",
                    "        route=str(payload.get('route', '/'))[:255],",
                    "        title=str(payload.get('title', payload.get('name', 'Item')))[:255],",
                    "        summary=str(payload.get('summary', ''))[:1000],",
                    "        href=str(payload.get('href', '/'))[:512],",
                    "        category=str(payload.get('category', 'user_created'))[:64],",
                    "    )",
                    "    db.add(row)",
                    "    db.commit()",
                    "    db.refresh(row)",
                    "    return {c.name: getattr(row, c.name) for c in row.__table__.columns}",
                    "",
                ]
            )
            route_lines.extend(
                [
                    "@router.post('/api/catalog', status_code=201)",
                    "def route_crud_create_catalog(payload: dict[str, Any] = Body(default={}), db: Session = Depends(get_db)) -> dict[str, Any]:",
                    "    return services.crud_create_catalog(db, payload)",
                    "",
                ]
            )

        # Explicit 501 stub routes for unresolved unknowns
        for uidx, unk in enumerate(ir.unknowns):
            unk_path = f"/__unresolved/{uidx}"
            route_lines.append(f"@router.get('{unk_path}', status_code=501)")
            route_lines.append(f"def route_unresolved_{uidx}() -> dict[str, Any]:")
            route_lines.append(
                f"    raise HTTPException(status_code=501, detail={unk.description!r})"
            )
            route_lines.append("")

        main_py = '''"""Standalone FastAPI application reconstructed by REVERSE-X."""

from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware

from database import init_db
from routes import router


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    init_db()
    yield


app = FastAPI(
    title="Reconstructed Application (REVERSE-X)",
    version="0.1.0",
    lifespan=lifespan,
)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


@app.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok", "mode": "standalone_reconstructed"}


app.include_router(router)
'''

        smoke_test = '''"""Automated smoke tests for the standalone reconstructed backend."""

from fastapi.testclient import TestClient
from main import app


def test_standalone_health() -> None:
    with TestClient(app) as client:
        resp = client.get("/health")
        assert resp.status_code == 200
        assert resp.json()["status"] == "ok"
'''

        (output_dir / "schemas.py").write_text("\n".join(schema_lines), encoding="utf-8")
        (output_dir / "services.py").write_text("\n".join(service_lines), encoding="utf-8")
        (output_dir / "routes.py").write_text("\n".join(route_lines), encoding="utf-8")
        (output_dir / "main.py").write_text(main_py, encoding="utf-8")
        (output_dir / "evidence_map.json").write_text(
            json.dumps(
                {
                    "project_id": ir.project_id,
                    "job_id": ir.job_id,
                    "mappings": evidence_mapping,
                    "unresolved": [u.model_dump(mode="json") for u in ir.unknowns],
                },
                indent=2,
            ),
            encoding="utf-8",
        )
        tests_dir = output_dir / "tests"
        tests_dir.mkdir(parents=True, exist_ok=True)
        (tests_dir / "test_backend_smoke.py").write_text(smoke_test, encoding="utf-8")

        return {
            "framework": self.target_framework,
            "endpoints_generated": len(seen_routes),
            "unresolved_count": len(ir.unknowns),
            "db": db_meta,
            "files": [
                "main.py",
                "schemas.py",
                "services.py",
                "routes.py",
                "evidence_map.json",
                "tests/test_backend_smoke.py",
            ],
        }
