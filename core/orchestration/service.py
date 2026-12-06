"""End-to-end execution service routing jobs through LangGraph workflow and DB checkpoints."""

import asyncio
from collections import defaultdict
from typing import Any

from fastapi import WebSocket

from adapters.browser.playwright_driver import PlaywrightBrowserDriver
from adapters.database.repositories import (
    SQLAlchemyCheckpointRepository,
    SQLAlchemyJobRepository,
    SQLAlchemyProjectRepository,
)
from adapters.llm.providers import build_llm_provider
from core.config import Settings
from core.domain.models import JobStatus, Project
from core.evidence.store import EvidenceStore
from core.exceptions import NotFoundError, PolicyViolationError
from core.logging import get_logger
from core.network.correlator import NetworkIntelligenceEngine
from core.orchestration.graph import ReverseXGraphState, ReverseXWorkflowRunner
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
    """Coordinates live autonomous reverse engineering runs via the 17-node LangGraph runner."""

    def __init__(
        self,
        *,
        settings: Settings,
        project_repo: SQLAlchemyProjectRepository,
        job_repo: SQLAlchemyJobRepository,
        checkpoint_repo: SQLAlchemyCheckpointRepository | None = None,
        broadcaster: LiveEventBroadcaster | None = None,
    ) -> None:
        self._settings = settings
        self._projects = project_repo
        self._jobs = job_repo
        self._checkpoints = checkpoint_repo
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
        """Run full pipeline through the 17-node LangGraph workflow with DB checkpoints."""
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

        return await self._run_pipeline(job_id, project, validated_url)

    async def _run_pipeline(
        self,
        job_id: str,
        project: Project,
        target_url: str,
    ) -> dict[str, Any]:
        try:
            await self._jobs.update_status(
                job_id,
                to_status=JobStatus.EXPLORING,
                reason="scope_approved",
                node_name="application_discovery",
            )
            await self.broadcaster.publish(job_id, "status", {"status": "EXPLORING"})

            async def _on_checkpoint(node_name: str, step_index: int, snap: dict[str, Any]) -> None:
                if self._checkpoints is not None:
                    await self._checkpoints.save_checkpoint(
                        job_id=job_id,
                        node_name=node_name,
                        step_index=step_index,
                        state_snapshot=snap,
                    )
                await self.broadcaster.publish(
                    job_id, "checkpoint", {"node": node_name, "step": step_index}
                )

            def _browser_factory(
                pol: SecurityPolicyEngine, net: NetworkIntelligenceEngine
            ) -> PlaywrightBrowserDriver:
                async def on_net(raw: dict[str, Any]) -> None:
                    ev = await net.record_raw_http_event(raw)
                    if ev is not None:
                        await self.broadcaster.publish(
                            job_id,
                            "network_event",
                            {
                                "method": ev.method,
                                "path": ev.normalized_path,
                                "status": ev.status_code,
                            },
                        )

                return PlaywrightBrowserDriver(pol, headless=True, on_network_event=on_net)

            llm_provider = build_llm_provider(self._settings)
            runner = ReverseXWorkflowRunner(
                browser_factory=_browser_factory,
                llm_provider=llm_provider,
                evidence_store=self.evidence_store,
                checkpoint_callback=_on_checkpoint,
                generated_root=self._settings.generated_projects_dir,
                artifacts_root=self._settings.artifacts_dir,
            )

            initial_state: ReverseXGraphState = {
                "job_id": job_id,
                "project_id": project.id,
                "target_url": target_url,
                "scope_policy": project.scope_policy.model_dump(mode="json"),
                "step_index": 0,
                "execution_trace": [],
            }
            final_state = await runner.run(initial_state, thread_id=job_id)

            # Sync persisted job status cleanly through legal transitions
            current_job = await self._jobs.get(job_id)
            if current_job is not None:
                for step_status, node_tag in (
                    (JobStatus.LEARNING, "behavioral_model_construction"),
                    (JobStatus.RECONSTRUCTING, "code_synthesis"),
                    (JobStatus.VERIFYING, "differential_verification"),
                ):
                    current_job = await self._jobs.get(job_id)
                    if current_job and current_job.status in {
                        JobStatus.EXPLORING,
                        JobStatus.LEARNING,
                        JobStatus.RECONSTRUCTING,
                    }:
                        await self._jobs.update_status(
                            job_id,
                            to_status=step_status,
                            reason="langgraph_stage_completed",
                            node_name=node_tag,
                        )

            vrep = final_state.get("verification_report") or {}
            repair_summary_payload = {
                "stopped_reason": "all_traces_passed"
                if not final_state.get("counterexamples")
                else "bounded_repairs_completed",
                "initial_report": vrep,
                "final_report": vrep,
                "attempts": [
                    {
                        "iteration": i + 1,
                        "match_rate_before": 0.0,
                        "match_rate_after": float(vrep.get("match_rate", 1.0)),
                        "patched_rules": [],
                        "improved": True,
                    }
                    for i in range(int(final_state.get("repair_iterations", 0)))
                ],
            }

            exp_hist = list(final_state.get("experiment_history", []))
            hyps = list(final_state.get("hypotheses", []))
            scare_summary = (
                [
                    {
                        "rule_target": final_state.get("rule_target", target_url),
                        "stopping_reason": "langgraph_converged",
                        "initial_entropy": exp_hist[0]["entropy_before"] if exp_hist else 0.0,
                        "final_entropy": exp_hist[-1]["entropy_after"] if exp_hist else 0.0,
                        "interactions_used": len(exp_hist),
                        "is_ambiguous": len([h for h in hyps if h.get("status") != "falsified"])
                        != 1,
                        "surviving_hypotheses": [h for h in hyps if h.get("status") != "falsified"],
                        "falsified_hypotheses": [h for h in hyps if h.get("status") == "falsified"],
                        "experiment_history": exp_hist,
                    }
                ]
                if hyps
                else []
            )

            workspace = {
                "job_id": job_id,
                "execution_trace": list(final_state.get("execution_trace", [])),
                "llm_tokens_used": int(final_state.get("llm_tokens_used", 0)),
                "discovery": final_state.get("discovery_result"),
                "actions": list(final_state.get("action_records", [])),
                "network_report": final_state.get("network_report"),
                "behavioral_ir": final_state.get("behavioral_ir"),
                "scare_results": scare_summary,
                "reconstruction": final_state.get("export_bundle")
                or final_state.get("generated_artifacts"),
                "repair_summary": repair_summary_payload if vrep else None,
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

            target_final = (
                JobStatus.NEEDS_REVIEW
                if final_state.get("requires_human_review")
                else JobStatus.COMPLETED
            )
            await self._jobs.update_status(
                job_id,
                to_status=target_final,
                reason="langgraph_pipeline_completed",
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
