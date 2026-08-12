# SPDX-License-Identifier: GPL-3.0-only
# Copyright (C) 2026 Nithees Narendra S
# Part of CyberForge. See the LICENSE file for the full license text.

"""Application error hierarchy and RFC 9457 Problem Details serialisation.

Every failure that leaves the API does so as ``application/problem+json`` with a
stable machine-readable ``code``. See ADR-0021.

    {
      "type":     "https://cyberforge.local/problems/lab-not-found",
      "title":    "Resource not found",
      "status":   404,
      "detail":   "Lab 'a1b2...' does not exist",
      "instance": "/api/v1/labs/a1b2...",
      "code":     "not_found",
      "errors":   [ ... ]        # only for validation failures
    }
"""

from __future__ import annotations

from typing import Any

PROBLEM_BASE_URI = "https://cyberforge.local/problems"
PROBLEM_CONTENT_TYPE = "application/problem+json"


class AppError(Exception):
    """Base class for every deliberately raised application error.

    Subclasses set :attr:`status_code`, :attr:`code` and :attr:`title`. Anything
    that is *not* an ``AppError`` reaching the handler is treated as an
    unexpected fault: it is logged with a traceback and reported as a generic
    500 with no internal detail leaked.
    """

    status_code: int = 500
    code: str = "internal_error"
    title: str = "Internal server error"

    def __init__(
        self,
        detail: str | None = None,
        *,
        code: str | None = None,
        status_code: int | None = None,
        title: str | None = None,
        extra: dict[str, Any] | None = None,
        headers: dict[str, str] | None = None,
    ) -> None:
        self.detail = detail or self.title
        if code is not None:
            self.code = code
        if status_code is not None:
            self.status_code = status_code
        if title is not None:
            self.title = title
        self.extra = extra or {}
        self.headers = headers or {}
        super().__init__(self.detail)

    def to_problem(self, instance: str | None = None) -> dict[str, Any]:
        problem: dict[str, Any] = {
            "type": f"{PROBLEM_BASE_URI}/{self.code.replace('_', '-')}",
            "title": self.title,
            "status": self.status_code,
            "detail": self.detail,
            "code": self.code,
        }
        if instance:
            problem["instance"] = instance
        problem.update(self.extra)
        return problem


# --------------------------------------------------------------------------- 4xx


class BadRequestError(AppError):
    status_code = 400
    code = "bad_request"
    title = "Bad request"


class ValidationError(AppError):
    status_code = 422
    code = "validation_error"
    title = "Request validation failed"

    def __init__(
        self,
        detail: str = "Request validation failed",
        *,
        errors: list[dict[str, Any]] | None = None,
    ) -> None:
        super().__init__(detail, extra={"errors": errors or []})


class AuthenticationError(AppError):
    status_code = 401
    code = "unauthenticated"
    title = "Authentication required"

    def __init__(
        self, detail: str = "Authentication credentials were not provided or are invalid"
    ) -> None:
        super().__init__(detail, headers={"WWW-Authenticate": "Bearer"})


class InvalidCredentialsError(AuthenticationError):
    code = "invalid_credentials"
    title = "Invalid credentials"

    def __init__(self, detail: str = "Incorrect username or password") -> None:
        super().__init__(detail)


class TokenExpiredError(AuthenticationError):
    code = "token_expired"
    title = "Token expired"

    def __init__(self, detail: str = "The provided token has expired") -> None:
        super().__init__(detail)


class TokenInvalidError(AuthenticationError):
    code = "token_invalid"
    title = "Token invalid"

    def __init__(self, detail: str = "The provided token could not be validated") -> None:
        super().__init__(detail)


class MfaRequiredError(AuthenticationError):
    """The password was correct but a second factor is still outstanding.

    Distinct from ``InvalidCredentialsError`` on purpose: the client must be
    able to tell "wrong password, try again" from "right password, now send a
    code", and only the second should prompt for an authenticator.
    """

    code = "mfa_required"
    title = "Second factor required"

    def __init__(
        self, detail: str = "This account requires a second factor. Supply 'mfa_code'."
    ) -> None:
        super().__init__(detail)


class MfaInvalidError(AuthenticationError):
    code = "mfa_invalid"
    title = "Second factor rejected"

    def __init__(self, detail: str = "That authentication code is not valid") -> None:
        super().__init__(detail)


class PermissionDeniedError(AppError):
    status_code = 403
    code = "permission_denied"
    title = "Permission denied"

    def __init__(
        self,
        detail: str = "You do not have permission to perform this action",
        *,
        required: str | None = None,
    ) -> None:
        super().__init__(detail, extra={"required_permission": required} if required else None)


class InactiveUserError(AppError):
    status_code = 403
    code = "inactive_user"
    title = "Account inactive"

    def __init__(self, detail: str = "This account is disabled") -> None:
        super().__init__(detail)


class CSRFError(AppError):
    status_code = 403
    code = "csrf_failed"
    title = "CSRF validation failed"

    def __init__(self, detail: str = "Missing or invalid CSRF token") -> None:
        super().__init__(detail)


class NotFoundError(AppError):
    status_code = 404
    code = "not_found"
    title = "Resource not found"

    def __init__(self, resource: str = "Resource", identifier: Any = None) -> None:
        detail = (
            f"{resource} '{identifier}' does not exist"
            if identifier is not None
            else f"{resource} does not exist"
        )
        super().__init__(detail, extra={"resource": resource})


class ConflictError(AppError):
    status_code = 409
    code = "conflict"
    title = "Conflict"


class AlreadyExistsError(ConflictError):
    code = "already_exists"
    title = "Resource already exists"

    def __init__(
        self, resource: str = "Resource", field: str | None = None, value: Any = None
    ) -> None:
        detail = f"{resource} already exists"
        if field:
            detail = f"{resource} with {field} '{value}' already exists"
        super().__init__(detail, extra={"resource": resource, "field": field})


class InvalidStateTransitionError(ConflictError):
    """Raised when a lifecycle action is illegal for the current state (ADR-0012)."""

    code = "invalid_state_transition"
    title = "Invalid state transition"

    def __init__(self, *, current: str, action: str, allowed: list[str]) -> None:
        super().__init__(
            f"Cannot '{action}' while in state '{current}'",
            extra={
                "current_state": current,
                "attempted_action": action,
                "allowed_actions": allowed,
            },
        )


class RateLimitedError(AppError):
    status_code = 429
    code = "rate_limited"
    title = "Too many requests"

    def __init__(self, detail: str = "Rate limit exceeded", *, retry_after: int = 60) -> None:
        super().__init__(
            detail,
            extra={"retry_after_seconds": retry_after},
            headers={"Retry-After": str(retry_after)},
        )


class PayloadTooLargeError(AppError):
    status_code = 413
    code = "payload_too_large"
    title = "Payload too large"


# --------------------------------------------------------------------------- 5xx


class ServiceUnavailableError(AppError):
    status_code = 503
    code = "service_unavailable"
    title = "Service unavailable"


class DockerUnavailableError(ServiceUnavailableError):
    code = "docker_unavailable"
    title = "Docker engine unavailable"

    def __init__(
        self,
        detail: str = (
            "The Docker engine is not reachable. "
            "Check that Docker is running and the socket is mounted."
        ),
    ) -> None:
        super().__init__(detail)


class StorageUnavailableError(ServiceUnavailableError):
    code = "storage_unavailable"
    title = "Object storage unavailable"


class DockerOperationError(AppError):
    status_code = 502
    code = "docker_operation_failed"
    title = "Docker operation failed"


class NotImplementedYetError(AppError):
    """A deliberately scaffolded capability that is documented but not built yet.

    Used instead of silently returning fake data, so the contract is honest.
    """

    status_code = 501
    code = "not_implemented"
    title = "Not implemented"

    def __init__(self, feature: str, *, planned_for: str = "a future release") -> None:
        super().__init__(
            f"'{feature}' is not implemented yet; it is planned for {planned_for}.",
            extra={"feature": feature, "planned_for": planned_for},
        )


class PluginError(AppError):
    status_code = 400
    code = "plugin_error"
    title = "Plugin error"


class AIDisabledError(AppError):
    """AI is intentionally unimplemented in v1 (ADR-0018)."""

    status_code = 503
    code = "ai_disabled"
    title = "AI features are not available"

    def __init__(self, detail: str = "AI features are not implemented in this release") -> None:
        super().__init__(detail)
