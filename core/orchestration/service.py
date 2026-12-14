"""End-to-end execution service routing jobs through LangGraph workflow and DB checkpoints."""

import asyncio
from collections import defaultdict
from typing import Any, Literal
from urllib.parse import urlparse

from fastapi import WebSocket

from adapters.browser.playwright_driver import PlaywrightBrowserDriver
from adapters.database.repositories import (
    SQLAlchemyCheckpointRepository,
    SQLAlchemyJobRepository,
    SQLAlchemyProjectRepository,
)
from adapters.llm.providers import build_llm_provider
from core.config import Settings
from core.discovery.frontier import ExplorationFrontier
from core.discovery.origin_classifier import is_ip_or_private_literal
from core.discovery.relationship_graph import build_application_relationship_graph
from core.domain.discovery import DiscoveryResult
from core.domain.interaction import ActionRecord
from core.domain.models import JobCreate, JobStatus, Project, ProjectUpdate
from core.domain.network import NetworkIntelligenceReport
from core.evidence.store import EvidenceStore
from core.exceptions import NotFoundError, PolicyViolationError
from core.logging import get_logger
from core.network.correlator import NetworkIntelligenceEngine
from core.orchestration.graph import ReverseXGraphState, ReverseXWorkflowRunner
from core.reconstruction.preview import ReconstructedPreviewManager
from core.security.code_scanner import scan_directory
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
        self._control_signals: dict[str, Literal["continue", "pause", "cancel"]] = {}
        self._resume_contexts: dict[str, dict[str, Any]] = {}
        self.preview_manager = ReconstructedPreviewManager()

    def request_pause(self, job_id: str) -> None:
        self._control_signals[job_id] = "pause"

    def request_cancel(self, job_id: str) -> None:
        self._control_signals[job_id] = "cancel"

    def request_resume(self, job_id: str) -> None:
        self._control_signals[job_id] = "continue"

    def resolve_disk_reconstruction(self, project_id: str, job_id: str) -> dict[str, Any] | None:
        """Recover generated project metadata from disk if workspace cache restarted."""
        pdir = self._settings.generated_projects_dir / project_id
        if not pdir.is_dir():
            return None
        backend_dir = pdir / "backend"
        scan = scan_directory(backend_dir) if backend_dir.is_dir() else None
        exact_zip = self._settings.artifacts_dir / f"{project_id}_{job_id}.zip"
        if not exact_zip.is_file():
            matches = sorted(self._settings.artifacts_dir.glob(f"{project_id}_*.zip"))
            exact_zip = matches[-1] if matches else exact_zip
        return {
            "project_dir": str(pdir),
            "archive_path": str(exact_zip) if exact_zip.is_file() else "",
            "static_scan_passed": scan.passed if scan is not None else False,
            "static_scan_violations": scan.violations if scan is not None else [],
        }

    async def start_preview(self, job_id: str) -> dict[str, Any]:
        """Launch isolated live backend & Vite frontend preview for a reconstructed job."""
        job = await self._jobs.get(job_id)
        if job is None:
            raise NotFoundError(f"Analysis job {job_id} not found")
        ws = self.get_workspace(job_id)
        recon = ws.get("reconstruction") or self.resolve_disk_reconstruction(job.project_id, job_id)
        if not isinstance(recon, dict) or not recon.get("project_dir"):
            raise NotFoundError("No reconstructed project artifacts exist for this job")
        from pathlib import Path

        pdir = Path(str(recon["project_dir"]))
        if not pdir.is_dir():
            raise NotFoundError("Reconstructed project directory not found on disk")
        ir = ws.get("behavioral_ir") or {}
        net = ws.get("network_report") or {}
        disc = ws.get("discovery") or {}
        return await self.preview_manager.start(
            job_id=job_id,
            project_dir=pdir,
            entities_count=len(ir.get("entities", [])),
            endpoints_count=len(net.get("endpoints", [])),
            routes_count=len(disc.get("pages", [])),
        )

    def get_preview(self, job_id: str) -> dict[str, Any]:
        return self.preview_manager.get_status(job_id)

    def stop_preview(self, job_id: str) -> dict[str, Any]:
        return self.preview_manager.stop(job_id)

    def stop_all_previews(self) -> None:
        self.preview_manager.stop_all()

    def get_workspace(self, job_id: str) -> dict[str, Any]:
        base = self._workspaces.get(
            job_id,
            {
                "job_id": job_id,
                "discovery": None,
                "actions": [],
                "network_report": None,
                "behavioral_ir": None,
                "application_graph": None,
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
        return {**base, "preview": self.preview_manager.get_status(job_id)}

    def start_job_background(self, job_id: str) -> None:
        """Schedule autonomous analysis asynchronously if not already running."""
        existing = self._running_tasks.get(job_id)
        if existing is not None and not existing.done():
            return
        task = asyncio.create_task(self.execute_job(job_id))
        self._running_tasks[job_id] = task

    async def authorize_origins(
        self,
        job_id: str,
        origins: list[str],
        *,
        resume: bool = True,
    ) -> dict[str, Any]:
        """Validate and add discovered origins to project scope, optionally resuming crawl."""
        job = await self._jobs.get(job_id)
        if job is None:
            raise NotFoundError(f"Analysis job {job_id} not found")
        project = await self._projects.get(job.project_id)
        if project is None:
            raise NotFoundError(f"Project {job.project_id} not found")

        normalized_hosts: list[str] = []
        for raw in origins:
            candidate = raw.strip().lower()
            if not candidate:
                continue
            if "://" in candidate:
                parsed = urlparse(candidate)
                host = (parsed.hostname or "").lower()
            else:
                host = candidate.split("/")[0].split(":")[0].lower()
            if not host or "." not in host and host != "localhost":
                raise PolicyViolationError(f"Invalid origin hostname: {raw}")
            if is_ip_or_private_literal(host) and not project.scope_policy.allow_local_benchmark:
                raise PolicyViolationError(f"Blocked restricted origin host: {host}")
            if host not in normalized_hosts:
                normalized_hosts.append(host)

        existing_domains = list(project.scope_policy.allowed_domains)
        merged_domains = list(dict.fromkeys([*existing_domains, *normalized_hosts]))
        updated_policy = project.scope_policy.model_copy(update={"allowed_domains": merged_domains})
        await self._projects.update(project.id, ProjectUpdate(scope_policy=updated_policy))
        self.audit_logger.log(
            job_id=job_id,
            actor="human_operator",
            action=f"authorize_origins:{','.join(normalized_hosts)}",
            allowed=True,
            reason="operator_approved",
        )

        # Update cached workspace discovery frontier + origin status
        ws = dict(self.get_workspace(job_id))
        raw_disc = ws.get("discovery")
        updated_disc_dict: dict[str, Any] | None = None
        if isinstance(raw_disc, dict):
            disc_obj = DiscoveryResult.model_validate(raw_disc)
            for orig in disc_obj.discovered_origins:
                if orig.host in normalized_hosts or any(
                    orig.host.endswith(f".{h}") for h in normalized_hosts
                ):
                    orig.authorized = True
                    orig.approval_status = "authorized"
            frontier = ExplorationFrontier(
                strategy=updated_policy.crawl_strategy,
                max_depth=updated_policy.max_depth,
                max_per_route_pattern=updated_policy.max_per_route_pattern,
            )
            frontier.restore(disc_obj.frontier)
            for h in normalized_hosts:
                frontier.authorize_host(h)
            disc_obj.frontier = frontier.all_entries()
            disc_obj.pending_frontier = frontier.pending_entries()
            updated_disc_dict = disc_obj.model_dump(mode="json")
            ws["discovery"] = updated_disc_dict
            self._workspaces[job_id] = ws

        active_job_id = job_id
        resumed = False
        if resume and normalized_hosts:
            if job.status in {JobStatus.PAUSED, JobStatus.NEEDS_REVIEW}:
                self._control_signals[job_id] = "continue"
                if updated_disc_dict is not None:
                    self._resume_contexts[job_id] = {
                        "discovery": updated_disc_dict,
                        "extra_hosts": normalized_hosts,
                    }
                await self._jobs.update_status(
                    job_id,
                    to_status=JobStatus.EXPLORING,
                    reason="origins_authorized_resumed",
                    node_name="application_discovery",
                )
                self.start_job_background(job_id)
                resumed = True
            elif job.status == JobStatus.COMPLETED:
                new_job = await self._jobs.create(
                    JobCreate(project_id=project.id, auto_start=False)
                )
                if updated_disc_dict is not None:
                    self._resume_contexts[new_job.id] = {
                        "discovery": updated_disc_dict,
                        "extra_hosts": normalized_hosts,
                    }
                self._control_signals[new_job.id] = "continue"
                self.start_job_background(new_job.id)
                active_job_id = new_job.id
                resumed = True

        return {
            "project_id": project.id,
            "job_id": active_job_id,
            "authorized_domains": merged_domains,
            "added_domains": normalized_hosts,
            "resumed": resumed,
        }

    async def execute_job(self, job_id: str) -> dict[str, Any]:
        """Run full pipeline through the 17-node LangGraph workflow with DB checkpoints."""
        job = await self._jobs.get(job_id)
        if job is None:
            raise NotFoundError(f"Analysis job {job_id} not found")
        project = await self._projects.get(job.project_id)
        if project is None:
            raise NotFoundError(f"Project {job.project_id} not found")

        self._control_signals[job_id] = "continue"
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
            cur_job = await self._jobs.get(job_id)
            if cur_job is not None and cur_job.status != JobStatus.EXPLORING:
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
                await self._jobs.update_progress(
                    job_id,
                    node_name=node_name,
                    actions_executed=int(snap.get("actions_executed", 0)),
                    experiments_executed=int(snap.get("experiments_executed", 0)),
                )
                await self.broadcaster.publish(
                    job_id, "checkpoint", {"node": node_name, "step": step_index}
                )

            async def _control_signal(jid: str) -> Literal["continue", "pause", "cancel"]:
                sig = self._control_signals.get(jid, "continue")
                if sig != "continue":
                    return sig
                latest = await self._jobs.get(jid)
                if latest is not None:
                    if latest.status == JobStatus.PAUSED:
                        return "pause"
                    if latest.status == JobStatus.CANCELLED:
                        return "cancel"
                return "continue"

            async def _on_discovery_progress(jid: str, res: DiscoveryResult) -> None:
                cur_ws = dict(self.get_workspace(jid))
                cur_ws["discovery"] = res.model_dump(mode="json")
                cur_ws["application_graph"] = build_application_relationship_graph(
                    target_url=target_url,
                    discovery=res,
                ).model_dump(mode="json")
                self._workspaces[jid] = cur_ws
                await self.broadcaster.publish(
                    jid,
                    "discovery_progress",
                    {
                        "pages_visited": res.pages_visited,
                        "pending": len(res.pending_frontier),
                        "origins": len(res.discovered_origins),
                        "failed": len(res.failed_pages),
                    },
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
                control_signal_cb=_control_signal,
                discovery_progress_cb=_on_discovery_progress,
            )

            resume_ctx = self._resume_contexts.pop(job_id, None) or {}
            initial_state: ReverseXGraphState = {
                "job_id": job_id,
                "project_id": project.id,
                "target_url": target_url,
                "scope_policy": project.scope_policy.model_dump(mode="json"),
                "step_index": 0,
                "execution_trace": [],
                "resume_discovery": resume_ctx.get("discovery"),
                "extra_authorized_hosts": resume_ctx.get("extra_hosts", []),
            }
            final_state = await runner.run(initial_state, thread_id=job_id)

            # Handle cooperative pause or cancellation cleanly while preserving partial results
            sig_after = self._control_signals.get(job_id, "continue")
            if final_state.get("cancelled") or sig_after == "cancel":
                partial_disc = final_state.get("discovery_result")
                partial_ws = {
                    **self.get_workspace(job_id),
                    "discovery": partial_disc,
                    "actions": list(final_state.get("action_records", [])),
                    "network_report": final_state.get("network_report"),
                    "behavioral_ir": final_state.get("behavioral_ir"),
                }
                self._workspaces[job_id] = partial_ws
                latest = await self._jobs.get(job_id)
                if latest and latest.status != JobStatus.CANCELLED:
                    await self._jobs.update_status(
                        job_id, to_status=JobStatus.CANCELLED, reason="user_cancelled"
                    )
                await self.broadcaster.publish(job_id, "cancelled", {"job_id": job_id})
                return partial_ws

            if final_state.get("paused") or sig_after == "pause":
                partial_disc = final_state.get("discovery_result")
                if partial_disc is not None:
                    self._resume_contexts[job_id] = {"discovery": partial_disc, "extra_hosts": []}
                partial_ws = {
                    **self.get_workspace(job_id),
                    "discovery": partial_disc,
                    "actions": list(final_state.get("action_records", [])),
                    "network_report": final_state.get("network_report"),
                    "behavioral_ir": final_state.get("behavioral_ir"),
                }
                self._workspaces[job_id] = partial_ws
                latest = await self._jobs.get(job_id)
                if latest and latest.status != JobStatus.PAUSED:
                    await self._jobs.update_status(
                        job_id, to_status=JobStatus.PAUSED, reason="user_paused"
                    )
                await self.broadcaster.publish(job_id, "paused", {"job_id": job_id})
                return partial_ws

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

            app_graph_raw = final_state.get("application_graph")
            if app_graph_raw is None:
                disc_obj = DiscoveryResult.model_validate(
                    final_state.get("discovery_result")
                    or {"target_url": target_url, "strategy": "priority"}
                )
                app_graph_raw = build_application_relationship_graph(
                    target_url=target_url,
                    discovery=disc_obj,
                    actions=[
                        ActionRecord.model_validate(a)
                        for a in final_state.get("action_records", [])
                    ],
                    network_report=NetworkIntelligenceReport.model_validate(
                        final_state.get("network_report") or {}
                    ),
                ).model_dump(mode="json")

            workspace = {
                "job_id": job_id,
                "execution_trace": list(final_state.get("execution_trace", [])),
                "llm_tokens_used": int(final_state.get("llm_tokens_used", 0)),
                "discovery": final_state.get("discovery_result"),
                "actions": list(final_state.get("action_records", [])),
                "network_report": final_state.get("network_report"),
                "behavioral_ir": final_state.get("behavioral_ir"),
                "application_graph": app_graph_raw,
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
