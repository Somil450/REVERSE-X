"""Domain models for autonomous browser interaction and reproducible action traces."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from core.domain.models import new_id, utc_now


class ActionType(StrEnum):
    """Permitted UI interaction primitives."""

    NAVIGATE = "navigate"
    CLICK = "click"
    FILL = "fill"
    SELECT = "select"
    TOGGLE_SWITCH = "toggle_switch"
    SET_CHECKBOX = "set_checkbox"
    SET_SLIDER = "set_slider"
    SUBMIT_FORM = "submit_form"


class ActionCommand(BaseModel):
    """Command-pattern representation of a single planned UI interaction."""

    action_id: str = Field(default_factory=lambda: new_id("act"))
    action_type: ActionType
    control_id: str = ""
    selector: str
    fallback_selectors: list[str] = Field(default_factory=list)
    label: str = ""
    input_value: str | float | bool | None = None
    form_fields: list[dict[str, Any]] = Field(default_factory=list)
    page_url: str | None = None


class StateSummary(BaseModel):
    """Compact observable state snapshot before or after an action."""

    url: str
    route_path: str
    state_hash: str
    title: str = ""
    dialogs_open: list[str] = Field(default_factory=list)
    control_count: int = 0
    text_excerpt: str = ""


class ObservableDiff(BaseModel):
    """Observable changes caused by executing an interaction."""

    url_changed: bool = False
    route_changed: bool = False
    state_hash_changed: bool = False
    dialogs_opened: list[str] = Field(default_factory=list)
    dialogs_closed: list[str] = Field(default_factory=list)
    control_count_delta: int = 0
    text_changed: bool = False


class ActionRecord(BaseModel):
    """Immutable trace record for a single attempted UI interaction."""

    action_id: str
    element_identifier: str
    action_type: ActionType
    input_value: Any = None
    initial_state: StateSummary
    resulting_state: StateSummary | None = None
    timestamp: datetime = Field(default_factory=utc_now)
    duration_ms: float = 0.0
    related_network_events: list[str] = Field(default_factory=list)
    observable_changes: ObservableDiff = Field(default_factory=ObservableDiff)
    execution_outcome: Literal["succeeded", "blocked_by_policy", "failed"] = "succeeded"
    error_message: str | None = None
    selector_resolution_basis: Literal["deterministic", "fallback_selector", "llm_assisted"] = (
        "deterministic"
    )
    evidence_refs: list[str] = Field(default_factory=list)


class WorkflowTrace(BaseModel):
    """Reproducible sequence of actions executed across a workflow."""

    trace_id: str = Field(default_factory=lambda: new_id("wtr"))
    start_url: str
    actions: list[ActionRecord] = Field(default_factory=list)
    completed_workflows: list[str] = Field(default_factory=list)
    unique_states_observed: list[str] = Field(default_factory=list)
