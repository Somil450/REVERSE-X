"""End-to-end execution service connecting discovery, SCARE, synthesis, repair, and WS."""

import asyncio
from collections import defaultdict
from pathlib import Path
from typing import Any

import httpx
from fastapi import WebSocket

from adapters.browser.playwright_driver import PlaywrightBrowserDriver
from adapters.database.repositories import SQLAlchemyJobRepository, SQLAlchemyProjectRepository
from adapters.llm.providers import build_llm_provider
from core.behavior.inference_engine import BehavioralInferenceEngine
from core.browser.interaction_engine import InteractionEngine
from core.config import Settings
from core.discovery.crawler import DiscoveryEngine
from core.domain.behavior import BehavioralIR
from core.domain.discovery import DiscoveryConfig, DiscoveryResult
from core.domain.evidence import EvidenceKind
from core.domain.models import EpistemicStatus, JobStatus, Project
from core.domain.network import NetworkIntelligenceReport
from core.domain.scare import CandidateExperiment, SCAREConfig, SCAREResult
from core.domain.verification import DifferentialTrace, RepairSummary, TraceStep
from core.evidence.store import EvidenceStore
from core.exceptions import NotFoundError, PolicyViolationError
from core.hypotheses.generator import HypothesisGenerator
from core.learning.scare_engine import SCAREEngine
from core.logging import get_logger
from core.network.correlator import NetworkIntelligenceEngine
from core.reconstruction.exporter import ArtifactExporter
from core.repair.repair_engine import BoundedRepairEngine
from core.security.guardrails import SecurityAuditLogger
from core.security.policy import SecurityPolicyEngine

logger = get_logger(__name__)


class LiveEventBroadcaster:
    """Observer-pattern WebSocket hub streaming real job progress to dashboard clients."""

    def __init__(self) -> None:
        self._subscribers: dict[str, set[WebSocket]] = defaultdict(set)

    async def connect(self, job_id: str, websocket: WebSocket) -> None:
        await websocket.accept()
        self._subscribers[job_id].add(websocket)

    def disconnect(self, job_id: str, websocket: WebSocket) -> None:
        self._subscribers[job_id].discard(websocket)

    async def publish(self, job_id: str, event_type: str, payload: dict[str, Any]) -> None:
        dead: list[WebSocket] = []
        message = {"event": event_type, "job_id": job_id, "payload": payload}
        for ws in list(self._subscribers.get(job_id, set())):
            try:
                await ws.send_json(message)
            except Exception:
                dead.append(ws)
        for ws in dead:
            self._subscribers[job_id].discard(ws)


class AnalysisExecutionService:
    """Coordinates live autonomous reverse engineering runs and stores workspace artifacts."""

    def __init__(
        self,
        *,
        settings: Settings,
        project_repo: SQLAlchemyProjectRepository,
        job_repo: SQLAlchemyJobRepository,
        broadcaster: LiveEventBroadcaster | None = None,
    ) -> None:
        self._settings = settings
        self._projects = project_repo
        self._jobs = job_repo
        self.broadcaster = broadcaster or LiveEventBroadcaster()
        self.evidence_store = EvidenceStore()
        self.audit_logger = SecurityAuditLogger()
        self._workspaces: dict[str, dict[str, Any]] = {}
        self._running_tasks: dict[str, asyncio.Task[dict[str, Any]]] = {}

    def get_workspace(self, job_id: str) -> dict[str, Any]:
        return self._workspaces.get(
            job_id,
            {
                "job_id": job_id,
                "discovery": None,
                "actions": [],
                "network_report": None,
                "behavioral_ir": None,
                "scare_results": [],
                "reconstruction": None,
                "repair_summary": None,
                "evidence": [
                    r.model_dump(mode="json") for r in self.evidence_store.list_by_job(job_id)
                ],
                "audit_logs": [
                    {
                        "timestamp": e.timestamp.isoformat(),
                        "actor": e.actor,
                        "action": e.action,
                        "allowed": e.allowed,
                        "reason": e.reason,
                    }
                    for e in self.audit_logger.list_entries(job_id)
                ],
            },
        )

    def start_job_background(self, job_id: str) -> None:
        """Schedule autonomous analysis asynchronously if not already running."""
        existing = self._running_tasks.get(job_id)
        if existing is not None and not existing.done():
            return
        task = asyncio.create_task(self.execute_job(job_id))
        self._running_tasks[job_id] = task

    async def execute_job(self, job_id: str) -> dict[str, Any]:
        """Run full pipeline: validate -> explore -> learn -> reconstruct -> verify -> export."""
        job = await self._jobs.get(job_id)
        if job is None:
            raise NotFoundError(f"Analysis job {job_id} not found")
        project = await self._projects.get(job.project_id)
        if project is None:
            raise NotFoundError(f"Project {job.project_id} not found")

        if job.status == JobStatus.CREATED:
            job = await self._jobs.update_status(
                job_id,
                to_status=JobStatus.VALIDATING,
                reason="execution_started",
                node_name="scope_validation",
            )
        await self.broadcaster.publish(job_id, "status", {"status": job.status.value})

        policy = SecurityPolicyEngine(project.scope_policy)
        try:
            validated_url = policy.validate_url(project.target_url)
            self.audit_logger.log(
                job_id=job_id,
                actor="policy_engine",
                action=f"validate_url:{validated_url}",
                allowed=True,
                reason="within_scope",
            )
        except PolicyViolationError as exc:
            self.audit_logger.log(
                job_id=job_id,
                actor="policy_engine",
                action=f"validate_url:{project.target_url}",
                allowed=False,
                reason=exc.message,
            )
            await self._jobs.update_status(
                job_id,
                to_status=JobStatus.FAILED,
                reason="policy_rejected",
                error_message=exc.message,
            )
            await self.broadcaster.publish(job_id, "failed", {"error": exc.message})
            return self.get_workspace(job_id)

        return await self._run_pipeline(job_id, project, validated_url, policy)

    async def _run_pipeline(
        self,
        job_id: str,
        project: Project,
        target_url: str,
        policy: SecurityPolicyEngine,
    ) -> dict[str, Any]:
        net_engine = NetworkIntelligenceEngine(policy)

        async def on_net(raw: dict[str, Any]) -> None:
            ev = await net_engine.record_raw_http_event(raw)
            if ev is not None:
                await self.broadcaster.publish(
                    job_id,
                    "network_event",
                    {"method": ev.method, "path": ev.normalized_path, "status": ev.status_code},
                )

        try:
            await self._jobs.update_status(
                job_id,
                to_status=JobStatus.EXPLORING,
                reason="scope_approved",
                node_name="application_discovery",
            )
            await self.broadcaster.publish(job_id, "status", {"status": "EXPLORING"})

            driver = PlaywrightBrowserDriver(policy, headless=True, on_network_event=on_net)
            await driver.start()
            try:
                discovery = DiscoveryEngine(
                    driver,
                    policy,
                    DiscoveryConfig(
                        max_pages=min(project.scope_policy.max_pages, 10),
                        max_actions=min(project.scope_policy.max_actions, 25),
                    ),
                )
                disc_res: DiscoveryResult = await discovery.discover(target_url)

                interactor = InteractionEngine(
                    driver,
                    policy,
                    llm_provider=build_llm_provider(self._settings),
                    network_event_counter=net_engine.event_count,
                    network_event_slice=net_engine.event_ids_since,
                )
                trace = await interactor.run_autonomous_session(
                    target_url,
                    max_steps=min(project.scope_policy.max_actions, 15),
                )
            finally:
                await driver.stop()

            net_report: NetworkIntelligenceReport = net_engine.analyze(
                title=project.name,
                target_url=target_url,
                action_records=trace.actions,
            )

            await self._jobs.update_status(
                job_id,
                to_status=JobStatus.LEARNING,
                reason="discovery_complete",
                node_name="behavioral_model_construction",
            )
            await self.broadcaster.publish(job_id, "status", {"status": "LEARNING"})

            inference = BehavioralInferenceEngine(self.evidence_store)
            ir: BehavioralIR = inference.build_ir(
                project_id=project.id,
                job_id=job_id,
                target_url=target_url,
                actions=trace.actions,
                network_report=net_report,
            )

            # Run SCARE hypothesis refinement over discovered POST/PUT endpoints
            scare_results: list[SCAREResult] = []
            hyp_gen = HypothesisGenerator(build_llm_provider(self._settings))
            scare = SCAREEngine(
                policy,
                self.evidence_store,
                SCAREConfig(max_experiments=min(project.scope_policy.max_experiments, 8)),
            )
            for ep in net_report.endpoints:
                if ep.method != "POST":
                    continue
                sig = f"{ep.method} {ep.path_template}"
                hyps = await hyp_gen.generate_for_domain(
                    rule_target=sig,
                    domain_hint=f"{project.name} {ep.path_template}",
                    observations=[],
                )
                if len(hyps) < 2:
                    continue
                cands = [
                    CandidateExperiment(
                        target_endpoint_or_control=sig,
                        method="POST",
                        inputs={"subtotal": v, "qty": max(1, int(v // 10))},
                    )
                    for v in (20, 60, 120)
                ]

                async def _live_probe(
                    exp: CandidateExperiment,
                    ep_path: str = ep.path_template,
                ) -> tuple[dict[str, Any], int]:
                    probe_url = f"{target_url.rstrip('/')}{ep_path}"
                    policy.validate_url(probe_url)
                    policy.validate_http_method(exp.method)
                    async with httpx.AsyncClient(timeout=5.0) as client:
                        resp = await client.request(exp.method, probe_url, json=exp.inputs)
                        try:
                            body: Any = resp.json()
                        except ValueError:
                            body = {"text": resp.text}
                        return (
                            body if isinstance(body, dict) else {"data": body}
                        ), resp.status_code

                scare_res = await scare.run_scare(
                    job_id=job_id,
                    rule_target=sig,
                    hypotheses=hyps,
                    initial_candidates=cands,
                    execute_probe=_live_probe,
                    behavioral_ir=ir,
                )
                scare_results.append(scare_res)

            await self._jobs.update_status(
                job_id,
                to_status=JobStatus.RECONSTRUCTING,
                reason="learning_converged",
                node_name="code_synthesis",
            )
            await self.broadcaster.publish(job_id, "status", {"status": "RECONSTRUCTING"})

            exporter = ArtifactExporter(
                generated_root=self._settings.generated_projects_dir,
                artifacts_root=self._settings.artifacts_dir,
            )
            recon_bundle = exporter.reconstruct_and_export(
                ir=ir, discovery=disc_res, network_report=net_report
            )

            await self._jobs.update_status(
                job_id,
                to_status=JobStatus.VERIFYING,
                reason="build_succeeded",
                node_name="differential_verification",
            )
            await self.broadcaster.publish(job_id, "status", {"status": "VERIFYING"})

            backend_dir = Path(recon_bundle["project_dir"]) / "backend"
            diff_traces = self._build_traces_from_network(net_report)
            repair_summary: RepairSummary | None = None
            if diff_traces:
                repair_engine = BoundedRepairEngine(
                    max_iterations=min(project.scope_policy.max_repair_iterations, 2)
                )
                repair_summary = await repair_engine.verify_and_repair(
                    original_url=target_url,
                    backend_dir=backend_dir,
                    ir=ir,
                    network_report=net_report,
                    traces=diff_traces,
                )
                # Re-export updated IR + code after any repair
                recon_bundle = exporter.reconstruct_and_export(
                    ir=ir, discovery=disc_res, network_report=net_report
                )
                self.evidence_store.record(
                    job_id=job_id,
                    kind=EvidenceKind.VERIFICATION_RESULT,
                    epistemic_status=EpistemicStatus.OBSERVED,
                    source_ref="verifier://differential",
                    data=repair_summary.model_dump(mode="json"),
                )

            workspace = {
                "job_id": job_id,
                "discovery": disc_res.model_dump(mode="json"),
                "actions": [a.model_dump(mode="json") for a in trace.actions],
                "network_report": net_report.model_dump(mode="json"),
                "behavioral_ir": ir.model_dump(mode="json"),
                "scare_results": [s.model_dump(mode="json") for s in scare_results],
                "reconstruction": recon_bundle,
                "repair_summary": repair_summary.model_dump(mode="json")
                if repair_summary
                else None,
                "evidence": [
                    r.model_dump(mode="json") for r in self.evidence_store.list_by_job(job_id)
                ],
                "audit_logs": [
                    {
                        "timestamp": e.timestamp.isoformat(),
                        "actor": e.actor,
                        "action": e.action,
                        "allowed": e.allowed,
                        "reason": e.reason,
                    }
                    for e in self.audit_logger.list_entries(job_id)
                ],
            }
            self._workspaces[job_id] = workspace

            await self._jobs.update_status(
                job_id,
                to_status=JobStatus.COMPLETED,
                reason="pipeline_completed",
                node_name="artifact_export",
            )
            await self.broadcaster.publish(job_id, "completed", {"job_id": job_id})
            return workspace

        except Exception as exc:
            logger.exception("job_execution_failed", job_id=job_id, error=str(exc))
            current = await self._jobs.get(job_id)
            if current and current.status not in {
                JobStatus.COMPLETED,
                JobStatus.FAILED,
                JobStatus.CANCELLED,
            }:
                await self._jobs.update_status(
                    job_id,
                    to_status=JobStatus.FAILED,
                    reason="execution_exception",
                    error_message=str(exc),
                )
            await self.broadcaster.publish(job_id, "failed", {"error": str(exc)})
            return self.get_workspace(job_id)

    @staticmethod
    def _build_traces_from_network(
        net_report: NetworkIntelligenceReport,
    ) -> list[DifferentialTrace]:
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
        if not steps:
            return []
        return [DifferentialTrace(name="observed_api_regression", steps=steps[:12])]
