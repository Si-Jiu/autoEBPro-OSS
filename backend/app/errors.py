"""Structured application error codes and exception type."""

from enum import Enum


class ErrorCode(str, Enum):
    INVALID_CREDENTIALS = "INVALID_CREDENTIALS"
    TURNSTILE_FAILED = "TURNSTILE_FAILED"
    BROWSER_LOGIN_ERROR = "BROWSER_LOGIN_ERROR"
    RATE_LIMITED = "RATE_LIMITED"
    DUPLICATE_LOGIN = "DUPLICATE_LOGIN"
    SESSION_EXPIRED = "SESSION_EXPIRED"
    SYSTEM_MAINTENANCE = "SYSTEM_MAINTENANCE"
    UPSTREAM_ERROR = "UPSTREAM_ERROR"
    LESSON_LOCKED = "LESSON_LOCKED"
    VALIDATION_ERROR = "VALIDATION_ERROR"
    TASK_CONFLICT = "TASK_CONFLICT"
    NOT_FOUND = "NOT_FOUND"
    HOSTING_DISABLED = "HOSTING_DISABLED"
    HOSTING_CONFLICT = "HOSTING_CONFLICT"
    HOSTING_NOT_FOUND = "HOSTING_NOT_FOUND"
    HOSTING_REAUTH_REQUIRED = "HOSTING_REAUTH_REQUIRED"


class WisemanError(Exception):
    """Domain error with explicit HTTP status, code, and retryability."""

    def __init__(
        self,
        code: ErrorCode,
        message: str,
        http_status: int = 400,
        retryable: bool = False,
        upstream_code: str | None = None,
        upstream_path: str | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.http_status = http_status
        self.retryable = retryable
        self.upstream_code = upstream_code
        self.upstream_path = upstream_path
