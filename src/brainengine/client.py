"""Sync (`BrainEngine`) and Async (`AsyncBrainEngine`) HTTP clients for BrainEngine Cloud."""

from __future__ import annotations

import asyncio
import os
import time
import uuid
from typing import Any
from urllib.parse import quote

import httpx

from .exceptions import (
    BrainAuthError,
    BrainHTTPError,
    BrainQuotaExceededError,
    BrainTransportError,
    BrainValidationError,
)

DEFAULT_BASE_URL = "https://brain.drydock.co"
SANDBOX_SCOPE = "demo:sandbox"
_RETRYABLE_STATUS_CODES = frozenset({502, 503, 504})


def _extract_error_detail(resp: httpx.Response) -> str:
    try:
        data = resp.json()
        if isinstance(data, dict) and "detail" in data:
            return str(data["detail"])
    except Exception:
        pass
    return resp.text[:300] or f"HTTP {resp.status_code}"


def _raise_for_response(resp: httpx.Response) -> dict[str, Any]:
    if 200 <= resp.status_code < 300:
        try:
            parsed = resp.json()
            return parsed if isinstance(parsed, dict) else {"data": parsed}
        except ValueError as exc:
            raise BrainHTTPError(resp.status_code, f"Malformed JSON response: {exc}") from exc

    detail = _extract_error_detail(resp)
    if resp.status_code in (401, 403):
        raise BrainAuthError(resp.status_code, detail)
    if resp.status_code == 429:
        raise BrainQuotaExceededError(429, detail)
    if resp.status_code == 422:
        raise BrainValidationError(422, detail)
    raise BrainHTTPError(resp.status_code, detail)


def _encode_scope_path(scope_id: str) -> str:
    cleaned = scope_id.strip()
    if not cleaned:
        raise BrainValidationError(422, "scope_id must not be empty.")
    return quote(cleaned, safe=":$_-.")


def _build_ingest_payload(
    scope_id: str,
    user_input: str,
    *,
    event_id: str | None = None,
    reaction: str | None = None,
    intensity: float | None = None,
    detected_location: str | None = None,
    detected_timezone: str | None = None,
    environment_cue: str | None = None,
) -> dict[str, Any]:
    sc = scope_id.strip()
    txt = user_input.strip()
    if not sc or not txt:
        raise BrainValidationError(422, "scope_id and user_input must not be empty.")
    ev = (event_id or "").strip() or f"evt_{uuid.uuid4().hex[:20]}"
    payload: dict[str, Any] = {
        "scope_id": sc,
        "event_id": ev,
        "user_input": txt,
    }
    if reaction is not None:
        payload["reaction"] = reaction
    if intensity is not None:
        payload["intensity"] = float(intensity)
    if detected_location is not None:
        payload["detected_location"] = detected_location
    if detected_timezone is not None:
        payload["detected_timezone"] = detected_timezone
    if environment_cue is not None:
        payload["environment_cue"] = environment_cue
    return payload


class BrainEngine:
    """Synchronous client for BrainEngine Cloud (`https://brain.drydock.co`)."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float = 20.0,
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        resolved_key = (api_key if api_key is not None else os.getenv("BRAINENGINE_API_KEY", "")).strip()
        resolved_url = (base_url or os.getenv("BRAINENGINE_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.base_url = resolved_url
        self.max_retries = max(0, int(max_retries))
        headers: dict[str, str] = {
            "User-Agent": "brainengine-sdk-python/0.2.1",
            "Accept": "application/json",
        }
        if resolved_key:
            headers["X-API-Key"] = resolved_key
        self._client = httpx.Client(
            base_url=self.base_url,
            headers=headers,
            timeout=timeout,
            transport=transport,
        )

    def close(self) -> None:
        self._client.close()

    def __enter__(self) -> BrainEngine:
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        idempotent: bool = True,
    ) -> dict[str, Any]:
        attempts = (self.max_retries + 1) if idempotent else 1
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                resp = self._client.request(method, path, json=json_body)
                if resp.status_code in _RETRYABLE_STATUS_CODES and attempt + 1 < attempts:
                    time.sleep(0.25 * (2**attempt))
                    continue
                return _raise_for_response(resp)
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    time.sleep(0.25 * (2**attempt))
                    continue
                raise BrainTransportError(f"BrainEngine transport error on {method} {path}: {exc}") from exc
        raise BrainTransportError(f"BrainEngine request failed: {last_exc}")

    def health(self) -> dict[str, Any]:
        return self._request("GET", "/healthz")

    def usage(self) -> dict[str, Any]:
        """Returns live scope & daily tick quota usage for the authenticated `be_live_...` key."""
        return self._request("GET", "/v1/tenant/usage")

    def profile(self) -> dict[str, Any]:
        return self._request("GET", "/v1/profile")

    def ingest(
        self,
        scope_id: str,
        user_input: str,
        *,
        event_id: str | None = None,
        reaction: str | None = None,
        intensity: float | None = None,
        detected_location: str | None = None,
        detected_timezone: str | None = None,
        environment_cue: str | None = None,
    ) -> dict[str, Any]:
        """Ingests a user message/event into an isolated scope (`event_id` is idempotent)."""
        payload = _build_ingest_payload(
            scope_id,
            user_input,
            event_id=event_id,
            reaction=reaction,
            intensity=intensity,
            detected_location=detected_location,
            detected_timezone=detected_timezone,
            environment_cue=environment_cue,
        )
        return self._request("POST", "/v1/ingest", json_body=payload, idempotent=True)

    def state(self, scope_id: str) -> dict[str, Any]:
        """Fetches 7 fast affective axes, 12 slow organism modes, world context, and intentions."""
        return self._request("GET", f"/v1/state/{_encode_scope_path(scope_id)}")

    def heartbeat(self, scope_id: str, *, commit_proactive_send: bool = True) -> dict[str, Any]:
        """Evaluates biological silence/cooldown policy and decides whether to reach out proactively."""
        return self._request(
            "POST",
            f"/v1/heartbeat/{_encode_scope_path(scope_id)}",
            json_body={"commit_proactive_send": bool(commit_proactive_send)},
            idempotent=False,
        )

    def sleep(self, scope_id: str) -> dict[str, Any]:
        """Runs REM memory consolidation and Hebbian plasticity for `scope_id`."""
        return self._request("POST", f"/v1/sleep/{_encode_scope_path(scope_id)}", json_body={}, idempotent=False)

    def live_connectome(self, scope_id: str = SANDBOX_SCOPE) -> dict[str, Any]:
        """Fetches Zero-PII 9-neuron connectome, 5 neurotransmitters, and SHA-256 Drydock chain."""
        prefix = "/v1/neuro/live" if "X-API-Key" in self._client.headers else "/neuro-studio/api/live"
        return self._request("GET", f"{prefix}/{_encode_scope_path(scope_id)}")

    def sandbox_pulse(
        self,
        *,
        scope_id: str = SANDBOX_SCOPE,
        action: str = "pulse",
        stimuli: dict[str, float] | None = None,
        reward_signal: float = 0.8,
    ) -> dict[str, Any]:
        """Fires a synaptic pulse, sleep consolidation, or circuit reset in Neuro Studio."""
        return self._request(
            "POST",
            "/v1/neuro/sandbox-pulse" if "X-API-Key" in self._client.headers else "/neuro-studio/api/sandbox-pulse",
            json_body={
                "scope_id": scope_id,
                "action": action,
                "stimuli": stimuli or {},
                "reward_signal": float(reward_signal),
            },
            idempotent=False,
        )

    def sandbox_bus(
        self,
        *,
        scope_id: str = SANDBOX_SCOPE,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Executes the deterministic 5-hop SubAgentBus chain and records SHA-256 receipts."""
        body: dict[str, Any] = {"scope_id": scope_id}
        if extra:
            body.update(extra)
        return self._request(
            "POST",
            "/v1/neuro/sandbox-bus" if "X-API-Key" in self._client.headers else "/neuro-studio/api/sandbox-bus",
            json_body=body,
            idempotent=False,
        )

    def drydock_eval(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Evaluates Wilson 95% CI, Bonferroni Z-test, and Drydock readiness gate."""
        return self._request("POST", "/v1/neuro/drydock-eval", json_body=payload, idempotent=True)


class AsyncBrainEngine:
    """Asynchronous client for BrainEngine Cloud (`https://brain.drydock.co`)."""

    def __init__(
        self,
        api_key: str | None = None,
        *,
        base_url: str | None = None,
        timeout: float = 20.0,
        max_retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        resolved_key = (api_key if api_key is not None else os.getenv("BRAINENGINE_API_KEY", "")).strip()
        resolved_url = (base_url or os.getenv("BRAINENGINE_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
        self.base_url = resolved_url
        self.max_retries = max(0, int(max_retries))
        headers: dict[str, str] = {
            "User-Agent": "brainengine-sdk-python/0.2.1",
            "Accept": "application/json",
        }
        if resolved_key:
            headers["X-API-Key"] = resolved_key
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            headers=headers,
            timeout=timeout,
            transport=transport,
        )

    async def aclose(self) -> None:
        await self._client.aclose()

    async def __aenter__(self) -> AsyncBrainEngine:
        return self

    async def __aexit__(self, *_: object) -> None:
        await self.aclose()

    async def _request(
        self,
        method: str,
        path: str,
        *,
        json_body: dict[str, Any] | None = None,
        idempotent: bool = True,
    ) -> dict[str, Any]:
        attempts = (self.max_retries + 1) if idempotent else 1
        last_exc: Exception | None = None
        for attempt in range(attempts):
            try:
                resp = await self._client.request(method, path, json=json_body)
                if resp.status_code in _RETRYABLE_STATUS_CODES and attempt + 1 < attempts:
                    await asyncio.sleep(0.25 * (2**attempt))
                    continue
                return _raise_for_response(resp)
            except httpx.HTTPError as exc:
                last_exc = exc
                if attempt + 1 < attempts:
                    await asyncio.sleep(0.25 * (2**attempt))
                    continue
                raise BrainTransportError(f"BrainEngine transport error on {method} {path}: {exc}") from exc
        raise BrainTransportError(f"BrainEngine request failed: {last_exc}")

    async def health(self) -> dict[str, Any]:
        return await self._request("GET", "/healthz")

    async def usage(self) -> dict[str, Any]:
        return await self._request("GET", "/v1/tenant/usage")

    async def profile(self) -> dict[str, Any]:
        return await self._request("GET", "/v1/profile")

    async def ingest(
        self,
        scope_id: str,
        user_input: str,
        *,
        event_id: str | None = None,
        reaction: str | None = None,
        intensity: float | None = None,
        detected_location: str | None = None,
        detected_timezone: str | None = None,
        environment_cue: str | None = None,
    ) -> dict[str, Any]:
        payload = _build_ingest_payload(
            scope_id,
            user_input,
            event_id=event_id,
            reaction=reaction,
            intensity=intensity,
            detected_location=detected_location,
            detected_timezone=detected_timezone,
            environment_cue=environment_cue,
        )
        return await self._request("POST", "/v1/ingest", json_body=payload, idempotent=True)

    async def state(self, scope_id: str) -> dict[str, Any]:
        return await self._request("GET", f"/v1/state/{_encode_scope_path(scope_id)}")

    async def heartbeat(self, scope_id: str, *, commit_proactive_send: bool = True) -> dict[str, Any]:
        return await self._request(
            "POST",
            f"/v1/heartbeat/{_encode_scope_path(scope_id)}",
            json_body={"commit_proactive_send": bool(commit_proactive_send)},
            idempotent=False,
        )

    async def sleep(self, scope_id: str) -> dict[str, Any]:
        return await self._request("POST", f"/v1/sleep/{_encode_scope_path(scope_id)}", json_body={}, idempotent=False)

    async def live_connectome(self, scope_id: str = SANDBOX_SCOPE) -> dict[str, Any]:
        prefix = "/v1/neuro/live" if "X-API-Key" in self._client.headers else "/neuro-studio/api/live"
        return await self._request("GET", f"{prefix}/{_encode_scope_path(scope_id)}")

    async def sandbox_pulse(
        self,
        *,
        scope_id: str = SANDBOX_SCOPE,
        action: str = "pulse",
        stimuli: dict[str, float] | None = None,
        reward_signal: float = 0.8,
    ) -> dict[str, Any]:
        return await self._request(
            "POST",
            "/v1/neuro/sandbox-pulse" if "X-API-Key" in self._client.headers else "/neuro-studio/api/sandbox-pulse",
            json_body={
                "scope_id": scope_id,
                "action": action,
                "stimuli": stimuli or {},
                "reward_signal": float(reward_signal),
            },
            idempotent=False,
        )

    async def sandbox_bus(
        self,
        *,
        scope_id: str = SANDBOX_SCOPE,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Executes the deterministic 5-hop SubAgentBus chain and records SHA-256 receipts."""
        body: dict[str, Any] = {"scope_id": scope_id}
        if extra:
            body.update(extra)
        return await self._request(
            "POST",
            "/v1/neuro/sandbox-bus" if "X-API-Key" in self._client.headers else "/neuro-studio/api/sandbox-bus",
            json_body=body,
            idempotent=False,
        )

    async def drydock_eval(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/v1/neuro/drydock-eval", json_body=payload, idempotent=True)
