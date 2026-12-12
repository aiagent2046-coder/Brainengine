"""Official Python SDK for BrainEngine Cloud & Synaptic Neuro Studio (`https://brain.drydock.co`)."""

from .choices import rank_choices
from .client import (
    DEFAULT_BASE_URL,
    INTENTION_STATUSES,
    INTEREST_ACTIONS,
    REACTIONS,
    SANDBOX_SCOPE,
    AsyncBrainEngine,
    BrainEngine,
)
from .exceptions import (
    BrainAuthError,
    BrainConfigError,
    BrainEngineError,
    BrainHTTPError,
    BrainQuotaExceededError,
    BrainTransportError,
    BrainValidationError,
)
from .gateway import GatewayError, NpcGateway
from .jcs import jcs_canonicalize, jcs_sha256
from .npc import (
    DEFAULT_GABA_VETO_THRESHOLD,
    ENTERPRISE_SLOW_MODE_ALIASES,
    adapt_domain_terms,
    is_trade_or_upsell_vetoed,
    sanitize_npc_line,
)
from .webhooks import sign_webhook_payload, verify_webhook_signature

from ._version import __version__

__all__ = [
    "__version__",
    "DEFAULT_BASE_URL",
    "SANDBOX_SCOPE",
    "REACTIONS",
    "INTEREST_ACTIONS",
    "INTENTION_STATUSES",
    "BrainEngine",
    "AsyncBrainEngine",
    "BrainEngineError",
    "BrainConfigError",
    "BrainTransportError",
    "BrainHTTPError",
    "BrainAuthError",
    "BrainQuotaExceededError",
    "BrainValidationError",
    "NpcGateway",
    "GatewayError",
    "jcs_canonicalize",
    "jcs_sha256",
    "rank_choices",
    "sanitize_npc_line",
    "is_trade_or_upsell_vetoed",
    "DEFAULT_GABA_VETO_THRESHOLD",
    "adapt_domain_terms",
    "ENTERPRISE_SLOW_MODE_ALIASES",
    "sign_webhook_payload",
    "verify_webhook_signature",
]
