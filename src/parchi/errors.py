"""Shared exception hierarchy.

Domain errors carry an explicit code so API handlers and the orchestrator can
fail closed and report a stable reason instead of swallowing failures.
"""

from __future__ import annotations


class ParchiError(Exception):
    """Base class for application errors."""

    code: str = "parchi_error"

    def __init__(self, message: str, *, code: str | None = None) -> None:
        super().__init__(message)
        if code:
            self.code = code
        self.message = message


class ConfigError(ParchiError):
    code = "config_error"


class ValidationError(ParchiError):
    code = "validation_error"


class AuthorizationError(ParchiError):
    code = "authorization_error"


class NotFoundError(ParchiError):
    code = "not_found"


class ConflictError(ParchiError):
    code = "conflict"


class ApprovalRequiredError(ParchiError):
    code = "approval_required"


class StaleApprovalError(ParchiError):
    code = "stale_approval"


class ReplayTokenError(ParchiError):
    code = "replay_token_error"


class ProviderError(ParchiError):
    code = "provider_error"


class ProviderUnavailableError(ProviderError):
    code = "provider_unavailable"


class ProviderTimeoutError(ProviderError):
    code = "provider_timeout"


class ProviderRateLimitError(ProviderError):
    code = "provider_rate_limit"


class ProviderAuthError(ProviderError):
    code = "provider_auth_error"


class ProviderInvalidOutputError(ProviderError):
    code = "provider_invalid_output"


class UploadValidationError(ParchiError):
    code = "upload_validation_error"
