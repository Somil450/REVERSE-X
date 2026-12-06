"""Unit and property-based tests for the persistent job lifecycle state machine."""

import pytest
from hypothesis import given
from hypothesis import strategies as st

from core.domain.models import JobStatus
from core.exceptions import InvalidStateTransitionError
from core.orchestration.state_machine import (
    ALLOWED_TRANSITIONS,
    TERMINAL_JOB_STATUSES,
    JobStateMachine,
)


def test_happy_path_lifecycle() -> None:
    path = [
        JobStatus.CREATED,
        JobStatus.VALIDATING,
        JobStatus.EXPLORING,
        JobStatus.LEARNING,
        JobStatus.RECONSTRUCTING,
        JobStatus.VERIFYING,
        JobStatus.COMPLETED,
    ]
    for src, dst in zip(path, path[1:], strict=False):
        assert JobStateMachine.can_transition(src, dst)
        JobStateMachine.validate_transition(src, dst)


def test_terminal_states_disallow_outgoing_transitions() -> None:
    for terminal in TERMINAL_JOB_STATUSES:
        for candidate in JobStatus:
            assert not JobStateMachine.can_transition(terminal, candidate)
            with pytest.raises(InvalidStateTransitionError):
                JobStateMachine.validate_transition(terminal, candidate)


@given(
    src=st.sampled_from(list(JobStatus)),
    dst=st.sampled_from(list(JobStatus)),
)
def test_state_machine_matches_transition_table(src: JobStatus, dst: JobStatus) -> None:
    expected = dst in ALLOWED_TRANSITIONS[src]
    assert JobStateMachine.can_transition(src, dst) is expected
