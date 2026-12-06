"""Persistent analysis job lifecycle state machine."""

from core.domain.models import JobStatus
from core.exceptions import InvalidStateTransitionError

ALLOWED_TRANSITIONS: dict[JobStatus, set[JobStatus]] = {
    JobStatus.CREATED: {
        JobStatus.VALIDATING,
        JobStatus.CANCELLED,
    },
    JobStatus.VALIDATING: {
        JobStatus.EXPLORING,
        JobStatus.NEEDS_REVIEW,
        JobStatus.FAILED,
        JobStatus.CANCELLED,
    },
    JobStatus.EXPLORING: {
        JobStatus.LEARNING,
        JobStatus.PAUSED,
        JobStatus.NEEDS_REVIEW,
        JobStatus.FAILED,
        JobStatus.CANCELLED,
    },
    JobStatus.LEARNING: {
        JobStatus.RECONSTRUCTING,
        JobStatus.EXPLORING,
        JobStatus.PAUSED,
        JobStatus.NEEDS_REVIEW,
        JobStatus.FAILED,
        JobStatus.CANCELLED,
    },
    JobStatus.RECONSTRUCTING: {
        JobStatus.VERIFYING,
        JobStatus.PAUSED,
        JobStatus.NEEDS_REVIEW,
        JobStatus.FAILED,
        JobStatus.CANCELLED,
    },
    JobStatus.VERIFYING: {
        JobStatus.COMPLETED,
        JobStatus.LEARNING,
        JobStatus.RECONSTRUCTING,
        JobStatus.PAUSED,
        JobStatus.NEEDS_REVIEW,
        JobStatus.FAILED,
        JobStatus.CANCELLED,
    },
    JobStatus.PAUSED: {
        JobStatus.VALIDATING,
        JobStatus.EXPLORING,
        JobStatus.LEARNING,
        JobStatus.RECONSTRUCTING,
        JobStatus.VERIFYING,
        JobStatus.CANCELLED,
    },
    JobStatus.NEEDS_REVIEW: {
        JobStatus.EXPLORING,
        JobStatus.LEARNING,
        JobStatus.RECONSTRUCTING,
        JobStatus.VERIFYING,
        JobStatus.COMPLETED,
        JobStatus.CANCELLED,
    },
    JobStatus.COMPLETED: set(),
    JobStatus.FAILED: set(),
    JobStatus.CANCELLED: set(),
}

TERMINAL_JOB_STATUSES: set[JobStatus] = {
    JobStatus.COMPLETED,
    JobStatus.FAILED,
    JobStatus.CANCELLED,
}


class JobStateMachine:
    """Validates and enforces legal analysis job transitions."""

    @staticmethod
    def can_transition(from_status: JobStatus, to_status: JobStatus) -> bool:
        return to_status in ALLOWED_TRANSITIONS.get(from_status, set())

    @staticmethod
    def validate_transition(from_status: JobStatus, to_status: JobStatus) -> None:
        if not JobStateMachine.can_transition(from_status, to_status):
            raise InvalidStateTransitionError(
                f"Illegal job transition from {from_status.value} to {to_status.value}",
                details={
                    "from_status": from_status.value,
                    "to_status": to_status.value,
                    "allowed": sorted(s.value for s in ALLOWED_TRANSITIONS.get(from_status, set())),
                },
            )
