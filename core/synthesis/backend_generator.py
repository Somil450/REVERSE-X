"""Autonomous FastAPI backend synthesizer from Behavioral IR and SCARE rules."""

import json
import re
from pathlib import Path
from typing import Any

from core.domain.behavior import BehavioralIR, IRRule
from core.domain.network import NetworkIntelligenceReport
from core.synthesis.db_generator import (
    SQLAlchemyPersistenceGenerator,
    _entity_name_from_path_hint,
    _safe_identifier,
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


def _extract_rule_code(rule: IRRule) -> str | None:
    """Translate structured SCARE rule predicates into deterministic Python service logic."""
    expr = rule.predicate_expr
    if expr.startswith("percentage_discount("):
        m = re.search(r"'rate':\s*([0-9.]+)", expr)
        rate = float(m.group(1)) if m else 0.1
        return (
            f"    subtotal = float(payload.get('subtotal', payload.get('amount', 0.0)))\n"
            f"    discount = round(subtotal * {rate}, 2)\n"
            f"    return {{'discount': discount, 'total': round(subtotal - discount, 2), 'eligible': True}}"
        )
    if expr.startswith("threshold_discount("):
        m_min = re.search(r"'min_spend':\s*([0-9.]+)", expr)
        m_amt = re.search(r"'discount_amount':\s*([0-9.]+)", expr)
        m_rate = re.search(r"'rate':\s*([0-9.]+)", expr)
        m_inc = re.search(r"'inclusive':\s*(True|False)", expr)
        m_rnd = re.search(r"'rounding':\s*'([^']+)'", expr)
        min_s = float(m_min.group(1)) if m_min else 100.0
        amt = float(m_amt.group(1)) if m_amt else 0.0
        rate = float(m_rate.group(1)) if m_rate else 0.0
        cmp_op = ">" if (m_inc and m_inc.group(1) == "False") else ">="
        floor_expr = (
            "int((raw_d) * 100) / 100.0"
            if (m_rnd and m_rnd.group(1) == "floor_2dp")
            else "round(raw_d, 2)"
        )
        return (
            f"    subtotal = float(payload.get('subtotal', payload.get('amount', 0.0)))\n"
            f"    eligible = subtotal {cmp_op} {min_s}\n"
            f"    raw_d = {amt} if {amt} > 0 else subtotal * {rate}\n"
            f"    discount = {floor_expr} if eligible else 0.0\n"
            f"    return {{'discount': discount, 'total': round(max(0.0, subtotal - discount), 2), 'eligible': eligible}}"
        )
    if expr.startswith("tiered_discount("):
        m_tiers = re.search(r"'tiers':\s*(\[[^\]]+\])", expr)
        tiers_literal = m_tiers.group(1) if m_tiers else "[{'min_spend': 50.0, 'rate': 0.05}]"
        return (
            f"    subtotal = float(payload.get('subtotal', payload.get('amount', 0.0)))\n"
            f"    tiers = sorted({tiers_literal}, key=lambda t: float(t['min_spend']), reverse=True)\n"
            f"    rate = next((float(t['rate']) for t in tiers if subtotal >= float(t['min_spend'])), 0.0)\n"
            f"    discount = round(subtotal * rate, 2)\n"
            f"    return {{'discount': discount, 'total': round(subtotal - discount, 2), 'eligible': rate > 0}}"
        )
    if expr.startswith("inventory_cap("):
        m_min = re.search(r"'min_stock':\s*(\d+)", expr)
        m_cap = re.search(r"'max_stock':\s*(\d+)", expr)
        min_s = int(m_min.group(1)) if m_min else 1
        cap = int(m_cap.group(1)) if m_cap else 10
        return (
            f"    qty = int(payload.get('qty', payload.get('quantity', 1)))\n"
            f"    if qty < {min_s} or qty > {cap}:\n"
            f"        raise HTTPException(status_code=409, detail='Requested quantity outside learned range [{min_s}, {cap}]')"
        )
    if expr.startswith("flat_fee("):
        m_fee = re.search(r"'fee':\s*([0-9.]+)", expr)
        fee = float(m_fee.group(1)) if m_fee else 0.0
        return (
            f"    base = float(payload.get('subtotal', payload.get('amount', 0.0)))\n"
            f"    return {{'fee': {fee}, 'total': round(base + {fee}, 2)}}"
        )
    if expr.startswith("state_guard("):
        m_allowed = re.search(r"'allowed_from':\s*(\[[^\]]*\])", expr)
        m_next = re.search(r"'next_state':\s*'([^']*)'", expr)
        allowed_lit = m_allowed.group(1) if m_allowed else "[]"
        next_st = m_next.group(1) if m_next else "ACTIVE"
        return (
            f"    cur = str(payload.get('current_state', ''))\n"
            f"    if cur not in {allowed_lit}:\n"
            f"        raise HTTPException(status_code=409, detail=f'State transition rejected from {{cur}}')\n"
            f"    return {{'accepted': True, 'next_state': '{next_st}', 'status_code': 200}}"
        )
    return None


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
    ) -> dict[str, object]:
        output_dir.mkdir(parents=True, exist_ok=True)
        db_meta = self._db_gen.generate(output_dir=output_dir, ir=ir)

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
            "from typing import Any",
            "from fastapi import HTTPException",
            "from sqlalchemy.orm import Session",
            "import models",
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
                custom_body = _extract_rule_code(r)
                if custom_body:
                    is_guard_only = r.predicate_expr.startswith("inventory_cap(")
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
                service_lines.append(f"    rows = db.query(models.{orm_cls}).all()")
                service_lines.append(
                    "    return {'items': [{c.name: getattr(r, c.name) for c in r.__table__.columns} for r in rows]}"
                )
            elif ep.method == "POST":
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
                    else "db: Session = Depends(get_db)"
                )
                route_lines.append(
                    f"@router.{method_dec}('{ep.path_template}', status_code={status_code})"
                )
                route_lines.append(f"def route_{fn_name}({sig_args}) -> dict[str, Any]:")
                route_lines.append(
                    f"    return services.{fn_name}(db, {{}}, item_id={'id' if has_id else 'None'})"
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
