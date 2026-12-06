"""Structured domain and application exceptions for REVERSE-X."""

from typing import Any


class ReverseXError(Exception):
    """Base exception for all REVERSE-X domain and platform errors."""

    status_code: int = 500
    error_code: str = "internal_error"

    def __init__(self, message: str, *, details: dict[str, Any] | None = None) -> None:
        super().__init__(message)
        self.message = message
        self.details = details or {}


class NotFoundError(ReverseXError):
    """Raised when a requested resource does not exist."""

    status_code = 404
    error_code = "not_found"


class ValidationError(ReverseXError):
    """Raised when input or domain invariants fail validation."""

    status_code = 422
    error_code = "validation_error"


class PolicyViolationError(ReverseXError):
    """Raised when an operation violates security or scope policy."""

    status_code = 403
    error_code = "policy_violation"


class InvalidStateTransitionError(ReverseXError):
    """Raised when a job transition violates the lifecycle state machine."""

    status_code = 409
    error_code = "invalid_state_transition"


class BudgetExhaustedError(ReverseXError):
    """Raised when a job exceeds configured action, experiment, or token budgets."""

    status_code = 429
    error_code = "budget_exhausted"
