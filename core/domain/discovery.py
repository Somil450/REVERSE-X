"""Domain models for UI/application discovery and site mapping."""

from datetime import datetime
from enum import StrEnum
from typing import Any, Literal

from pydantic import BaseModel, Field

from core.domain.models import new_id, utc_now


class ControlKind(StrEnum):
    """Supported interactive UI control categories."""

    LINK = "link"
    MENU_ITEM = "menu_item"
    TAB = "tab"
    BUTTON = "button"
    SWITCH = "switch"
    SLIDER = "slider"
    SEARCH = "search"
    TEXT_INPUT = "text_input"
    CHECKBOX = "checkbox"
    RADIO = "radio"
    DROPDOWN = "dropdown"
    DIALOG = "dialog"
    FORM = "form"
    OTHER = "other"


OriginCategory = Literal[
    "internal_service",
    "related_website",
    "external_dependency",
    "cdn",
    "analytics_service",
    "unknown_origin",
]

FailureCategory = Literal[
    "out_of_scope",
    "http_error",
    "timeout",
    "broken_link",
    "redirect_blocked",
    "redirect_loop",
    "service_unavailable",
    "auth_required",
    "unsupported_component",
    "network_error",
    "rate_limited",
]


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
    final_url: str | None = None
    redirected_from: str | None = None
    http_status: int | None = None
    route_path: str
    title: str = ""
    state_hash: str
    dom_structure_hash: str = ""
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
    theme_tokens: dict[str, str] = Field(default_factory=dict)
    sections: list[dict[str, Any]] = Field(default_factory=list)
    structured_payloads: list[dict[str, Any]] = Field(default_factory=list)
    text_excerpt: str = ""
    captured_html: str = ""
    captured_css: str = ""
    stylesheet_links: list[str] = Field(default_factory=list)
    captured_at: datetime = Field(default_factory=utc_now)


class DiscoveredOrigin(BaseModel):
    """Observed domain, subdomain, CDN, or backend API origin linked to the target."""

    origin: str
    host: str
    sample_urls: list[str] = Field(default_factory=list)
    source_pages: list[str] = Field(default_factory=list)
    relationship: str = "frontend_link"
    category: OriginCategory = "unknown_origin"
    authorized: bool = False
    approval_status: Literal["authorized", "pending_approval", "rejected", "blocked_policy"] = (
        "pending_approval"
    )
    request_count: int = 0


class FrontierEntry(BaseModel):
    """Persistent exploration queue item for recursive discovery."""

    url: str
    canonical_url: str
    route_pattern: str = "/"
    depth: int = 0
    priority: int = 5
    source_url: str = ""
    discovery_kind: str = "link"
    status: Literal[
        "pending",
        "visited",
        "failed",
        "skipped_duplicate",
        "skipped_pattern_cap",
        "pending_origin_approval",
        "blocked_policy",
    ] = "pending"


class PageFailureRecord(BaseModel):
    """Structured non-fatal failure recorded during resilient exploration."""

    url: str
    source_url: str = ""
    category: FailureCategory = "network_error"
    status_code: int | None = None
    message: str = ""
    retryable: bool = False
    occurred_at: datetime = Field(default_factory=utc_now)


class ExplorationTelemetry(BaseModel):
    """Measured runtime statistics from an autonomous exploration run."""

    mode: Literal["quick_scan", "deep_scan", "maximum_coverage"] = "deep_scan"
    strategy: Literal["bfs", "dfs", "priority"] = "priority"
    discovered_urls_count: int = 0
    pages_explored_count: int = 0
    pending_queue_count: int = 0
    failed_pages_count: int = 0
    max_depth_reached: int = 0
    unique_states_count: int = 0
    unique_route_patterns_count: int = 0
    interactive_elements_count: int = 0
    actions_executed_count: int = 0
    requests_count: int = 0
    elapsed_seconds: float = 0.0
    memory_mb: float = 0.0
    worker_concurrency: int = 1
    experiment_cost: float = 0.0
    stop_reason: str = "completed"


class ApplicationGraphNode(BaseModel):
    """Typed node in the unified REVERSE-X application relationship graph."""

    node_id: str
    node_type: Literal[
        "domain",
        "subdomain",
        "page",
        "route",
        "ui_component",
        "user_action",
        "api_endpoint",
        "request_schema",
        "response_schema",
        "app_state",
        "state_transition",
        "business_rule",
        "db_entity",
        "external_dependency",
    ]
    label: str
    epistemic_status: Literal["observed", "inferred", "unresolved"] = "observed"
    evidence_refs: list[str] = Field(default_factory=list)
    metadata: dict[str, Any] = Field(default_factory=dict)


class ApplicationGraphEdge(BaseModel):
    """Directed relationship edge in the unified application relationship graph."""

    edge_id: str
    source_id: str
    target_id: str
    relationship: str
    epistemic_status: Literal["observed", "inferred", "unresolved"] = "observed"
    evidence_refs: list[str] = Field(default_factory=list)


class ApplicationRelationshipGraph(BaseModel):
    """Unified multi-layer application knowledge graph backed by evidence."""

    target_url: str
    nodes: list[ApplicationGraphNode] = Field(default_factory=list)
    edges: list[ApplicationGraphEdge] = Field(default_factory=list)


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

    mode: Literal["quick_scan", "deep_scan", "maximum_coverage"] = "deep_scan"
    strategy: Literal["bfs", "dfs", "priority"] = "priority"
    max_depth: int = Field(default=5, ge=0, le=25)
    max_pages: int = Field(default=50, ge=1, le=5000)
    max_actions: int = Field(default=150, ge=1, le=20000)
    max_requests: int = Field(default=1500, ge=1, le=50000)
    max_duration_sec: int = Field(default=300, ge=5, le=7200)
    max_memory_mb: int = Field(default=2048, ge=128, le=16384)
    worker_concurrency: int = Field(default=2, ge=1, le=16)
    max_scroll_steps: int = Field(default=3, ge=0, le=20)
    max_per_route_pattern: int = Field(default=8, ge=1, le=1000)
    enable_sitemap: bool = True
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
    frontier: list[FrontierEntry] = Field(default_factory=list)
    pending_frontier: list[FrontierEntry] = Field(default_factory=list)
    discovered_origins: list[DiscoveredOrigin] = Field(default_factory=list)
    failed_pages: list[PageFailureRecord] = Field(default_factory=list)
    route_patterns: dict[str, int] = Field(default_factory=dict)
    inferred_endpoints: list[dict[str, Any]] = Field(default_factory=list)
    telemetry: ExplorationTelemetry | None = None
