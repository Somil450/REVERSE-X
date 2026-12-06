"""Typed immutable evidence store with automatic secret redaction and querying."""

from typing import Any

from core.domain.evidence import EvidenceKind, EvidenceRecord
from core.domain.models import EpistemicStatus
from core.security.policy import SecurityPolicyEngine


class EvidenceStore:
    """In-process indexed store for typed EvidenceRecords (backed by DB persistence)."""

    def __init__(self) -> None:
        self._records: list[EvidenceRecord] = []
        self._by_id: dict[str, EvidenceRecord] = {}

    def record(
        self,
        *,
        job_id: str,
        kind: EvidenceKind,
        epistemic_status: EpistemicStatus,
        source_ref: str,
        data: dict[str, Any],
        parent_evidence_ids: list[str] | None = None,
    ) -> EvidenceRecord:
        """Redact sensitive values, compute content hash, and persist an EvidenceRecord."""
        clean_data, redactions = SecurityPolicyEngine.redact_mapping(data)
        ev = EvidenceRecord(
            job_id=job_id,
            kind=kind,
            epistemic_status=epistemic_status,
            source_ref=source_ref,
            redactions_applied=redactions,
            data=clean_data,
            parent_evidence_ids=list(parent_evidence_ids or []),
        )
        self._records.append(ev)
        self._by_id[ev.evidence_id] = ev
        return ev

    def get(self, evidence_id: str) -> EvidenceRecord | None:
        return self._by_id.get(evidence_id)

    def list_by_job(
        self,
        job_id: str,
        *,
        kind: EvidenceKind | None = None,
        epistemic_status: EpistemicStatus | None = None,
    ) -> list[EvidenceRecord]:
        out = [r for r in self._records if r.job_id == job_id]
        if kind is not None:
            out = [r for r in out if r.kind == kind]
        if epistemic_status is not None:
            out = [r for r in out if r.epistemic_status == epistemic_status]
        return out

    def count(self, job_id: str | None = None) -> int:
        if job_id is None:
            return len(self._records)
        return sum(1 for r in self._records if r.job_id == job_id)
