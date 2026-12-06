"""Domain models for UI/application discovery and site mapping."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from core.domain.models import new_id, utc_now


class ControlKind(StrEnum):
    """Supported interactive UI control categories."""

    LINK = "link"
    BUTTON = "button"
    SWITCH = "switch"
    SLIDER = "slider"
    TEXT_INPUT = "text_input"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    DROPDOWN = "dropdown"
    DIALOG = "dialog"
    FORM = "form"
    OTHER = "other"


class DiscoveredControl(BaseModel):
    """Interactive UI element extracted from DOM and Accessibility Tree."""

    control_id: str
    kind: ControlKind
    tag: str
    role: str = ""
    name: str = ""
    text: str = ""
    selector: str
    fallback_selectors: list[str] = Field(default_factory=list)
    input_type: str | None = None
    value: str | None = None
    placeholder: str | None = None
    options: list[str] = Field(default_factory=list)
    min_value: float | None = None
    max_value: float | None = None
    step_value: float | None = None
    checked: bool | None = None
    disabled: bool = False
    visible: bool = True
    href: str | None = None
    form_id: str | None = None
    computed_style: dict[str, str] = Field(default_factory=dict)
    attributes: dict[str, str] = Field(default_factory=dict)


class DiscoveredForm(BaseModel):
    """HTML/SPA form grouping controls and submission target."""

    form_id: str
    action: str = ""
    method: str = "GET"
    selector: str
    field_ids: list[str] = Field(default_factory=list)
    submit_control_ids: list[str] = Field(default_factory=list)


class FrameworkIndicator(BaseModel):
    """Evidence-backed technology/framework detection result."""

    name: str
    category: Literal["frontend_framework", "meta_framework", "styling", "state", "runtime"]
    confidence: Literal["high", "medium", "low"]
    score: float = Field(ge=0.0, le=1.0)
    evidence: list[str] = Field(default_factory=list)


class StorageKeyMetadata(BaseModel):
    """Redacted metadata for cookies, localStorage, or sessionStorage."""

    storage_type: Literal["cookie", "local_storage", "session_storage"]
    key: str
    value_redacted: bool = True
    value_preview: str = "[REDACTED]"
    value_length: int = 0
    attributes: dict[str, Any] = Field(default_factory=dict)


class ResponsiveLayoutCheck(BaseModel):
    """Viewport metrics verifying desktop and mobile responsive behavior."""

    viewport_name: Literal["desktop", "mobile"]
    width: int
    height: int
    scroll_width: int
    has_horizontal_overflow: bool
    visible_controls_count: int


class PageSnapshot(BaseModel):
    """Complete observable snapshot of a discovered application state/page."""

    snapshot_id: str = Field(default_factory=lambda: new_id("snap"))
    url: str
    route_path: str
    title: str = ""
    state_hash: str
    dom_depth: int = 0
    dom_node_count: int = 0
    accessibility_summary: list[dict[str, Any]] = Field(default_factory=list)
    controls: list[DiscoveredControl] = Field(default_factory=list)
    forms: list[DiscoveredForm] = Field(default_factory=list)
    dialogs_open: list[str] = Field(default_factory=list)
    scripts: list[str] = Field(default_factory=list)
    stylesheets: list[str] = Field(default_factory=list)
    technologies: list[FrameworkIndicator] = Field(default_factory=list)
    storage_metadata: list[StorageKeyMetadata] = Field(default_factory=list)
    responsive_checks: list[ResponsiveLayoutCheck] = Field(default_factory=list)
    text_excerpt: str = ""
    captured_at: datetime = Field(default_factory=utc_now)


class AppGraphEdge(BaseModel):
    """Directed transition between two discovered application state hashes."""

    source_hash: str
    target_hash: str
    source_url: str
    target_url: str
    edge_kind: Literal["navigation_link", "client_route", "ui_action"]
    trigger_selector: str | None = None
    trigger_label: str = ""


class DiscoveryConfig(BaseModel):
    """Configuration controlling autonomous application discovery."""

    strategy: Literal["bfs", "dfs", "priority"] = "priority"
    max_depth: int = Field(default=3, ge=0, le=10)
    max_pages: int = Field(default=25, ge=1, le=500)
    max_actions: int = Field(default=60, ge=1, le=2000)
    check_responsive: bool = True
    explore_interactive_transitions: bool = True


class DiscoveryResult(BaseModel):
    """Structured graph and inventory output from a discovery run."""

    target_url: str
    strategy: str
    pages: list[PageSnapshot] = Field(default_factory=list)
    edges: list[AppGraphEdge] = Field(default_factory=list)
    unique_state_hashes: list[str] = Field(default_factory=list)
    technologies: list[FrameworkIndicator] = Field(default_factory=list)
    dependency_metrics: dict[str, Any] = Field(default_factory=dict)
    skipped_out_of_scope: list[str] = Field(default_factory=list)
    pages_visited: int = 0
    actions_attempted: int = 0
