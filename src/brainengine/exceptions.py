"""Typed exceptions for the BrainEngine Python SDK."""

from __future__ import annotations


class BrainEngineError(RuntimeError):
    """Base exception for all BrainEngine SDK errors."""


class BrainConfigError(BrainEngineError):
    """Raised locally, before any request, when the client is misconfigured.

    Examples: no API key without an explicit ``public=True``, or a public (keyless)
    client asked to touch a scope other than the shared demo sandbox.
    """


class BrainTransportError(BrainEngineError):
    """Raised on network timeouts or connection failures."""


class BrainHTTPError(BrainEngineError):
    """Raised when BrainEngine Cloud returns a non-2xx HTTP status."""

    def __init__(self, status_code: int, detail: str) -> None:
        self.status_code = status_code
        self.detail = detail
        super().__init__(f"BrainEngine HTTP {status_code}: {detail}")


class BrainAuthError(BrainHTTPError):
    """Raised on HTTP 401/403 (missing, invalid, or revoked X-API-Key)."""


class BrainQuotaExceededError(BrainHTTPError):
    """Raised on HTTP 429 when max_scopes or daily_tick_limit is reached."""


class BrainValidationError(BrainHTTPError):
    """Raised on HTTP 422 when request parameters fail validation."""
