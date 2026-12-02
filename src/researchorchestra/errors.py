"""Exception types. Every error carries an actionable hint for the CLI."""

from __future__ import annotations


class ROError(Exception):
    """Base error with an optional remediation hint."""

    exit_code = 1

    def __init__(self, message: str, hint: str | None = None, details: dict | None = None):
        super().__init__(message)
        self.message = message
        self.hint = hint
        self.details = details or {}

    def to_dict(self) -> dict:
        return {
            "error": type(self).__name__,
            "message": self.message,
            "hint": self.hint,
            "details": self.details,
        }


class NotAStudyError(ROError):
    pass


class LockTimeoutError(ROError):
    pass


class ValidationFailed(ROError):
    """A mandatory validation failed."""

    exit_code = 2


class PolicyViolation(ROError):
    """An action would violate the configured scientific/resource policy."""

    exit_code = 3


class IncompatibleUpstreamError(ROError):
    """An upstream artifact has a shape this adapter does not support."""

    exit_code = 4


class UpstreamUnavailableError(ROError):
    exit_code = 5
