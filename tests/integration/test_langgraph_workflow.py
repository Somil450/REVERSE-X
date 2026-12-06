"""Integration tests for Stage 7 17-node LangGraph workflow, checkpoints, and routing."""

from typing import Any

from core.domain.behavior import BehavioralIR
from core.domain.discovery import ControlKind, DiscoveredControl, PageSnapshot
from core.domain.models import JobStatus, ScopePolicy
from core.evidence.store import EvidenceStore
from core.orchestration.graph import ReverseXGraphState, ReverseXWorkflowRunner


class _ScriptedBrowser:
    def __init__(self, *, include_danger: bool = False) -> None:
        self._include_danger = include_danger
        self._clicked: list[str] = []

    async def start(self) -> None:
        pass

    async def stop(self) -> None:
        pass

    async def navigate(self, url: str, *, timeout_ms: int = 15000) -> PageSnapshot:
        controls = [
            DiscoveredControl(
                control_id="btn_add",
                kind=ControlKind.BUTTON,
                tag="button",
                name="Add Item",
                selector="#add-item",
            )
        ]
        if self._include_danger:
            controls.append(
                DiscoveredControl(
                    control_id="btn_danger",
                    kind=ControlKind.BUTTON,
                    tag="button",
                    name="Delete Account",
                    selector="#delete-acct",
                )
            )
        return PageSnapshot(
            url=url,
            route_path="/",
            title="Test Cart",
            state_hash="state_initial",
            controls=controls,
            text_excerpt="Shopping cart",
        )

    async def snapshot(self) -> PageSnapshot:
        return PageSnapshot(
            url="http://127.0.0.1:9999/",
            route_path="/",
            title="Test Cart",
            state_hash="state_after" if self._clicked else "state_initial",
            controls=[],
            text_excerpt="Updated cart" if self._clicked else "Shopping cart",
        )

    async def click_selector(self, selector: str, *, timeout_ms: int = 5000) -> PageSnapshot:
        self._clicked.append(selector)
        return await self.snapshot()

    async def fill_selector(
        self, selector: str, value: str, *, timeout_ms: int = 5000
    ) -> PageSnapshot:
        return await self.snapshot()

    async def select_option(
        self, selector: str, value: str, *, timeout_ms: int = 5000
    ) -> PageSnapshot:
        return await self.snapshot()

    async def set_checkbox_or_switch(
        self, selector: str, checked: bool, *, timeout_ms: int = 5000
    ) -> PageSnapshot:
        return await self.snapshot()

    async def set_slider(
        self, selector: str, value: float, *, timeout_ms: int = 5000
    ) -> PageSnapshot:
        return await self.snapshot()

    async def check_responsive_layouts(self) -> list:
        return []

    async def evaluate_readonly(self, expression: str) -> Any:
        return None


async def test_langgraph_workflow_executes_with_checkpoints_and_repair_loop() -> None:
    checkpoints: list[tuple[str, int]] = []
    repair_calls = 0

    async def on_cp(node: str, step: int, snap: dict[str, Any]) -> None:
        checkpoints.append((node, step))

    async def verify_hook(_ir: BehavioralIR, _sb: dict[str, Any]) -> dict[str, Any]:
        nonlocal repair_calls
        if repair_calls == 0:
            return {"match_rate": 0.5, "counterexamples": [{"rule_id": "r1", "diff": "mismatch"}]}
        return {"match_rate": 1.0, "counterexamples": []}

    async def repair_hook(
        _ir: BehavioralIR, _cxs: list[dict[str, Any]], artifacts: dict[str, Any]
    ) -> dict[str, Any]:
        nonlocal repair_calls
        repair_calls += 1
        return {**artifacts, "repaired": True}

    store = EvidenceStore()
    runner = ReverseXWorkflowRunner(
        browser_factory=lambda _pol, _net: _ScriptedBrowser(),
        evidence_store=store,
        checkpoint_callback=on_cp,
        verify_hook=verify_hook,
        repair_hook=repair_hook,
    )

    initial: ReverseXGraphState = {
        "job_id": "job_lg_1",
        "project_id": "proj_lg_1",
        "target_url": "http://127.0.0.1:9999/",
        "scope_policy": ScopePolicy(
            allowed_domains=["127.0.0.1"],
            allow_local_benchmark=True,
            max_repair_iterations=3,
        ).model_dump(mode="json"),
        "step_index": 0,
        "execution_trace": [],
    }
    final = await runner.run(initial, thread_id="thread_1")

    assert final["job_status"] == JobStatus.COMPLETED.value
    assert final["repair_iterations"] == 1
    assert final["generated_artifacts"]["repaired"] is True
    trace = final["execution_trace"]
    for required_node in [
        "scope_validation",
        "application_discovery",
        "semantic_analysis",
        "action_planning",
        "policy_validation",
        "browser_execution",
        "evidence_collection",
        "behavioral_model_construction",
        "hypothesis_generation",
        "experiment_selection",
        "code_synthesis",
        "sandbox_execution",
        "differential_verification",
        "counterexample_analysis",
        "code_repair",
        "artifact_export",
    ]:
        assert required_node in trace
    assert len(checkpoints) >= 16
    assert store.count("job_lg_1") >= 2


async def test_langgraph_pauses_for_human_review_on_consequential_action() -> None:
    runner = ReverseXWorkflowRunner(
        browser_factory=lambda _pol, _net: _ScriptedBrowser(include_danger=True)
    )
    initial: ReverseXGraphState = {
        "job_id": "job_lg_review",
        "project_id": "proj_lg_review",
        "target_url": "http://127.0.0.1:9999/",
        "scope_policy": ScopePolicy(
            allowed_domains=["127.0.0.1"],
            allow_local_benchmark=True,
            require_approval_for_destructive=True,
        ).model_dump(mode="json"),
        "step_index": 0,
        "execution_trace": [],
    }
    final = await runner.run(initial, thread_id="thread_review")
    assert final["job_status"] == JobStatus.NEEDS_REVIEW.value
    assert "Delete Account" in final["review_reason"]


async def test_langgraph_rejects_out_of_scope_target_immediately() -> None:
    runner = ReverseXWorkflowRunner()
    initial: ReverseXGraphState = {
        "job_id": "job_lg_bad",
        "project_id": "proj_lg_bad",
        "target_url": "http://169.254.169.254/latest/meta-data/",
        "scope_policy": ScopePolicy(allowed_domains=["example.com"]).model_dump(mode="json"),
        "step_index": 0,
        "execution_trace": [],
    }
    final = await runner.run(initial, thread_id="thread_bad")
    assert final["job_status"] == JobStatus.FAILED.value
    assert final["execution_trace"] == ["scope_validation"]
