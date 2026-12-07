"""HMAC-SHA256 verification for BrainEngine proactive outreach webhooks (`X-Brain-Signature`)."""

from __future__ import annotations

import hashlib
import hmac


def sign_webhook_payload(secret: str, raw_body: bytes | str, *, prefix: bool = True) -> str:
    """Computes HMAC-SHA256 signature for testing or outbound webhook simulation."""
    if not secret:
        raise ValueError("Webhook secret must not be empty.")
    body_bytes = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
    digest = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
    return f"sha256={digest}" if prefix else digest


def verify_webhook_signature(
    secret: str,
    raw_body: bytes | str,
    signature_header: str | None,
) -> bool:
    """Constant-time verification of the `X-Brain-Signature` header.

    Accepts both `sha256=<hex>` and bare `<hex>` formats; rejects empty inputs safely.
    """
    if not secret or not signature_header:
        return False
    cleaned = signature_header.strip()
    if cleaned.lower().startswith("sha256="):
        cleaned = cleaned[7:].strip()
    if len(cleaned) != 64:
        return False
    body_bytes = raw_body.encode("utf-8") if isinstance(raw_body, str) else raw_body
    expected = hmac.new(secret.encode("utf-8"), body_bytes, hashlib.sha256).hexdigest()
    return hmac.compare_digest(cleaned.lower(), expected.lower())
