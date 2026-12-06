"""Typed immutable evidence schemas for REVERSE-X."""

import hashlib
import json
from datetime import datetime
from enum import StrEnum
from typing import Any

from pydantic import BaseModel, Field

from core.domain.models import EpistemicStatus, new_id, utc_now


class EvidenceKind(StrEnum):
    """Supported typed evidence categories."""

    APPLICATION_STATE = "application_state"
    USER_ACTION = "user_action"
    NETWORK_EVENT = "network_event"
    EXPERIMENT = "experiment"
    EXPERIMENT_OUTCOME = "experiment_outcome"
    BEHAVIORAL_RULE = "behavioral_rule"
    HYPOTHESIS = "hypothesis"
    COUNTEREXAMPLE = "counterexample"
    INFERENCE = "inference"
    GENERATED_CODE_ARTIFACT = "generated_code_artifact"
    VERIFICATION_RESULT = "verification_result"


class EvidenceRecord(BaseModel):
    """Immutable, content-addressed evidence record backing every inference."""

    evidence_id: str = Field(default_factory=lambda: new_id("ev"))
    job_id: str
    kind: EvidenceKind
    epistemic_status: EpistemicStatus
    source_ref: str
    payload_hash: str = ""
    redactions_applied: list[str] = Field(default_factory=list)
    data: dict[str, Any] = Field(default_factory=dict)
    parent_evidence_ids: list[str] = Field(default_factory=list)
    created_at: datetime = Field(default_factory=utc_now)

    def model_post_init(self, __context: Any) -> None:
        if not self.payload_hash:
            canonical = json.dumps(self.data, sort_keys=True, default=str).encode("utf-8")
            self.payload_hash = f"sha256:{hashlib.sha256(canonical).hexdigest()}"
