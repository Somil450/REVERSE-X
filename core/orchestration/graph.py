"""Typed 17-node LangGraph workflow engine with checkpoint persistence and conditional routing."""

import json
import tempfile
from collections.abc import Awaitable, Callable
from pathlib import Path
from typing import Any, Literal, TypedDict
from urllib.parse import urlparse

from langgraph.checkpoint.memory import MemorySaver
from langgraph.graph import END, START, StateGraph

from core.behavior.inference_engine import BehavioralInferenceEngine
from core.browser.interaction_engine import InteractionEngine
from core.discovery.crawler import DiscoveryEngine
from core.discovery.relationship_graph import build_application_relationship_graph
from core.domain.behavior import BehavioralIR
from core.domain.discovery import DiscoveryConfig, DiscoveryResult
from core.domain.evidence import EvidenceKind
from core.domain.interaction import ActionCommand, ActionRecord
from core.domain.models import EpistemicStatus, JobStatus, ScopePolicy
from core.domain.network import NetworkIntelligenceReport
from core.domain.scare import (
    CandidateExperiment,
    ExperimentOutcome,
    Hypothesis,
    HypothesisStatus,
    SCAREConfig,
)
from core.domain.verification import CounterexampleRecord, DifferentialTrace, TraceStep
from core.evidence.store import EvidenceStore
from core.exceptions import PolicyViolationError
from core.experiments.selector import ExperimentSelector, shannon_entropy
from core.hypotheses.executable import (
    canonical_outcome_key,
    output_matches_prediction,
    predict_rule_output,
)
from core.hypotheses.generator import HypothesisGenerator
from core.interfaces.browser import BrowserDriver
from core.interfaces.llm import LLMProvider
from core.learning.boundary_discovery import BoundaryDiscoveryEngine
from core.learning.constraint_solver import Z3DistinguishingSolver
from core.logging import get_logger
from core.network.correlator import NetworkIntelligenceEngine
from core.reconstruction.exporter import ArtifactExporter
from core.repair.repair_engine import _synthesize_rule_from_counterexamples
from core.security.code_scanner import scan_directory
from core.security.policy import SecurityPolicyEngine
from core.verification.differential import DifferentialVerifier
from core.verification.sandbox import IsolatedSandboxRunner, safe_http_request

logger = get_logger(__name__)

CheckpointCallback = Callable[[str, int, dict[str, Any]], Awaitable[None]]
SynthesisHook = Callable[[BehavioralIR, dict[str, Any]], Awaitable[dict[str, Any]]]
SandboxHook = Callable[[dict[str, Any]], Awaitable[dict[str, Any]]]
VerifyHook = Callable[[BehavioralIR, dict[str, Any]], Awaitable[dict[str, Any]]]
RepairHook = Callable[
    [BehavioralIR, list[dict[str, Any]], dict[str, Any]], Awaitable[dict[str, Any]]
]
ExportHook = Callable[[BehavioralIR, dict[str, Any]], Awaitable[dict[str, Any]]]


class ReverseXGraphState(TypedDict, total=False):
    """Typed shared state flowing across the 17-node LangGraph reconstruction pipeline."""

    job_id: str
    project_id: str
    target_url: str
    scope_policy: dict[str, Any]
    step_index: int
    current_node: str
    job_status: str
    cancelled: bool
    human_approved: bool
    requires_human_review: bool
    review_reason: str
    error_message: str | None
    execution_trace: list[str]

    # Budgets & counters
    actions_executed: int
    experiments_executed: int
    repair_iterations: int
    llm_tokens_used: int

    # Discovery & interaction
    discovery_result: dict[str, Any] | None
    resume_discovery: dict[str, Any] | None
    extra_authorized_hosts: list[str]
    paused: bool
    semantic_summary: dict[str, Any]
    planned_actions: list[dict[str, Any]]
    pending_action: dict[str, Any] | None
    action_records: list[dict[str, Any]]
    network_report: dict[str, Any] | None
    application_graph: dict[str, Any] | None

    # Learning & SCARE
    behavioral_ir: dict[str, Any] | None
    rule_target: str
    hypotheses: list[dict[str, Any]]
    candidate_experiments: list[dict[str, Any]]
    selected_experiment: dict[str, Any] | None
    experiment_history: list[dict[str, Any]]
    executed_experiment_keys: list[str]
    learning_phase: str  # "exploration" | "scare_probe" | "done"

    # Synthesis, verification, repair, export
    generated_artifacts: dict[str, Any]
    sandbox_status: dict[str, Any]
    verification_report: dict[str, Any]
    counterexamples: list[dict[str, Any]]
    export_bundle: dict[str, Any]


class _SafeCheckpointerSerde:
    """Pure-Python checkpointer serializer avoiding native ormsgpack panics on scraped data."""

    @staticmethod
    def _encode_val(val: Any) -> Any:
        if isinstance(val, tuple):
            return {"__rx_tuple__": [_SafeCheckpointerSerde._encode_val(v) for v in val]}
        if isinstance(val, list):
            return [_SafeCheckpointerSerde._encode_val(v) for v in val]
        if isinstance(val, dict):
            return {str(k): _SafeCheckpointerSerde._encode_val(v) for k, v in val.items()}
        if val is None or isinstance(val, bool | int | float | str):
            return val
        return str(val)

    @staticmethod
    def _decode_val(val: Any) -> Any:
        if isinstance(val, list):
            return [_SafeCheckpointerSerde._decode_val(v) for v in val]
        if isinstance(val, dict):
            if len(val) == 1 and "__rx_tuple__" in val:
                return tuple(_SafeCheckpointerSerde._decode_val(v) for v in val["__rx_tuple__"])
            return {k: _SafeCheckpointerSerde._decode_val(v) for k, v in val.items()}
        return val

    def dumps_typed(self, obj: Any) -> tuple[str, bytes]:
        if obj is None:
            return ("null", b"")
        if isinstance(obj, bytes):
            return ("bytes", obj)
        if isinstance(obj, bytearray):
            return ("bytearray", bytes(obj))
        encoded = self._encode_val(obj)
        raw = json.dumps(encoded, ensure_ascii=True, allow_nan=False).encode("utf-8")
        return ("rx_json", raw)

    def loads_typed(self, data: tuple[str, bytes]) -> Any:
        kind, payload = data
        if kind == "null":
            return None
        if kind == "bytes":
            return payload
        if kind == "bytearray":
            return bytearray(payload)
        if kind == "rx_json":
            return self._decode_val(json.loads(payload.decode("utf-8")))
        raise ValueError(f"Unsupported checkpoint serialization type: {kind}")


class ReverseXWorkflowRunner:
    """Builds and executes the 17-node LangGraph workflow with durable checkpoints."""

    def __init__(
        self,
        *,
        browser_factory: Callable[[SecurityPolicyEngine, NetworkIntelligenceEngine], BrowserDriver]
        | None = None,
        llm_provider: LLMProvider | None = None,
        evidence_store: EvidenceStore | None = None,
        checkpoint_callback: CheckpointCallback | None = None,
        synthesis_hook: SynthesisHook | None = None,
        sandbox_hook: SandboxHook | None = None,
        verify_hook: VerifyHook | None = None,
        repair_hook: RepairHook | None = None,
        export_hook: ExportHook | None = None,
        generated_root: Path | None = None,
        artifacts_root: Path | None = None,
        verify_traces: list[DifferentialTrace] | None = None,
        control_signal_cb: Callable[[str], Awaitable[Literal["continue", "pause", "cancel"]]]
        | None = None,
        discovery_progress_cb: Callable[[str, DiscoveryResult], Awaitable[None]] | None = None,
    ) -> None:
        self._browser_factory = browser_factory
        self._llm = llm_provider
        self._evidence = evidence_store or EvidenceStore()
        self._checkpoint_cb = checkpoint_callback
        self._synthesis_hook = synthesis_hook
        self._sandbox_hook = sandbox_hook
        self._verify_hook = verify_hook
        self._repair_hook = repair_hook
        self._export_hook = export_hook
        self._generated_root = generated_root
        self._artifacts_root = artifacts_root
        self._verify_traces = verify_traces
        self._control_signal_cb = control_signal_cb
        self._discovery_progress_cb = discovery_progress_cb
        self._checkpointer = MemorySaver(serde=_SafeCheckpointerSerde())
        self._runtime_cache: dict[str, dict[str, Any]] = {}

    def build_graph(self) -> Any:
        """Compile the 17-node StateGraph with conditional routing."""
        builder = StateGraph(ReverseXGraphState)

        builder.add_node("scope_validation", self._node_scope_validation)
        builder.add_node("application_discovery", self._node_application_discovery)
        builder.add_node("semantic_analysis", self._node_semantic_analysis)
        builder.add_node("action_planning", self._node_action_planning)
        builder.add_node("policy_validation", self._node_policy_validation)
        builder.add_node("browser_execution", self._node_browser_execution)
        builder.add_node("evidence_collection", self._node_evidence_collection)
        builder.add_node("behavioral_model_construction", self._node_behavioral_model)
        builder.add_node("hypothesis_generation", self._node_hypothesis_generation)
        builder.add_node("experiment_selection", self._node_experiment_selection)
        builder.add_node("hypothesis_refinement", self._node_hypothesis_refinement)
        builder.add_node("code_synthesis", self._node_code_synthesis)
        builder.add_node("sandbox_execution", self._node_sandbox_execution)
        builder.add_node("differential_verification", self._node_differential_verification)
        builder.add_node("counterexample_analysis", self._node_counterexample_analysis)
        builder.add_node("code_repair", self._node_code_repair)
        builder.add_node("artifact_export", self._node_artifact_export)

        builder.add_edge(START, "scope_validation")
        builder.add_conditional_edges(
            "scope_validation",
            self._route_after_scope,
            {"valid": "application_discovery", "invalid": END},
        )
        builder.add_edge("application_discovery", "semantic_analysis")
        builder.add_edge("semantic_analysis", "action_planning")
        builder.add_edge("action_planning", "policy_validation")
        builder.add_conditional_edges(
            "policy_validation",
            self._route_after_policy,
            {
                "approved": "browser_execution",
                "needs_review": END,
                "skip_to_model": "behavioral_model_construction",
                "skip_to_refine": "hypothesis_refinement",
            },
        )
        builder.add_edge("browser_execution", "evidence_collection")
        builder.add_conditional_edges(
            "evidence_collection",
            self._route_after_evidence,
            {
                "continue_discovery": "action_planning",
                "build_model": "behavioral_model_construction",
                "refine_hypothesis": "hypothesis_refinement",
            },
        )
        builder.add_edge("behavioral_model_construction", "hypothesis_generation")
        builder.add_edge("hypothesis_generation", "experiment_selection")
        builder.add_conditional_edges(
            "experiment_selection",
            self._route_after_experiment_selection,
            {"run_probe": "policy_validation", "synthesize": "code_synthesis"},
        )
        builder.add_conditional_edges(
            "hypothesis_refinement",
            self._route_after_refinement,
            {
                "regenerate": "hypothesis_generation",
                "next_experiment": "experiment_selection",
                "synthesize": "code_synthesis",
            },
        )
        builder.add_edge("code_synthesis", "sandbox_execution")
        builder.add_conditional_edges(
            "sandbox_execution",
            self._route_after_sandbox,
            {
                "healthy": "differential_verification",
                "repair": "code_repair",
                "export": "artifact_export",
            },
        )
        builder.add_conditional_edges(
            "differential_verification",
            self._route_after_verification,
            {"counterexample": "counterexample_analysis", "export": "artifact_export"},
        )
        builder.add_edge("counterexample_analysis", "code_repair")
        builder.add_edge("code_repair", "sandbox_execution")
        builder.add_edge("artifact_export", END)

        return builder.compile(checkpointer=self._checkpointer)

    async def run(self, initial_state: ReverseXGraphState, *, thread_id: str) -> ReverseXGraphState:
        """Execute the compiled workflow graph with durable checkpointing."""
        graph = self.build_graph()
        policy_cfg = ScopePolicy.model_validate(initial_state.get("scope_policy") or {})
        rec_limit = max(150, policy_cfg.max_actions * 3 + 80)
        config = {"configurable": {"thread_id": thread_id}, "recursion_limit": rec_limit}
        try:
            final_state = await graph.ainvoke(initial_state, config=config)
            return final_state  # type: ignore[no-any-return]
        finally:
            await self._cleanup_runtime(initial_state.get("job_id", ""))

    async def _cleanup_runtime(self, job_id: str) -> None:
        ctx = self._runtime_cache.pop(job_id, None)
        if ctx and ctx.get("browser") is not None:
            try:
                await ctx["browser"].stop()
            except Exception as exc:
                logger.warning("browser_cleanup_failed", job_id=job_id, error=str(exc))

    def _get_policy(self, state: ReverseXGraphState) -> SecurityPolicyEngine:
        return SecurityPolicyEngine(ScopePolicy.model_validate(state.get("scope_policy") or {}))

    async def _checkpoint(self, state: ReverseXGraphState, node_name: str) -> dict[str, Any]:
        step = int(state.get("step_index", 0)) + 1
        trace = [*state.get("execution_trace", []), node_name]
        if self._checkpoint_cb is not None:
            await self._checkpoint_cb(
                node_name,
                step,
                {
                    "job_status": state.get("job_status"),
                    "actions_executed": state.get("actions_executed", 0),
                    "experiments_executed": state.get("experiments_executed", 0),
                    "repair_iterations": state.get("repair_iterations", 0),
                },
            )
        return {"step_index": step, "current_node": node_name, "execution_trace": trace}

    async def _ensure_runtime(self, state: ReverseXGraphState) -> dict[str, Any]:
        job_id = state["job_id"]
        if job_id in self._runtime_cache:
            return self._runtime_cache[job_id]
        policy = self._get_policy(state)
        net_engine = NetworkIntelligenceEngine(policy)
        browser = self._browser_factory(policy, net_engine) if self._browser_factory else None
        if browser is not None:
            await browser.start()
        interactor = (
            InteractionEngine(
                browser,
                policy,
                llm_provider=self._llm,
                network_event_counter=net_engine.event_count,
                network_event_slice=net_engine.event_ids_since,
            )
            if browser is not None
            else None
        )
        ctx = {"policy": policy, "net": net_engine, "browser": browser, "interactor": interactor}
        self._runtime_cache[job_id] = ctx
        return ctx

    # --- 17 Workflow Nodes ---

    async def _node_scope_validation(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "scope_validation")
        if state.get("cancelled"):
            return {**cp, "job_status": JobStatus.CANCELLED.value}
        policy = self._get_policy(state)
        try:
            validated_url = policy.validate_url(state["target_url"])
        except PolicyViolationError as exc:
            return {
                **cp,
                "job_status": JobStatus.FAILED.value,
                "error_message": exc.message,
            }
        return {
            **cp,
            "target_url": validated_url,
            "job_status": JobStatus.EXPLORING.value,
            "learning_phase": "exploration",
            "error_message": None,
        }

    async def _node_application_discovery(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "application_discovery")
        ctx = await self._ensure_runtime(state)
        browser: BrowserDriver | None = ctx["browser"]
        policy: SecurityPolicyEngine = ctx["policy"]
        if browser is None:
            return {
                **cp,
                "discovery_result": DiscoveryResult(
                    target_url=state["target_url"], strategy="priority"
                ).model_dump(mode="json"),
            }

        cfg = DiscoveryConfig(
            mode=policy.policy.exploration_mode,
            strategy=policy.policy.crawl_strategy,
            max_depth=policy.policy.max_depth,
            max_pages=policy.policy.max_pages,
            max_actions=policy.policy.max_actions,
            max_requests=policy.policy.max_requests,
            max_duration_sec=policy.policy.max_duration_sec,
            max_memory_mb=policy.policy.max_memory_mb,
            worker_concurrency=policy.policy.worker_concurrency,
            max_scroll_steps=policy.policy.max_scroll_steps,
            max_per_route_pattern=policy.policy.max_per_route_pattern,
            check_responsive=False,
        )
        discovery = DiscoveryEngine(browser, policy, cfg)
        resume_raw = state.get("resume_discovery")
        resume_res = DiscoveryResult.model_validate(resume_raw) if resume_raw else None
        job_id = state["job_id"]

        async def _ctrl_check() -> Literal["continue", "pause", "cancel"]:
            if self._control_signal_cb is not None:
                return await self._control_signal_cb(job_id)
            return "continue"

        async def _on_prog(res: DiscoveryResult) -> None:
            if self._discovery_progress_cb is not None:
                await self._discovery_progress_cb(job_id, res)

        result = await discovery.discover(
            state["target_url"],
            resume_from=resume_res,
            control_check=_ctrl_check,
            progress_callback=_on_prog,
            extra_authorized_hosts=list(state.get("extra_authorized_hosts", [])),
        )
        stop_reason = result.telemetry.stop_reason if result.telemetry else "completed"
        self._evidence.record(
            job_id=state["job_id"],
            kind=EvidenceKind.APPLICATION_STATE,
            epistemic_status=EpistemicStatus.OBSERVED,
            source_ref=f"discovery://{state['target_url']}",
            data={
                "pages_visited": result.pages_visited,
                "states": result.unique_state_hashes,
                "origins": len(result.discovered_origins),
                "failed_pages": len(result.failed_pages),
            },
        )
        return {
            **cp,
            "discovery_result": result.model_dump(mode="json"),
            "paused": stop_reason == "paused",
            "cancelled": stop_reason == "cancelled",
        }

    async def _node_semantic_analysis(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "semantic_analysis")
        disc = DiscoveryResult.model_validate(
            state.get("discovery_result")
            or {"target_url": state["target_url"], "strategy": "priority"}
        )
        controls_count = sum(len(p.controls) for p in disc.pages)
        forms_count = sum(len(p.forms) for p in disc.pages)
        techs = [t.name for t in disc.technologies]
        domain_hint = " ".join(p.title + " " + p.text_excerpt[:120] for p in disc.pages)
        return {
            **cp,
            "semantic_summary": {
                "controls_count": controls_count,
                "forms_count": forms_count,
                "technologies": techs,
                "domain_hint": domain_hint[:400],
            },
        }

    async def _node_action_planning(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "action_planning")
        if state.get("paused") or state.get("cancelled"):
            return {**cp, "pending_action": None}
        ctx = await self._ensure_runtime(state)
        interactor: InteractionEngine | None = ctx["interactor"]
        planned = list(state.get("planned_actions", []))

        if not planned and int(state.get("actions_executed", 0)) == 0 and interactor is not None:
            disc = DiscoveryResult.model_validate(
                state.get("discovery_result")
                or {"target_url": state["target_url"], "strategy": "priority"}
            )
            policy = self._get_policy(state)
            seen_action_keys: set[tuple[str, str]] = set()
            seen_global_labels: set[tuple[str, str]] = set()
            all_cmds: list[dict[str, Any]] = []
            max_replay_actions = min(max(1, policy.policy.max_actions), 15)
            for page in disc.pages[: max(1, min(policy.policy.max_pages, 15))]:
                per_page_count = 0
                for cmd in interactor.plan_page_interactions(page):
                    lbl_norm = (cmd.label or "").strip().lower()
                    if lbl_norm in {"skip navigation", "skip to content", "back"}:
                        continue
                    cmd_key = (page.url, cmd.selector)
                    g_key = (cmd.action_type.value, lbl_norm or cmd.selector)
                    if cmd_key in seen_action_keys or g_key in seen_global_labels:
                        continue
                    seen_action_keys.add(cmd_key)
                    seen_global_labels.add(g_key)
                    dumped = cmd.model_dump(mode="json")
                    dumped["page_url"] = page.url
                    all_cmds.append(dumped)
                    per_page_count += 1
                    if per_page_count >= 6 or len(all_cmds) >= max_replay_actions:
                        break
                if len(all_cmds) >= max_replay_actions:
                    break
            planned = all_cmds[:max_replay_actions]

        if not planned:
            return {**cp, "pending_action": None}
        next_cmd = planned.pop(0)
        return {**cp, "planned_actions": planned, "pending_action": next_cmd}

    async def _node_policy_validation(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "policy_validation")
        policy = self._get_policy(state)
        phase = state.get("learning_phase", "exploration")

        if state.get("cancelled"):
            return {
                **cp,
                "requires_human_review": True,
                "review_reason": "cancelled",
                "job_status": JobStatus.CANCELLED.value,
            }
        if state.get("paused"):
            return {
                **cp,
                "requires_human_review": True,
                "review_reason": "paused",
                "job_status": JobStatus.PAUSED.value,
            }
        if self._control_signal_cb is not None:
            sig = await self._control_signal_cb(state["job_id"])
            if sig == "cancel":
                return {
                    **cp,
                    "cancelled": True,
                    "requires_human_review": True,
                    "review_reason": "cancelled",
                    "job_status": JobStatus.CANCELLED.value,
                }
            if sig == "pause":
                return {
                    **cp,
                    "paused": True,
                    "requires_human_review": True,
                    "review_reason": "paused",
                    "job_status": JobStatus.PAUSED.value,
                }

        if phase == "exploration":
            pending = state.get("pending_action")
            if pending is None:
                return {**cp, "requires_human_review": False}
            if int(state.get("actions_executed", 0)) >= policy.policy.max_actions:
                return {**cp, "pending_action": None}
            label = str(pending.get("label", ""))
            if policy.is_consequential_action(label) and not state.get("human_approved", False):
                return {
                    **cp,
                    "requires_human_review": True,
                    "review_reason": f"Consequential action requires approval: {label}",
                    "job_status": JobStatus.NEEDS_REVIEW.value,
                }
            return {**cp, "requires_human_review": False}

        # SCARE probe validation
        sel_exp = state.get("selected_experiment")
        if sel_exp is None:
            return {**cp, "requires_human_review": False}
        try:
            policy.validate_http_method(str(sel_exp.get("method", "POST")))
            target = str(sel_exp.get("target_endpoint_or_control", ""))
            if target.startswith(("http://", "https://")):
                policy.validate_url(target)
        except PolicyViolationError as exc:
            return {
                **cp,
                "selected_experiment": None,
                "requires_human_review": True,
                "review_reason": exc.message,
                "job_status": JobStatus.NEEDS_REVIEW.value,
            }
        return {**cp, "requires_human_review": False}

    async def _node_browser_execution(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "browser_execution")
        ctx = await self._ensure_runtime(state)
        phase = state.get("learning_phase", "exploration")

        if phase == "exploration":
            interactor: InteractionEngine | None = ctx["interactor"]
            pending = state.get("pending_action")
            records = list(state.get("action_records", []))
            if interactor is not None and pending is not None:
                cmd = ActionCommand.model_validate(pending)
                nav_url = cmd.page_url or state["target_url"]
                try:
                    cur_snap = await ctx["browser"].snapshot()
                    if int(state.get("actions_executed", 0)) == 0 or (
                        cmd.page_url and cur_snap.url.split("#")[0] != cmd.page_url.split("#")[0]
                    ):
                        await ctx["browser"].navigate(nav_url)
                    rec = await interactor.execute_command(cmd)
                except Exception as exc:
                    from core.domain.interaction import StateSummary

                    rec = ActionRecord(
                        action_id=cmd.action_id,
                        element_identifier=cmd.selector,
                        action_type=cmd.action_type,
                        input_value=cmd.input_value,
                        initial_state=StateSummary(url=nav_url, route_path="/", state_hash=""),
                        execution_outcome="failed",
                        error_message=str(exc)[:300],
                    )
                records.append(rec.model_dump(mode="json"))
                return {
                    **cp,
                    "action_records": records,
                    "actions_executed": int(state.get("actions_executed", 0)) + 1,
                    "pending_action": None,
                }
            return {**cp, "pending_action": None}

        # SCARE probe execution (live policy-checked HTTP probe when endpoint is targeted)
        sel_exp = state.get("selected_experiment")
        if sel_exp is None:
            return cp
        exp = CandidateExperiment.model_validate(sel_exp)
        policy: SecurityPolicyEngine = ctx["policy"]
        probe_out: dict[str, Any] = {"inputs": exp.inputs, "status": "observed"}
        target_spec = exp.target_endpoint_or_control
        ep_path = target_spec.split(" ", 1)[-1] if " " in target_spec else target_spec
        if ep_path.startswith("/"):
            net_rep_cur = NetworkIntelligenceReport.model_validate(
                state.get("network_report") or {}
            )
            ep_origin = next(
                (
                    e.base_url
                    for e in net_rep_cur.endpoints
                    if e.base_url and f"{e.method} {e.path_template}" == target_spec
                ),
                None,
            )
            probe_base = ep_origin or state["target_url"]
            probe_url = f"{probe_base.rstrip('/')}{ep_path}"
            try:
                resp = await safe_http_request(
                    policy=policy,
                    method=exp.method,
                    url=probe_url,
                    json_body=exp.inputs,
                )
                try:
                    parsed = resp.json()
                    probe_out = parsed if isinstance(parsed, dict) else {"data": parsed}
                except ValueError:
                    probe_out = {"text": resp.text[:200]}
                if resp.status_code >= 400:
                    probe_out = {"accepted": False, "status_code": resp.status_code}
            except Exception as exc:
                logger.warning("scare_http_probe_failed", url=probe_url, error=str(exc))
                probe_out = {"error": str(exc), "status_code": 500}
        elif ctx["browser"] is not None:
            snap = await ctx["browser"].snapshot()
            probe_out["state_hash"] = snap.state_hash
            probe_out["text"] = snap.text_excerpt[:160]
        return {
            **cp,
            "experiments_executed": int(state.get("experiments_executed", 0)) + 1,
            "semantic_summary": {
                **state.get("semantic_summary", {}),
                "last_probe_output": probe_out,
            },
        }

    async def _node_evidence_collection(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "evidence_collection")
        phase = state.get("learning_phase", "exploration")
        policy = self._get_policy(state)
        if (
            phase == "exploration"
            and state.get("planned_actions")
            and int(state.get("actions_executed", 0)) < policy.policy.max_actions
        ):
            return cp
        ctx = await self._ensure_runtime(state)
        net_engine: NetworkIntelligenceEngine = ctx["net"]
        actions = [ActionRecord.model_validate(a) for a in state.get("action_records", [])]
        disc = DiscoveryResult.model_validate(
            state.get("discovery_result")
            or {"target_url": state["target_url"], "strategy": "priority"}
        )
        report = net_engine.analyze(
            title=state.get("project_id", "Target"),
            target_url=state["target_url"],
            action_records=actions,
            inferred_endpoints=disc.inferred_endpoints,
        )
        return {**cp, "network_report": report.model_dump(mode="json")}

    async def _node_behavioral_model(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "behavioral_model_construction")
        actions = [ActionRecord.model_validate(a) for a in state.get("action_records", [])]
        net_report = NetworkIntelligenceReport.model_validate(state.get("network_report") or {})
        disc = DiscoveryResult.model_validate(
            state.get("discovery_result")
            or {"target_url": state["target_url"], "strategy": "priority"}
        )
        builder = BehavioralInferenceEngine(self._evidence)
        ir = builder.build_ir(
            project_id=state["project_id"],
            job_id=state["job_id"],
            target_url=state["target_url"],
            actions=actions,
            network_report=net_report,
            discovery=disc,
        )
        primary_ep = next(
            (
                ep
                for ep in net_report.endpoints
                if ep.method in {"POST", "PUT", "PATCH"} and ep.observed_count > 0
            ),
            next(
                (ep for ep in net_report.endpoints if ep.observed_count > 0),
                net_report.endpoints[0] if net_report.endpoints else None,
            ),
        )
        rule_target = (
            f"{primary_ep.method} {primary_ep.path_template}"
            if primary_ep is not None
            else state["target_url"]
        )
        return {
            **cp,
            "job_status": JobStatus.LEARNING.value,
            "learning_phase": "scare_probe",
            "behavioral_ir": ir.model_dump(mode="json"),
            "rule_target": rule_target,
        }

    async def _node_hypothesis_generation(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "hypothesis_generation")
        gen = HypothesisGenerator(self._llm)
        domain_hint = str(state.get("semantic_summary", {}).get("domain_hint", ""))
        rule_target = state.get("rule_target", state["target_url"])
        net_report = NetworkIntelligenceReport.model_validate(state.get("network_report") or {})
        observations: list[dict[str, Any]] = []
        for ev in net_report.events:
            sig = f"{ev.method} {ev.normalized_path}"
            if sig == rule_target and isinstance(ev.request_body, dict):
                observations.append(
                    {
                        "inputs": ev.request_body,
                        "output": ev.response_body,
                        "status_code": ev.status_code,
                    }
                )
        for item in state.get("experiment_history", []):
            exp_data = item.get("experiment", {})
            out_data = item.get("observed_output", {})
            if exp_data.get("target_endpoint_or_control") == rule_target and isinstance(
                exp_data.get("inputs"), dict
            ):
                observations.append(
                    {
                        "inputs": exp_data["inputs"],
                        "output": out_data,
                        "status_code": int(
                            out_data.get("status_code", item.get("status_code", 200))
                            if isinstance(out_data, dict)
                            else item.get("status_code", 200)
                        ),
                    }
                )
        hyps = await gen.generate_for_domain(
            rule_target=rule_target,
            domain_hint=domain_hint,
            observations=observations,
        )
        # Generate schema-matched candidate experiments from observed request fields
        candidates = list(state.get("candidate_experiments", []))
        if not candidates and any(
            ep.method == "POST" and ep.observed_count > 0 for ep in net_report.endpoints
        ):
            sample_body: dict[str, Any] = {}
            for ob in observations:
                if isinstance(ob.get("inputs"), dict) and ob["inputs"]:
                    sample_body = dict(ob["inputs"])
                    break
            keys = set(sample_body.keys())
            if "current_state" in keys:
                for st_val in (
                    "DRAFT",
                    "QUEUED",
                    "TODO",
                    "IN_PROGRESS",
                    "REVIEW",
                    "VERIFIED",
                    "APPROVED",
                    "DONE",
                    "CANCELLED",
                ):
                    candidates.append(
                        CandidateExperiment(
                            target_endpoint_or_control=rule_target,
                            method="POST",
                            inputs={**sample_body, "current_state": st_val},
                        ).model_dump(mode="json")
                    )
            elif "qty" in keys and "subtotal" not in keys and "amount" not in keys:
                for q_val in (1, 3, 5, 8, 12, 18, 25):
                    candidates.append(
                        CandidateExperiment(
                            target_endpoint_or_control=rule_target,
                            method="POST",
                            inputs={**sample_body, "qty": q_val},
                        ).model_dump(mode="json")
                    )
            elif "amount" in keys and "subtotal" not in keys:
                for a_val in (5, 25, 60, 120, 220):
                    candidates.append(
                        CandidateExperiment(
                            target_endpoint_or_control=rule_target,
                            method="POST",
                            inputs={**sample_body, "amount": float(a_val)},
                        ).model_dump(mode="json")
                    )
            else:
                for v in (1, 10, 25, 60, 120):
                    candidates.append(
                        CandidateExperiment(
                            target_endpoint_or_control=rule_target,
                            method="POST",
                            inputs={**sample_body, "subtotal": v, "qty": max(1, int(v // 10))},
                        ).model_dump(mode="json")
                    )
        return {
            **cp,
            "hypotheses": [h.model_dump(mode="json") for h in hyps],
            "candidate_experiments": candidates,
            "llm_tokens_used": int(state.get("llm_tokens_used", 0)) + gen.last_tokens_used,
        }

    async def _node_experiment_selection(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "experiment_selection")
        policy = self._get_policy(state)
        if int(state.get("experiments_executed", 0)) >= policy.policy.max_experiments:
            return {**cp, "selected_experiment": None, "learning_phase": "done"}

        hyps = [Hypothesis.model_validate(h) for h in state.get("hypotheses", [])]
        surviving = [h for h in hyps if h.status != HypothesisStatus.FALSIFIED]
        if len(surviving) <= 1:
            return {**cp, "selected_experiment": None, "learning_phase": "done"}

        candidates = [
            CandidateExperiment.model_validate(c) for c in state.get("candidate_experiments", [])
        ]
        z3_exp = Z3DistinguishingSolver.find_distinguishing_experiment(
            surviving[0], surviving[1], endpoint=state.get("rule_target", state["target_url"])
        )
        if z3_exp is not None:
            if candidates and isinstance(candidates[0].inputs, dict):
                merged = {**candidates[0].inputs, **z3_exp.inputs}
                z3_exp = z3_exp.model_copy(update={"inputs": merged})
            candidates.append(z3_exp)

        executed = set(state.get("executed_experiment_keys", []))
        unseen = [
            c
            for c in candidates
            if canonical_outcome_key({"ep": c.target_endpoint_or_control, "in": c.inputs})
            not in executed
        ]
        selector = ExperimentSelector(
            policy, SCAREConfig(max_experiments=policy.policy.max_experiments)
        )
        choice = selector.select_best(unseen, surviving) if unseen else None
        if choice is None or choice[1].expected_info_gain < 1e-4:
            return {**cp, "selected_experiment": None, "learning_phase": "done"}

        exp, _ = choice
        return {
            **cp,
            "candidate_experiments": [c.model_dump(mode="json") for c in candidates],
            "selected_experiment": exp.model_dump(mode="json"),
        }

    async def _node_hypothesis_refinement(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "hypothesis_refinement")
        sel = state.get("selected_experiment")
        if sel is None:
            return cp
        exp = CandidateExperiment.model_validate(sel)
        probe_out = state.get("semantic_summary", {}).get("last_probe_output", {})
        obs_key = canonical_outcome_key(probe_out)
        hyps = [Hypothesis.model_validate(h) for h in state.get("hypotheses", [])]
        surviving = [h for h in hyps if h.status != HypothesisStatus.FALSIFIED]
        ent_before = shannon_entropy([h.weight for h in surviving])

        falsified_ids: list[str] = []
        surviving_ids: list[str] = []
        for h in surviving:
            pred = predict_rule_output(h.rule_spec, exp.inputs)
            if output_matches_prediction(pred, probe_out):
                h.confirmations += 1
                surviving_ids.append(h.hypothesis_id)
            else:
                h.contradictions += 1
                h.status = HypothesisStatus.FALSIFIED
                h.weight = 0.0
                falsified_ids.append(h.hypothesis_id)

        rem = [h for h in hyps if h.status != HypothesisStatus.FALSIFIED]
        total_w = sum(h.weight for h in rem)
        if total_w > 0:
            for h in rem:
                h.weight /= total_w

        executed = [
            *state.get("executed_experiment_keys", []),
            canonical_outcome_key({"ep": exp.target_endpoint_or_control, "in": exp.inputs}),
        ]
        outcome = ExperimentOutcome(
            experiment=exp,
            observed_output=probe_out,
            normalized_key=obs_key,
            falsified_hypothesis_ids=falsified_ids,
            surviving_hypothesis_ids=surviving_ids,
            entropy_before=ent_before,
            entropy_after=shannon_entropy([h.weight for h in rem]),
        )
        return {
            **cp,
            "hypotheses": [h.model_dump(mode="json") for h in hyps],
            "executed_experiment_keys": executed,
            "selected_experiment": None,
            "experiment_history": [
                *state.get("experiment_history", []),
                outcome.model_dump(mode="json"),
            ],
        }

    def _default_exporter(self) -> ArtifactExporter:
        gen_root = self._generated_root or Path(tempfile.mkdtemp(prefix="rx_gen_"))
        art_root = self._artifacts_root or Path(tempfile.mkdtemp(prefix="rx_art_"))
        self._generated_root = gen_root
        self._artifacts_root = art_root
        return ArtifactExporter(generated_root=gen_root, artifacts_root=art_root)

    async def _node_code_synthesis(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "code_synthesis")
        ir = BehavioralIR.model_validate(state["behavioral_ir"])
        # Transfer highest-weight surviving SCARE hypothesis into BehavioralIR rules before codegen
        hyps = [Hypothesis.model_validate(h) for h in state.get("hypotheses", [])]
        surviving = sorted(
            [h for h in hyps if h.status != HypothesisStatus.FALSIFIED],
            key=lambda h: h.weight,
            reverse=True,
        )
        if surviving:
            from core.domain.behavior import IRRule

            best = surviving[0]
            rule_spec = best.rule_spec
            rule_name = best.name
            rule_desc = best.description

            # Stage 1: Numerical boundary refinement over live HTTP target when applicable
            ep_part = (
                best.rule_target.split(" ", 1)[-1] if " " in best.rule_target else best.rule_target
            )
            ep_method = best.rule_target.split(" ", 1)[0] if " " in best.rule_target else "POST"
            if (
                self._synthesis_hook is None
                and ep_part.startswith("/")
                and state["target_url"].startswith(("http://", "https://"))
                and rule_spec.rule_kind
                in {
                    "threshold_discount",
                    "tiered_discount",
                    "percentage_discount",
                    "inventory_cap",
                }
            ):
                net_report_cur = NetworkIntelligenceReport.model_validate(
                    state.get("network_report") or {}
                )
                is_int = rule_spec.rule_kind == "inventory_cap"
                axis_candidates = ("qty", "quantity") if is_int else ("subtotal", "amount")
                axis_name = "qty" if is_int else "subtotal"
                seed_pts: list[tuple[float, dict[str, Any], int]] = []

                for ev in net_report_cur.events:
                    if f"{ev.method} {ev.normalized_path}" == best.rule_target and isinstance(
                        ev.request_body, dict
                    ):
                        for k in axis_candidates:
                            if isinstance(ev.request_body.get(k), (int, float)):
                                axis_name = k
                                out_d = (
                                    ev.response_body if isinstance(ev.response_body, dict) else {}
                                )
                                seed_pts.append(
                                    (float(ev.request_body[k]), out_d, int(ev.status_code))
                                )
                                break
                for item in state.get("experiment_history", []):
                    ed = item.get("experiment", {})
                    if ed.get("target_endpoint_or_control") == best.rule_target and isinstance(
                        ed.get("inputs"), dict
                    ):
                        for k in axis_candidates:
                            if isinstance(ed["inputs"].get(k), (int, float)):
                                axis_name = k
                                od = item.get("observed_output", {})
                                st = int(
                                    od.get("status_code", item.get("status_code", 200))
                                    if isinstance(od, dict)
                                    else item.get("status_code", 200)
                                )
                                seed_pts.append(
                                    (
                                        float(ed["inputs"][k]),
                                        od if isinstance(od, dict) else {},
                                        st,
                                    )
                                )
                                break

                if len(seed_pts) >= 2:
                    policy_eng = self._get_policy(state)
                    probe_url = f"{state['target_url'].rstrip('/')}{ep_part}"
                    matching_body = next(
                        (
                            ev.request_body
                            for ev in net_report_cur.events
                            if f"{ev.method} {ev.normalized_path}" == best.rule_target
                            and isinstance(ev.request_body, dict)
                        ),
                        {},
                    )
                    base_inputs = {k: v for k, v in matching_body.items() if k != axis_name}

                    async def _num_probe(x_val: float) -> tuple[dict[str, Any], int]:
                        payload = {**base_inputs, axis_name: int(x_val) if is_int else x_val}
                        try:
                            resp = await safe_http_request(
                                policy=policy_eng,
                                method=ep_method,
                                url=probe_url,
                                json_body=payload,
                            )
                            try:
                                parsed = resp.json()
                                body = parsed if isinstance(parsed, dict) else {"data": parsed}
                            except ValueError:
                                body = {"text": resp.text[:200]}
                            return body, resp.status_code
                        except Exception as exc:
                            return {"error": str(exc), "status_code": 500}, 500

                    bd_engine = BoundaryDiscoveryEngine()
                    intervals, bd_unknowns, samples = await bd_engine.discover_from_observations(
                        field_name=axis_name,
                        target_endpoint=best.rule_target,
                        initial_observations=seed_pts,
                        probe_fn=_num_probe,
                        is_integer=is_int,
                        total_budget=max(24, policy_eng.policy.max_experiments * 3),
                    )
                    if intervals:
                        ir.boundary_intervals = [
                            iv
                            for iv in ir.boundary_intervals
                            if iv.target_endpoint != best.rule_target
                        ] + list(intervals)
                    for u in bd_unknowns:
                        ir.unknowns.append(u)
                    refined_spec = bd_engine.build_rule_spec_from_intervals(
                        intervals=intervals, samples=samples, is_integer=is_int
                    )
                    if refined_spec is not None:
                        rule_spec = refined_spec
                        rule_name = f"Boundary-refined {refined_spec.rule_kind}"
                        rule_desc = (
                            f"Refined via adaptive binary search & Z3 intervals "
                            f"({len(intervals)} boundary interval(s))"
                        )

            ir.rules = [r for r in ir.rules if r.target_endpoint != best.rule_target]
            ir.rules.append(
                IRRule(
                    name=rule_name,
                    category="business_logic",
                    description=rule_desc,
                    predicate_expr=rule_spec.expression
                    or f"{rule_spec.rule_kind}({rule_spec.params})",
                    target_endpoint=best.rule_target,
                    epistemic_status=EpistemicStatus.INFERRED,
                    confidence_basis=f"scare_weight={best.weight:.3f}",
                    evidence_refs=list(best.evidence_refs),
                )
            )

        # Stage 3/4 multi-endpoint & multivariable completion: explore uncovered POST endpoints
        if self._synthesis_hook is None and state["target_url"].startswith(("http://", "https://")):
            from core.learning.multivariate_inference import MultivariateInferenceEngine
            from core.learning.state_explorer import StateTransitionExplorer

            net_report_cur = NetworkIntelligenceReport.model_validate(
                state.get("network_report") or {}
            )
            disc_cur = DiscoveryResult.model_validate(
                state.get("discovery_result")
                or {"target_url": state["target_url"], "strategy": "priority"}
            )
            ui_tokens = [
                tok
                for p in disc_cur.pages
                for txt in (p.title, p.text_excerpt, *[c.text for c in p.controls])
                for tok in str(txt).replace(",", " ").split()
                if len(tok) >= 2 and tok.islower()
            ]
            policy_eng = self._get_policy(state)
            functional_prefixes = (
                "threshold_discount(",
                "tiered_discount(",
                "percentage_discount(",
                "inventory_cap(",
                "state_guard(",
                "flat_fee(",
                "multivariate_rule(",
                "constraint_guard(",
            )
            already_targeted = {
                r.target_endpoint
                for r in ir.rules
                if r.target_endpoint and r.predicate_expr.startswith(functional_prefixes)
            }
            for ep in net_report_cur.endpoints:
                sig2 = f"{ep.method} {ep.path_template}"
                if (
                    ep.method != "POST"
                    or "{id}" in ep.path_template
                    or not ep.path_template.startswith("/")
                ):
                    continue
                ep_events = [
                    ev
                    for ev in net_report_cur.events
                    if f"{ev.method} {ev.normalized_path}" == sig2
                    and isinstance(ev.request_body, dict)
                ]
                if not ep_events:
                    continue
                sample_req = dict(ep_events[0].request_body or {})
                tgt_host = (urlparse(state["target_url"]).hostname or "").lower()
                ep_host = (
                    (urlparse(ep.base_url).hostname or "").lower() if ep.base_url else tgt_host
                )
                loopbacks = {"127.0.0.1", "localhost", "::1"}
                same_project_host = (
                    ep_host == tgt_host
                    or (
                        tgt_host in loopbacks
                        and ep_host in loopbacks
                        and policy_eng.policy.allow_local_benchmark
                    )
                    or (
                        len(tgt_host.split(".")) >= 2
                        and len(ep_host.split(".")) >= 2
                        and tgt_host.split(".")[-2:] == ep_host.split(".")[-2:]
                    )
                )
                if not same_project_host:
                    continue
                probe_base = ep.base_url or state["target_url"]
                probe_url = f"{probe_base.rstrip('/')}{ep.path_template}"

                async def _probe_sec(
                    payload: dict[str, Any],
                    p_url: str = probe_url,
                ) -> tuple[dict[str, Any], int]:
                    try:
                        resp = await safe_http_request(
                            policy=policy_eng, method="POST", url=p_url, json_body=payload
                        )
                        try:
                            parsed = resp.json()
                            b = parsed if isinstance(parsed, dict) else {"data": parsed}
                        except ValueError:
                            b = {"text": resp.text[:200]}
                        return b, resp.status_code
                    except Exception as exc:
                        return {"error": str(exc), "status_code": 500}, 500

                # Stage 3: Complete multi-source state transition exploration
                if "current_state" in sample_req:
                    st_obs: list[dict[str, Any]] = [
                        {
                            "inputs": ev.request_body,
                            "output": ev.response_body or {},
                            "status_code": ev.status_code,
                        }
                        for ev in ep_events
                    ]
                    for item in state.get("experiment_history", []):
                        ed = item.get("experiment", {})
                        if ed.get("target_endpoint_or_control") == sig2 and isinstance(
                            ed.get("inputs"), dict
                        ):
                            od = item.get("observed_output", {})
                            st_obs.append(
                                {
                                    "inputs": ed["inputs"],
                                    "output": od if isinstance(od, dict) else {},
                                    "status_code": int(
                                        od.get("status_code", item.get("status_code", 200))
                                        if isinstance(od, dict)
                                        else item.get("status_code", 200)
                                    ),
                                }
                            )
                    st_exp = StateTransitionExplorer()
                    st_res = await st_exp.explore_endpoint(
                        endpoint=sig2,
                        base_payload=sample_req,
                        initial_observations=st_obs,
                        probe_fn=_probe_sec,
                        ui_texts=[p.title for p in disc_cur.pages],
                        max_probes=22,
                    )
                    if st_res.rule_spec is not None:
                        from core.domain.behavior import IRRule

                        ir.rules = [r for r in ir.rules if r.target_endpoint != sig2]
                        ir.rules.append(
                            IRRule(
                                name=f"State guard ({st_res.allowed_from} -> {st_res.next_state})",
                                category="state_guard",
                                description=(
                                    f"State coverage {len(st_res.cells)} candidates; "
                                    f"complete_coverage={st_res.complete_coverage}"
                                ),
                                predicate_expr=(
                                    f"{st_res.rule_spec.rule_kind}({st_res.rule_spec.params})"
                                ),
                                target_endpoint=sig2,
                                epistemic_status=EpistemicStatus.INFERRED,
                                confidence_basis=f"state_coverage={st_res.coverage_ratio:.2f}",
                            )
                        )
                    ir.unknowns.extend(st_res.unknowns)
                    already_targeted.add(sig2)
                    continue

                if sig2 in already_targeted:
                    continue

                # Case A: Numeric discount or integer two-sided quantity endpoint
                is_disc = any(k in sample_req for k in ("subtotal", "amount")) and any(
                    isinstance(ev.response_body, dict) and "discount" in ev.response_body
                    for ev in ep_events
                )
                is_qty_cap = ("qty" in sample_req or "quantity" in sample_req) and not is_disc
                if is_disc or is_qty_cap:
                    ax = (
                        ("subtotal" if "subtotal" in sample_req else "amount")
                        if is_disc
                        else ("qty" if "qty" in sample_req else "quantity")
                    )
                    base_in = {k: v for k, v in sample_req.items() if k != ax}
                    sec_obs: list[tuple[float, dict[str, Any], int]] = []
                    spans = (1, 3, 5, 10, 20) if is_qty_cap else (10.0, 60.0, 150.0, 250.0)
                    for v in spans:
                        out_s, st_s = await _probe_sec({**base_in, ax: v})
                        if st_s != 422:
                            sec_obs.append((float(v), out_s, st_s))
                    if len(sec_obs) >= 2:
                        bd = BoundaryDiscoveryEngine()

                        async def _sec_num(
                            xv: float,
                            bi: dict[str, Any] = base_in,
                            ak: str = ax,
                            qi: bool = is_qty_cap,
                            fn: Callable[
                                [dict[str, Any]], Awaitable[tuple[dict[str, Any], int]]
                            ] = _probe_sec,
                        ) -> tuple[dict[str, Any], int]:
                            return await fn({**bi, ak: int(xv) if qi else xv})

                        ivs, bunks, samps = await bd.discover_from_observations(
                            field_name=ax,
                            target_endpoint=sig2,
                            initial_observations=sec_obs,
                            probe_fn=_sec_num,
                            is_integer=is_qty_cap,
                            total_budget=28,
                        )
                        ir.boundary_intervals.extend(ivs)
                        ir.unknowns.extend(bunks)
                        spec2 = bd.build_rule_spec_from_intervals(
                            intervals=ivs, samples=samps, is_integer=is_qty_cap
                        )
                        if spec2 is not None:
                            from core.domain.behavior import IRRule

                            ir.rules = [r for r in ir.rules if r.target_endpoint != sig2]
                            ir.rules.append(
                                IRRule(
                                    name=f"Secondary-endpoint {spec2.rule_kind}",
                                    category="business_logic",
                                    description=f"Inferred multi-endpoint rule on {sig2}",
                                    predicate_expr=spec2.expression
                                    or f"{spec2.rule_kind}({spec2.params})",
                                    target_endpoint=sig2,
                                    epistemic_status=EpistemicStatus.INFERRED,
                                    confidence_basis=f"boundary_intervals={len(ivs)}",
                                )
                            )
                            already_targeted.add(sig2)
                            continue

                # Case C (Stage 4): Multivariate inference for non-CRUD multi-field routes
                has_crud_id = any(
                    isinstance(ev.response_body, dict) and "id" in ev.response_body
                    for ev in ep_events
                )
                has_decision_fields = any(
                    isinstance(ev.response_body, dict)
                    and any(
                        fk in ev.response_body
                        for fk in (
                            "discount",
                            "surcharge",
                            "fee",
                            "eligible",
                            "accepted",
                            "next_state",
                            "rate",
                            "tax",
                            "penalty",
                        )
                    )
                    for ev in ep_events
                )
                is_pure_crud = (
                    has_crud_id
                    and not has_decision_fields
                    and all(ev.status_code < 400 for ev in ep_events)
                )
                if len(sample_req) >= 2 and not is_pure_crud:
                    mv_obs: list[dict[str, Any]] = [
                        {
                            "inputs": ev.request_body,
                            "output": ev.response_body or {},
                            "status_code": ev.status_code,
                        }
                        for ev in ep_events
                    ]
                    mv_engine = MultivariateInferenceEngine()
                    mv_res = await mv_engine.discover(
                        endpoint=sig2,
                        initial_observations=mv_obs,
                        probe_fn=_probe_sec,
                        ui_tokens=ui_tokens,
                        budget=56 if len(sample_req) >= 3 else 40,
                    )
                    if mv_res.rule_spec is not None and mv_res.is_supported:
                        from core.domain.behavior import IRRule

                        ir.rules = [r for r in ir.rules if r.target_endpoint != sig2]
                        ir.rules.append(
                            IRRule(
                                name=f"Multivariate {sig2}",
                                category="business_logic",
                                description=(
                                    f"Features {mv_res.active_features} "
                                    f"({mv_res.explained_ratio:.0%} fit, "
                                    f"{mv_res.probes_used} probes)"
                                ),
                                predicate_expr=f"{mv_res.rule_spec.rule_kind}({mv_res.rule_spec.params})",
                                target_endpoint=sig2,
                                epistemic_status=EpistemicStatus.INFERRED,
                                confidence_basis=f"multivariate_fit={mv_res.explained_ratio:.3f}",
                            )
                        )
                    else:
                        ir.unknowns.extend(mv_res.unknowns)
        if self._synthesis_hook is not None:
            artifacts = await self._synthesis_hook(ir, dict(state))
        else:
            disc = DiscoveryResult.model_validate(
                state.get("discovery_result")
                or {"target_url": state["target_url"], "strategy": "priority"}
            )
            net_report = NetworkIntelligenceReport.model_validate(state.get("network_report") or {})
            artifacts = self._default_exporter().reconstruct_and_export(
                ir=ir, discovery=disc, network_report=net_report
            )
        return {
            **cp,
            "job_status": JobStatus.RECONSTRUCTING.value,
            "behavioral_ir": ir.model_dump(mode="json"),
            "generated_artifacts": artifacts,
        }

    async def _node_sandbox_execution(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "sandbox_execution")
        artifacts = state.get("generated_artifacts", {})
        if self._sandbox_hook is not None:
            sb_status = await self._sandbox_hook(artifacts)
        elif artifacts.get("project_dir"):
            backend_dir = Path(str(artifacts["project_dir"])) / "backend"
            scan = scan_directory(backend_dir)
            if not scan.passed:
                sb_status = {"healthy": False, "violations": scan.violations}
            else:
                try:
                    async with IsolatedSandboxRunner().run_backend(backend_dir) as sb_url:
                        sb_status = {"healthy": True, "sandbox_url": sb_url, "ast_scan": True}
                except Exception as exc:
                    sb_status = {"healthy": False, "error": str(exc)}
        else:
            sb_status = {"healthy": False, "error": "no_generated_artifacts"}
        return {**cp, "sandbox_status": sb_status}

    async def _node_differential_verification(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "differential_verification")
        ir = BehavioralIR.model_validate(state["behavioral_ir"])
        if self._verify_hook is not None:
            report = await self._verify_hook(ir, state.get("sandbox_status", {}))
        else:
            net_report = NetworkIntelligenceReport.model_validate(state.get("network_report") or {})
            traces = list(self._verify_traces or [])
            if not traces:
                steps: list[TraceStep] = []
                for ev in net_report.events:
                    is_api = (
                        ev.resource_type in {"fetch", "xhr"}
                        or "json" in ev.content_type.lower()
                        or ev.method != "GET"
                    )
                    if is_api and ev.method in {"GET", "POST"} and "{id}" not in ev.normalized_path:
                        payload = ev.request_body if isinstance(ev.request_body, dict) else {}
                        steps.append(TraceStep(method=ev.method, path=ev.path, payload=payload))
                for item in state.get("experiment_history", []):
                    exp_d = item.get("experiment", {})
                    target_ep = str(exp_d.get("target_endpoint_or_control", ""))
                    ep_path = target_ep.split(" ", 1)[-1] if " " in target_ep else target_ep
                    if ep_path.startswith("/") and isinstance(exp_d.get("inputs"), dict):
                        steps.append(
                            TraceStep(
                                method=str(exp_d.get("method", "POST")),
                                path=ep_path,
                                payload=exp_d["inputs"],
                            )
                        )
                for iv in ir.boundary_intervals:
                    ep_t = iv.target_endpoint
                    ep_m = ep_t.split(" ", 1)[0] if " " in ep_t else "POST"
                    ep_p = ep_t.split(" ", 1)[-1] if " " in ep_t else ep_t
                    if ep_p.startswith("/"):
                        comp = next(
                            (
                                dict(ev.request_body)
                                for ev in net_report.events
                                if f"{ev.method} {ev.normalized_path}" == ep_t
                                and isinstance(ev.request_body, dict)
                            ),
                            {},
                        )
                        b_inputs = BoundaryDiscoveryEngine.generate_boundary_verification_inputs(
                            [iv],
                            is_integer=(
                                iv.boundary_kind == "cap" or iv.resolution_tolerance >= 1.0
                            ),
                        )
                        for b_pay in b_inputs:
                            steps.append(
                                TraceStep(method=ep_m, path=ep_p, payload={**comp, **b_pay})
                            )
                if steps:
                    traces = [DifferentialTrace(name="observed_api_regression", steps=steps[:24])]

            proj_dir = state.get("generated_artifacts", {}).get("project_dir")
            if traces and proj_dir:
                backend_dir = Path(str(proj_dir)) / "backend"
                async with IsolatedSandboxRunner().run_backend(backend_dir) as sb_url:
                    vrep = await DifferentialVerifier().verify(
                        original_url=state["target_url"],
                        reconstructed_url=sb_url,
                        traces=traces,
                        behavioral_ir=ir,
                        policy_engine=self._get_policy(state),
                    )
                report = vrep.model_dump(mode="json")
            else:
                report = {
                    "total_steps": 0,
                    "passed_steps": 0,
                    "match_rate": 1.0,
                    "counterexamples": [],
                }
        raw_cxs = report.get("counterexamples", [])
        counterexamples = list(raw_cxs) if isinstance(raw_cxs, list) else []
        return {
            **cp,
            "job_status": JobStatus.VERIFYING.value,
            "verification_report": report,
            "counterexamples": counterexamples,
        }

    async def _node_counterexample_analysis(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "counterexample_analysis")
        for cx in state.get("counterexamples", []):
            self._evidence.record(
                job_id=state["job_id"],
                kind=EvidenceKind.COUNTEREXAMPLE,
                epistemic_status=EpistemicStatus.OBSERVED,
                source_ref="verifier://differential",
                data=cx,
            )
        return cp

    async def _node_code_repair(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "code_repair")
        ir = BehavioralIR.model_validate(state["behavioral_ir"])
        repairs = int(state.get("repair_iterations", 0)) + 1
        if self._repair_hook is not None:
            artifacts = await self._repair_hook(
                ir, state.get("counterexamples", []), state.get("generated_artifacts", {})
            )
            return {
                **cp,
                "repair_iterations": repairs,
                "behavioral_ir": ir.model_dump(mode="json"),
                "generated_artifacts": artifacts,
            }

        cxs = [CounterexampleRecord.model_validate(c) for c in state.get("counterexamples", [])]
        net_cur = NetworkIntelligenceReport.model_validate(state.get("network_report") or {})
        by_ep: dict[str, list[CounterexampleRecord]] = {}
        for cx in cxs:
            by_ep.setdefault(f"{cx.method} {cx.path}", []).append(cx)
        any_repaired = False
        for ep_key, ep_cxs in by_ep.items():
            # Merge prior history & traffic with counterexamples so repair stays monotonic
            merged_cxs = list(ep_cxs)
            for ev in net_cur.events:
                if f"{ev.method} {ev.normalized_path}" == ep_key and isinstance(
                    ev.request_body, dict
                ):
                    merged_cxs.append(
                        CounterexampleRecord(
                            trace_id="history",
                            step_index=0,
                            method=ev.method,
                            path=ev.normalized_path,
                            input_payload=ev.request_body,
                            original_status=ev.status_code,
                            original_body=ev.response_body,
                            reconstructed_status=ev.status_code,
                            reconstructed_body=ev.response_body,
                            mismatch_reason="history_baseline",
                        )
                    )
            for item in state.get("experiment_history", []):
                ed = item.get("experiment", {})
                if ed.get("target_endpoint_or_control") == ep_key and isinstance(
                    ed.get("inputs"), dict
                ):
                    od = item.get("observed_output", {})
                    st_o = int(
                        od.get("status_code", item.get("status_code", 200))
                        if isinstance(od, dict)
                        else item.get("status_code", 200)
                    )
                    merged_cxs.append(
                        CounterexampleRecord(
                            trace_id="history",
                            step_index=0,
                            method=str(ed.get("method", "POST")),
                            path=ep_key.split(" ", 1)[-1],
                            input_payload=ed["inputs"],
                            original_status=st_o,
                            original_body=od,
                            reconstructed_status=st_o,
                            reconstructed_body=od,
                            mismatch_reason="history_baseline",
                        )
                    )
            match = _synthesize_rule_from_counterexamples(merged_cxs)
            if match is not None:
                from core.domain.behavior import IRRule

                any_repaired = True
                spec, name = match
                ir.rules = [r for r in ir.rules if r.target_endpoint != ep_key]
                ir.rules.append(
                    IRRule(
                        name=name,
                        category="business_logic",
                        description=f"Repaired from {len(ep_cxs)} differential counterexample(s)",
                        predicate_expr=spec.expression or f"{spec.rule_kind}({spec.params})",
                        target_endpoint=ep_key,
                        epistemic_status=EpistemicStatus.INFERRED,
                        confidence_basis=f"repaired_on_{len(ep_cxs)}_counterexamples",
                        evidence_refs=[c.counterexample_id for c in ep_cxs],
                    )
                )
        if not any_repaired:
            max_rep = ScopePolicy.model_validate(
                state.get("scope_policy") or {}
            ).max_repair_iterations
            repairs = max(repairs, max_rep)
        disc = DiscoveryResult.model_validate(
            state.get("discovery_result")
            or {"target_url": state["target_url"], "strategy": "priority"}
        )
        net_report = NetworkIntelligenceReport.model_validate(state.get("network_report") or {})
        artifacts = self._default_exporter().reconstruct_and_export(
            ir=ir, discovery=disc, network_report=net_report
        )
        return {
            **cp,
            "repair_iterations": repairs,
            "behavioral_ir": ir.model_dump(mode="json"),
            "generated_artifacts": artifacts,
        }

    async def _node_artifact_export(self, state: ReverseXGraphState) -> dict[str, Any]:
        cp = await self._checkpoint(state, "artifact_export")
        ir = BehavioralIR.model_validate(state["behavioral_ir"])
        if self._export_hook is not None:
            bundle = await self._export_hook(ir, state.get("generated_artifacts", {}))
        else:
            existing = dict(state.get("generated_artifacts") or {})
            arch = existing.get("archive_path")
            if arch and Path(str(arch)).exists():
                bundle = existing
            else:
                disc = DiscoveryResult.model_validate(
                    state.get("discovery_result")
                    or {"target_url": state["target_url"], "strategy": "priority"}
                )
                net_report = NetworkIntelligenceReport.model_validate(
                    state.get("network_report") or {}
                )
                bundle = self._default_exporter().reconstruct_and_export(
                    ir=ir, discovery=disc, network_report=net_report
                )
        app_graph = build_application_relationship_graph(
            target_url=state["target_url"],
            discovery=DiscoveryResult.model_validate(
                state.get("discovery_result")
                or {"target_url": state["target_url"], "strategy": "priority"}
            ),
            actions=[ActionRecord.model_validate(a) for a in state.get("action_records", [])],
            network_report=NetworkIntelligenceReport.model_validate(
                state.get("network_report") or {}
            ),
            behavioral_ir=ir,
        )
        final_status = (
            JobStatus.NEEDS_REVIEW.value
            if state.get("requires_human_review")
            else JobStatus.COMPLETED.value
        )
        return {
            **cp,
            "job_status": final_status,
            "export_bundle": bundle,
            "application_graph": app_graph.model_dump(mode="json"),
        }

    # --- Conditional Routers ---

    @staticmethod
    def _route_after_scope(state: ReverseXGraphState) -> Literal["valid", "invalid"]:
        return (
            "invalid"
            if state.get("job_status") in {JobStatus.FAILED.value, JobStatus.CANCELLED.value}
            else "valid"
        )

    @staticmethod
    def _route_after_policy(
        state: ReverseXGraphState,
    ) -> Literal["approved", "needs_review", "skip_to_model", "skip_to_refine"]:
        if state.get("requires_human_review"):
            return "needs_review"
        phase = state.get("learning_phase", "exploration")
        if phase == "exploration":
            return "approved" if state.get("pending_action") is not None else "skip_to_model"
        return "approved" if state.get("selected_experiment") is not None else "skip_to_refine"

    @staticmethod
    def _route_after_evidence(
        state: ReverseXGraphState,
    ) -> Literal["continue_discovery", "build_model", "refine_hypothesis"]:
        phase = state.get("learning_phase", "exploration")
        if phase != "exploration":
            return "refine_hypothesis"
        policy = ScopePolicy.model_validate(state.get("scope_policy") or {})
        if (
            state.get("planned_actions")
            and int(state.get("actions_executed", 0)) < policy.max_actions
        ):
            return "continue_discovery"
        return "build_model"

    @staticmethod
    def _route_after_experiment_selection(
        state: ReverseXGraphState,
    ) -> Literal["run_probe", "synthesize"]:
        return "run_probe" if state.get("selected_experiment") is not None else "synthesize"

    @staticmethod
    def _route_after_refinement(
        state: ReverseXGraphState,
    ) -> Literal["regenerate", "next_experiment", "synthesize"]:
        hyps = [Hypothesis.model_validate(h) for h in state.get("hypotheses", [])]
        surviving = [h for h in hyps if h.status != HypothesisStatus.FALSIFIED]
        policy = ScopePolicy.model_validate(state.get("scope_policy") or {})
        if not surviving:
            return (
                "regenerate"
                if int(state.get("experiments_executed", 0)) < policy.max_experiments
                else "synthesize"
            )
        if (
            len(surviving) == 1
            or int(state.get("experiments_executed", 0)) >= policy.max_experiments
        ):
            return "synthesize"
        return "next_experiment"

    @staticmethod
    def _route_after_sandbox(
        state: ReverseXGraphState,
    ) -> Literal["healthy", "repair", "export"]:
        sb = state.get("sandbox_status", {})
        if sb.get("healthy", True):
            return "healthy"
        policy = ScopePolicy.model_validate(state.get("scope_policy") or {})
        if int(state.get("repair_iterations", 0)) < policy.max_repair_iterations:
            return "repair"
        return "export"

    @staticmethod
    def _route_after_verification(
        state: ReverseXGraphState,
    ) -> Literal["counterexample", "export"]:
        cxs = state.get("counterexamples", [])
        policy = ScopePolicy.model_validate(state.get("scope_policy") or {})
        if cxs and int(state.get("repair_iterations", 0)) < policy.max_repair_iterations:
            return "counterexample"
        return "export"
