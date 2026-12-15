"""Unit tests covering REVERSE-X v1.1 Stages 1-5 generalization engines."""

from pathlib import Path

from core.domain.behavior import BehavioralIR, IRRule
from core.domain.discovery import ControlKind, DiscoveredControl, DiscoveryResult, PageSnapshot
from core.domain.models import ScopePolicy
from core.domain.network import APIEndpoint, NetworkIntelligenceReport
from core.domain.scare import CandidateExperiment, ExecutableRuleSpec, Hypothesis, SCAREConfig
from core.evidence.store import EvidenceStore
from core.hypotheses.executable import predict_rule_output
from core.learning.arithmetic_inference import ArithmeticInferenceEngine, apply_rounding
from core.learning.boundary_discovery import (
    BoundaryDiscoveryEngine,
)
from core.learning.multivariate_inference import MultivariateInferenceEngine
from core.learning.scare_v3 import SCAREV3Controller
from core.learning.state_explorer import StateTransitionExplorer
from core.security.code_scanner import scan_directory
from core.security.policy import SecurityPolicyEngine
from core.synthesis.backend_generator import FastAPIBackendGenerator
from core.synthesis.frontend_generator import ReactFrontendGenerator, _build_contrast_tokens


def test_stage1_decimal_rounding_modes_and_distinguishing_probes() -> None:
    engine = ArithmeticInferenceEngine()
    # Observe 100.00 * 0.05 = 5.00 (matches all 5 rounding modes at precision=2)
    res0 = engine.evaluate_observations(rate_observations=[(100.0, 0.05, 5.0)])
    assert res0.is_ambiguous is True
    assert len(res0.distinguishing_probes) >= 1

    # Inject half-way tie x = 20.50 -> raw = 1.025 (even digit 2 before 5)
    # floor -> 1.02, truncate -> 1.02, half_even -> 1.02, half_up -> 1.03, ceil -> 1.03
    assert apply_rounding(1.025, mode="round_half_even", precision=2) == 1.02
    assert apply_rounding(1.025, mode="round_half_up", precision=2) == 1.03
    assert apply_rounding(1.025, mode="floor", precision=2) == 1.02
    assert apply_rounding(1.025, mode="ceiling", precision=2) == 1.03
    assert apply_rounding(-1.025, mode="truncate", precision=2) == -1.02
    assert apply_rounding(-1.025, mode="floor", precision=2) == -1.03

    res_half_up = engine.evaluate_observations(
        rate_observations=[(100.0, 0.05, 5.0), (20.50, 0.05, 1.03), (20.41, 0.05, 1.02)]
    )
    assert res_half_up.inferred_mode == "round_half_up"
    assert res_half_up.inferred_precision == 2

    # Repeating-decimal rate (0.09) and trailing-zero (0.07) preserve precision=2 & ties
    res_rep = engine.evaluate_observations(
        rate_observations=[(60.0, 0.09, 5.4), (101.33, 0.09, 9.12)]
    )
    assert res_rep.inferred_precision == 2
    assert res_rep.is_ambiguous is True
    assert any(
        apply_rounding(px * 0.09, mode="round_half_up", precision=2)
        != apply_rounding(px * 0.09, mode="round_half_even", precision=2)
        for px in res_rep.distinguishing_probes
    )
    res_tz = engine.evaluate_observations(
        rate_observations=[(60.0, 0.07, 4.2), (101.33, 0.07, 7.1)]
    )
    assert res_tz.inferred_precision == 2


def test_stage1_tiered_discount_respects_decimal_rounding_and_precision() -> None:
    spec = ExecutableRuleSpec(
        rule_kind="tiered_discount",
        params={
            "tiers": [{"min_spend": 45.0, "rate": 0.05}, {"min_spend": 135.0, "rate": 0.18}],
            "rounding": "floor",
            "precision": 2,
        },
    )
    out = predict_rule_output(spec, {"subtotal": 134.99})
    assert out["discount"] == 6.74
    assert out["eligible"] is True

    spec_p3 = ExecutableRuleSpec(
        rule_kind="percentage_discount",
        params={"rate": 0.125, "rounding": "ceiling", "precision": 3},
    )
    assert predict_rule_output(spec_p3, {"subtotal": 10.01})["discount"] == 1.252


async def test_stage2_two_sided_and_disjoint_constraint_discovery() -> None:
    bd = BoundaryDiscoveryEngine()

    async def _probe_disjoint(x: float) -> tuple[dict[str, object], int]:
        # Disjoint integer domain: [2..4] U [8..10]
        ok = (2 <= int(x) <= 4) or (8 <= int(x) <= 10)
        return ({"accepted": ok} if ok else {"detail": "rejected"}), (200 if ok else 409)

    ivs, unks, samps = await bd.discover_from_observations(
        field_name="qty",
        target_endpoint="POST /api/batches",
        initial_observations=[
            (1, {"detail": "rejected"}, 409),
            (3, {"accepted": True}, 200),
            (6, {"detail": "rejected"}, 409),
            (9, {"accepted": True}, 200),
            (12, {"detail": "rejected"}, 409),
        ],
        probe_fn=_probe_disjoint,
        is_integer=True,
        total_budget=24,
    )
    spec = bd.build_rule_spec_from_intervals(intervals=ivs, samples=samps, is_integer=True)
    assert spec is not None
    assert "intervals" in spec.params
    assert predict_rule_output(spec, {"qty": 1})["status_code"] == 409
    assert predict_rule_output(spec, {"qty": 2})["status_code"] == 200
    assert predict_rule_output(spec, {"qty": 6})["status_code"] == 409
    assert predict_rule_output(spec, {"qty": 9})["status_code"] == 200
    assert predict_rule_output(spec, {"qty": 11})["status_code"] == 409


async def test_stage3_state_explorer_discovers_multiple_sources_and_reports_coverage() -> None:
    explorer = StateTransitionExplorer()
    reset_calls = 0

    async def _reset() -> None:
        nonlocal reset_calls
        reset_calls += 1

    async def _probe(payload: dict[str, object]) -> tuple[dict[str, object], int]:
        st = str(payload.get("current_state", ""))
        if st in {"ESCALATED", "REVIEW", "VERIFIED"}:
            return {"accepted": True, "next_state": "APPROVED"}, 200
        return {"detail": "blocked"}, 409

    res = await explorer.explore_endpoint(
        endpoint="POST /api/tickets/advance",
        base_payload={"ticket_id": 1},
        initial_observations=[
            {
                "inputs": {"current_state": "ESCALATED"},
                "output": {"accepted": True, "next_state": "APPROVED"},
                "status_code": 200,
            }
        ],
        probe_fn=_probe,
        reset_fn=_reset,
        max_probes=25,
        state_space_known=False,
    )
    assert res.allowed_from == ["ESCALATED", "REVIEW", "VERIFIED"]
    assert res.next_state == "APPROVED"
    assert reset_calls >= 2
    assert res.complete_coverage is False  # state_space_known=False never claims total closure
    assert len(res.unknowns) >= 1


async def test_stage4_multivariate_modulo_and_threshold_synthesis(tmp_path: Path) -> None:
    mv = MultivariateInferenceEngine()

    async def _probe(payload: dict[str, object]) -> tuple[dict[str, object], int]:
        tier = str(payload.get("tier", "basic"))
        units = int(payload.get("units", 2))
        amount = float(payload.get("amount", 50.0))
        sur = 14.0 if (tier == "vip" and units % 2 == 1 and amount < 80.0) else 0.0
        return {"surcharge": sur, "total": round(amount + sur, 2)}, 200

    res = await mv.discover(
        endpoint="POST /api/billing/quote",
        initial_observations=[
            {
                "inputs": {"tier": "basic", "units": 2, "amount": 50.0},
                "output": {"surcharge": 0.0, "total": 50.0},
                "status_code": 200,
            }
        ],
        probe_fn=_probe,
        ui_tokens=["vip", "basic"],
        budget=40,
    )
    assert res.is_supported is True
    assert res.rule_spec is not None
    assert (
        predict_rule_output(res.rule_spec, {"tier": "vip", "units": 3, "amount": 40.0})["surcharge"]
        == 14.0
    )
    assert (
        predict_rule_output(res.rule_spec, {"tier": "vip", "units": 4, "amount": 40.0})["surcharge"]
        == 0.0
    )
    assert (
        predict_rule_output(res.rule_spec, {"tier": "vip", "units": 3, "amount": 95.0})["surcharge"]
        == 0.0
    )

    # Also verify code generation compiles & passes AST scan with Decimal + _rx_eval
    ir = BehavioralIR(
        project_id="p1",
        job_id="j1",
        target_url="http://test.local",
        rules=[
            IRRule(
                name="MV",
                category="business_logic",
                description="test",
                predicate_expr=f"{res.rule_spec.rule_kind}({res.rule_spec.params})",
                target_endpoint="POST /api/billing/quote",
            )
        ],
    )
    net = NetworkIntelligenceReport(
        target_url="http://test.local",
        endpoints=[
            APIEndpoint(
                method="POST",
                path_template="/api/billing/quote",
                request_schema={
                    "type": "object",
                    "properties": {
                        "tier": {"type": "string"},
                        "units": {"type": "integer"},
                        "amount": {"type": "number"},
                    },
                },
            )
        ],
    )
    gen = FastAPIBackendGenerator()
    gen.generate(output_dir=tmp_path, ir=ir, network_report=net)
    assert scan_directory(tmp_path).passed is True


async def test_stage5_scare_v3_strategy_scheduler_and_fallback() -> None:
    policy = SecurityPolicyEngine(
        ScopePolicy(allowed_domains=["testserver"], allow_local_benchmark=True, max_experiments=8)
    )
    ctrl = SCAREV3Controller(policy, EvidenceStore(), SCAREConfig(max_experiments=8))

    # Multiple structural hypotheses remain -> choose pure_ig_rule_discovery
    d_struct = ctrl.choose_next_strategy(
        surviving_count=6,
        budget_remaining=8,
        total_budget=8,
        has_numeric_axis=True,
        has_unresolved_bracket=True,
        has_state_axis=False,
        untested_states_count=0,
        has_rate_ambiguity=False,
        has_multivariate_residual=False,
    )
    assert d_struct.strategy == "pure_ig_rule_discovery"

    # Once structure is settled and bracket unresolved, select boundary refinement
    d_bound = ctrl.choose_next_strategy(
        surviving_count=1,
        budget_remaining=4,
        total_budget=8,
        has_numeric_axis=True,
        has_unresolved_bracket=True,
        has_state_axis=False,
        untested_states_count=0,
        has_rate_ambiguity=False,
        has_multivariate_residual=False,
    )
    assert d_bound.strategy == "numerical_boundary_refinement"

    # End-to-end run on an exclusive threshold > 62.0 @ 11%
    gt = ExecutableRuleSpec(
        rule_kind="threshold_discount",
        params={"min_spend": 62.0, "inclusive": False, "rate": 0.11},
    )
    hyps = [
        Hypothesis(
            rule_target="POST /api/x",
            name=f"{inc}-{t}",
            description="cand",
            rule_spec=ExecutableRuleSpec(
                rule_kind="threshold_discount",
                params={"min_spend": t, "inclusive": inc, "rate": 0.11},
            ),
        )
        for t in (40.0, 62.0, 80.0)
        for inc in (True, False)
    ]
    cands = [
        CandidateExperiment(target_endpoint_or_control="POST /api/x", inputs={"subtotal": v})
        for v in (20.0, 55.0, 62.0, 63.0, 90.0)
    ]

    async def _exec(e: CandidateExperiment) -> tuple[dict[str, object], int]:
        out = predict_rule_output(gt, e.inputs)
        return out, 200

    res = await ctrl.run_adaptive(
        job_id="j_v3",
        rule_target="POST /api/x",
        hypotheses=hyps,
        initial_candidates=cands,
        execute_probe=_exec,
        seed_observations=[
            {
                "inputs": {"subtotal": 10.0},
                "output": predict_rule_output(gt, {"subtotal": 10.0}),
                "status_code": 200,
            },
            {
                "inputs": {"subtotal": 120.0},
                "output": predict_rule_output(gt, {"subtotal": 120.0}),
                "status_code": 200,
            },
        ],
        total_budget=8,
    )
    assert res.rule_spec is not None
    assert abs(float(res.rule_spec.params["min_spend"]) - 62.0) <= 0.02
    assert res.rule_spec.params["inclusive"] is False


def test_frontend_contrast_and_sitemap_route_filtering(tmp_path: Path) -> None:
    disc = DiscoveryResult(
        target_url="https://example.test/",
        strategy="priority",
        pages=[
            PageSnapshot(
                url="https://example.test/sitemaps/misc.xml",
                route_path="/sitemaps/misc.xml",
                title="/sitemaps/misc.xml",
                state_hash="h_xml",
            ),
            PageSnapshot(
                url="https://example.test/",
                route_path="/",
                title="Example Home",
                state_hash="h_home",
                theme_tokens={
                    "backgroundColor": "rgba(0, 0, 0, 0)",
                    "textColor": "rgb(0, 0, 0)",
                    "accentColor": "rgb(0, 0, 238)",
                },
                sections=[
                    {"heading": "Featured Item", "summary": "Live summary", "href": "/watch"}
                ],
                controls=[
                    DiscoveredControl(
                        control_id="q",
                        kind=ControlKind.SEARCH,
                        tag="input",
                        name="search_query",
                        selector="input[name='search_query']",
                        visible=True,
                    ),
                    DiscoveredControl(
                        control_id="lnk1",
                        kind=ControlKind.LINK,
                        tag="a",
                        name="Trending",
                        selector="a[href='/trending']",
                        href="/trending",
                        visible=True,
                    ),
                ],
            ),
        ],
    )
    tokens = _build_contrast_tokens(disc)
    # Dark fallback surface must never pair with black text or unstyled default link blue
    assert tokens["bg"] == "#0f172a"
    assert tokens["fg"] != "rgb(0, 0, 0)"
    assert tokens["accent"] != "rgb(0, 0, 238)"

    gen = ReactFrontendGenerator()
    ir = BehavioralIR(project_id="p_ui", job_id="j_ui", target_url="https://example.test/")
    net = NetworkIntelligenceReport()
    gen.generate(output_dir=tmp_path, ir=ir, discovery=disc, network_report=net)

    blueprint = (tmp_path / "src" / "data" / "blueprint.ts").read_text(encoding="utf-8")
    app_tsx = (tmp_path / "src" / "App.tsx").read_text(encoding="utf-8")
    assert "/sitemaps/misc.xml" not in blueprint
    assert "Trending" in blueprint
    assert "Quick Links" in app_tsx
    assert "Interactive Actions" in app_tsx


def test_schema_inferrer_bounds_deeply_nested_payloads() -> None:
    import json

    from core.network.schema_inferrer import infer_json_schema, merge_json_schemas

    deep: dict[str, object] = {"leaf": 1}
    for i in range(18):
        deep = {f"level_{i}": [deep, {"alt": i}]}
    s1 = infer_json_schema(deep)
    s2 = merge_json_schemas(s1, infer_json_schema({"level_17": "text"}))
    assert len(json.dumps(s2)) < 4096


def test_html_css_sanitizer_strips_xss_and_scopes_shadow_body() -> None:
    from core.synthesis.html_sanitizer import sanitize_captured_css, sanitize_captured_html

    dirty_html = (
        '<div class="hero" onclick="alert(1)"><script>evil()</script>'
        '<iframe src="https://evil.test"></iframe>'
        '<a href="javascript:alert(2)" data-tag="ok">Click</a>'
        '<img src="https://cdn.example.com/a.png" onerror="steal()" />'
        '<form action="javascript:void(0)"><button type="submit">Go</button></form></div>'
    )
    clean_html = sanitize_captured_html(dirty_html)
    assert "<script" not in clean_html.lower()
    assert "<iframe" not in clean_html.lower()
    assert "onclick" not in clean_html.lower()
    assert "onerror" not in clean_html.lower()
    assert "javascript:" not in clean_html.lower()
    assert "https://cdn.example.com/a.png" in clean_html
    assert 'data-tag="ok"' in clean_html
    assert ">Click</a>" in clean_html

    dirty_css = (
        "@import url('https://evil.test/x.css'); "
        "</style><script>x</script>"
        "body { background: #101010; } "
        ".x { width: expression(alert(1)); }"
    )
    clean_css = sanitize_captured_css(dirty_css)
    assert "</style" not in clean_css.lower()
    assert "@import" not in clean_css.lower()
    assert "expression(" not in clean_css.lower()
    assert ":host, .rx-shadow-body" in clean_css


def test_frontend_generator_builds_shadow_mirror_and_sanitizes(tmp_path: Path) -> None:
    from core.domain.behavior import BehavioralIR
    from core.domain.discovery import DiscoveryResult, PageSnapshot
    from core.domain.network import NetworkIntelligenceReport
    from core.synthesis.frontend_generator import ReactFrontendGenerator

    css = "body { background: #111827; color: #f9fafb; } .card { padding: 12px; }"
    disc = DiscoveryResult(
        project_id="p_clone",
        job_id="j_clone",
        target_url="https://example.test/",
        strategy="priority",
        pages=[
            PageSnapshot(
                url="https://example.test/",
                route_path="/",
                title="Clone Home",
                state_hash="h1",
                captured_html=(
                    '<main><h1 onclick="bad()">Welcome</h1><script>boom()</script></main>'
                ),
                captured_css=css,
            ),
            PageSnapshot(
                url="https://example.test/about",
                route_path="/about",
                title="About",
                state_hash="h2",
                captured_html="<main><p>About page</p></main>",
                captured_css=css,
            ),
        ],
    )
    gen = ReactFrontendGenerator()
    res = gen.generate(
        output_dir=tmp_path,
        ir=BehavioralIR(project_id="p_clone", job_id="j_clone", target_url="https://example.test/"),
        discovery=disc,
        network_report=NetworkIntelligenceReport(),
    )
    assert "src/components/ShadowPageMirror.tsx" in list(res["files"])  # type: ignore[arg-type]
    assert (tmp_path / "src" / "components" / "ShadowPageMirror.tsx").exists()

    blueprint = (tmp_path / "src" / "data" / "blueprint.ts").read_text(encoding="utf-8")
    assert "CSS_BUNDLES" in blueprint
    assert "boom()" not in blueprint
    assert "onclick" not in blueprint
    assert "Welcome" in blueprint
    # Identical CSS across two routes should be deduplicated into one bundle entry
    assert blueprint.count(".card { padding: 12px; }") == 1


def test_public_asset_ssrf_guard_and_catalog_seeding(tmp_path: Path) -> None:
    import pytest

    from core.domain.behavior import BehavioralIR
    from core.domain.discovery import DiscoveryResult, PageSnapshot
    from core.domain.models import ScopePolicy
    from core.domain.network import NetworkIntelligenceReport
    from core.exceptions import PolicyViolationError
    from core.security.policy import SecurityPolicyEngine
    from core.synthesis.backend_generator import FastAPIBackendGenerator

    pol = SecurityPolicyEngine(
        ScopePolicy(allowed_domains=["example.com"], allow_local_benchmark=False)
    )
    assert (
        pol.validate_public_asset_url("https://cdn.example.net/style.css")
        == "https://cdn.example.net/style.css"
    )
    with pytest.raises(PolicyViolationError):
        pol.validate_public_asset_url("http://169.254.169.254/latest/meta-data/")
    with pytest.raises(PolicyViolationError):
        pol.validate_public_asset_url("http://127.0.0.1:9001/style.css")

    disc = DiscoveryResult(
        project_id="p_cat",
        job_id="j_cat",
        target_url="https://example.com/",
        strategy="priority",
        pages=[
            PageSnapshot(
                url="https://example.com/",
                route_path="/",
                title="Store",
                state_hash="h_cat",
                sections=[
                    {"heading": "Widget Pro", "summary": "Precision tool", "href": "/items/1"}
                ],
            )
        ],
    )
    be_gen = FastAPIBackendGenerator()
    be_gen.generate(
        output_dir=tmp_path,
        ir=BehavioralIR(project_id="p_cat", job_id="j_cat", target_url="https://example.com/"),
        network_report=NetworkIntelligenceReport(),
        discovery=disc,
    )
    seed_txt = (tmp_path / "seed.py").read_text(encoding="utf-8")
    routes_txt = (tmp_path / "routes.py").read_text(encoding="utf-8")
    assert "Widget Pro" in seed_txt
    assert "/api/catalog" in routes_txt
