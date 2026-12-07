"""Domain models for browser-visible network capture, correlation, and API intelligence."""

from datetime import datetime
from typing import Any, Literal

from pydantic import BaseModel, Field

from core.domain.models import EpistemicStatus, new_id, utc_now


class NetworkEvent(BaseModel):
    """Redacted HTTP request/response pair observed via Playwright/CDP."""

    event_id: str = Field(default_factory=lambda: new_id("net"))
    method: str
    url: str
    path: str
    normalized_path: str
    status_code: int = 0
    resource_type: str = "fetch"
    content_type: str = ""
    request_headers: dict[str, Any] = Field(default_factory=dict)
    response_headers: dict[str, Any] = Field(default_factory=dict)
    request_body: Any = None
    response_body: Any = None
    redactions_applied: list[str] = Field(default_factory=list)
    latency_ms: float = 0.0
    is_graphql: bool = False
    graphql_operation: str | None = None
    timestamp: datetime = Field(default_factory=utc_now)


class WebSocketMessageRecord(BaseModel):
    """Observed WebSocket frame metadata with redacted secrets."""

    message_id: str = Field(default_factory=lambda: new_id("ws"))
    url: str
    direction: Literal["sent", "received"]
    payload: Any = None
    timestamp: datetime = Field(default_factory=utc_now)


class APIEndpoint(BaseModel):
    """Observed or inferred API operation inventory entry."""

    endpoint_id: str = Field(default_factory=lambda: new_id("ep"))
    method: str
    path_template: str
    base_url: str | None = None
    query_params: dict[str, list[str]] = Field(default_factory=dict)
    epistemic_status: EpistemicStatus = EpistemicStatus.OBSERVED
    observed_count: int = 0
    status_codes: list[int] = Field(default_factory=list)
    request_schema: dict[str, Any] = Field(default_factory=dict)
    response_schemas: dict[str, dict[str, Any]] = Field(default_factory=dict)
    graphql_operations: list[str] = Field(default_factory=list)
    correlated_action_labels: list[str] = Field(default_factory=list)
    evidence_event_ids: list[str] = Field(default_factory=list)


class APIDependencyEdge(BaseModel):
    """Producer-consumer or state-dependent relationship between API endpoints."""

    source_endpoint: str
    target_endpoint: str
    relationship: Literal["produces_identifier", "state_precondition", "action_sequence"]
    shared_field: str | None = None
    epistemic_status: EpistemicStatus = EpistemicStatus.INFERRED
    evidence_refs: list[str] = Field(default_factory=list)


class ActionNetworkCorrelation(BaseModel):
    """Links an executed UI action to the network calls it triggered."""

    action_id: str
    action_type: str
    element_identifier: str
    input_value: Any = None
    network_event_ids: list[str] = Field(default_factory=list)
    endpoint_signatures: list[str] = Field(default_factory=list)
    state_changed: bool = False


class NetworkIntelligenceReport(BaseModel):
    """Complete API inventory, dependency graph, correlations, and draft OpenAPI spec."""

    events: list[NetworkEvent] = Field(default_factory=list)
    websocket_messages: list[WebSocketMessageRecord] = Field(default_factory=list)
    endpoints: list[APIEndpoint] = Field(default_factory=list)
    dependencies: list[APIDependencyEdge] = Field(default_factory=list)
    correlations: list[ActionNetworkCorrelation] = Field(default_factory=list)
    draft_openapi: dict[str, Any] = Field(default_factory=dict)
