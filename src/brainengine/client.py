"""Sync (`BrainEngine`) and Async (`AsyncBrainEngine`) HTTP clients for BrainEngine Cloud."""

from __future__ import annotations

import asyncio
import math
import os
import re
import time
from collections.abc import Mapping
import uuid
from typing import Any
from urllib.parse import quote

import httpx

from ._version import __version__
from .exceptions import (
    BrainAuthError,
    BrainConfigError,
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


def _resolve_client_config(
    api_key: str | None,
    base_url: str | None,
    public: bool,
) -> tuple[str, dict[str, str]]:
    """Validates key/public-mode settings and returns (base_url, default headers).

    A missing or blank key is an error unless the caller opts into the keyless public
    sandbox explicitly; it never silently downgrades an authenticated client.
    """
    resolved_url = (base_url or os.getenv("BRAINENGINE_BASE_URL") or DEFAULT_BASE_URL).rstrip("/")
    headers: dict[str, str] = {
        "User-Agent": f"brainengine-sdk-python/{__version__}",
        "Accept": "application/json",
    }
    if public:
        if api_key is not None and api_key.strip():
            raise BrainConfigError("Pass either api_key=... or public=True, not both.")
        return resolved_url, headers
    resolved_key = (api_key if api_key is not None else os.getenv("BRAINENGINE_API_KEY", "")).strip()
    if not resolved_key:
        raise BrainConfigError(
            "No BrainEngine API key: pass api_key=..., set BRAINENGINE_API_KEY, "
            "or use public=True for the keyless demo sandbox."
        )
    headers["X-API-Key"] = resolved_key
    return resolved_url, headers


def _check_public_scope(public: bool, scope_id: str, operation: str) -> None:
    if public and scope_id.strip() != SANDBOX_SCOPE:
        raise BrainConfigError(
            f"{operation} without an API key is limited to the shared {SANDBOX_SCOPE!r} scope; "
            f"got {scope_id!r}. Pass api_key=... to work with your own scopes."
        )


def _require_key(public: bool, operation: str) -> None:
    if public:
        raise BrainConfigError(f"{operation} requires an API key; this client was created with public=True.")


def _finite_number(name: str, value: Any) -> float:
    """Validates a numeric engine input locally: JSON has no NaN/Infinity, and a bool is a bug."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise BrainValidationError(422, f"{name} must be a number, got {type(value).__name__}.")
    number = float(value)
    if not math.isfinite(number):
        raise BrainValidationError(422, f"{name} must be a finite number, got {number}.")
    return number


_CHARACTER_ID_RE = re.compile(r"^[A-Za-z0-9_.:-]{1,160}$")


def _character_id(value: Any) -> str:
    """A character id: 1-160 chars of [A-Za-z0-9_.:-] (the 't$' tenant namespace is the cloud's)."""
    cid = value.strip() if isinstance(value, str) else ""
    if not _CHARACTER_ID_RE.match(cid):
        raise BrainValidationError(422, f"character_id must be 1-160 characters of [A-Za-z0-9_.:-], got {value!r}.")
    return cid


def _character_sheet(sheet: Any) -> dict[str, Any]:
    if not isinstance(sheet, Mapping):
        raise BrainValidationError(422, f"A character sheet must be a mapping, got {type(sheet).__name__}.")
    return dict(sheet)


def _game_hour(value: Any) -> float:
    """The game world's hour of day: a finite number within [0, 24)."""
    number = _finite_number("game_hour", value)
    if not 0.0 <= number < 24.0:
        raise BrainValidationError(422, f"game_hour must be within [0, 24), got {number}.")
    return number


# The cloud does not read event text: only an explicit reaction moves an NPC's mood.
REACTIONS: tuple[str, ...] = ("curiosity", "warmth", "concern", "frustration", "neutral")


def _reaction(value: Any) -> str:
    """One of `REACTIONS`; the engine (1.9.2+) rejects anything else, older ones ignored it silently."""
    if not isinstance(value, str) or value not in REACTIONS:
        raise BrainValidationError(422, f"reaction must be one of {', '.join(REACTIONS)}, got {value!r}.")
    return value


def _intensity(value: Any) -> float:
    """How strong the reaction is: a finite number within [0, 1]."""
    number = _finite_number("intensity", value)
    if not 0.0 <= number <= 1.0:
        raise BrainValidationError(422, f"intensity must be within [0, 1], got {number}.")
    return number


INTEREST_ACTIONS: tuple[str, ...] = ("keep", "open", "resolve", "ignore")
INTENTION_STATUSES: tuple[str, ...] = ("completed", "failed", "declined", "cancelled")


def _text(name: str, value: Any, max_len: int) -> str:
    if not isinstance(value, str) or not value.strip():
        raise BrainValidationError(422, f"{name} must be a non-empty string.")
    if len(value) > max_len:
        raise BrainValidationError(422, f"{name} must be at most {max_len} characters, got {len(value)}.")
    return value


def _appraisal_fields(
    reaction: str | None,
    *,
    topic: str | None,
    reflection: str | None,
    interest_action: str | None,
    source_quote: str | None,
) -> dict[str, Any]:
    """Your own appraisal of the event (engine 1.11.0+); every field needs a reaction."""
    fields: dict[str, Any] = {}
    if topic is not None:
        fields["topic"] = _text("topic", topic, 120)
    if reflection is not None:
        fields["reflection"] = _text("reflection", reflection, 300)
    if source_quote is not None:
        fields["source_quote"] = _text("source_quote", source_quote, 300)
    if interest_action is not None:
        if interest_action not in INTEREST_ACTIONS:
            raise BrainValidationError(
                422, f"interest_action must be one of {', '.join(INTEREST_ACTIONS)}, got {interest_action!r}."
            )
        fields["interest_action"] = interest_action
    if fields and reaction is None:
        raise BrainValidationError(422, "topic, reflection, interest_action and source_quote require a reaction.")
    return fields


def _reply_body(reply_id: str, reply_text: str, is_proactive: bool, pause_hours: float | None) -> dict[str, Any]:
    body: dict[str, Any] = {
        "reply_id": _text("reply_id", reply_id, 200).strip(),
        "reply_text": _text("reply_text", reply_text, 8000),
        "is_proactive": bool(is_proactive),
    }
    if pause_hours is not None:
        hours = _finite_number("pause_hours", pause_hours)
        if not 0.0 < hours <= 168.0:
            raise BrainValidationError(422, f"pause_hours must be within (0, 168], got {hours}.")
        body["pause_hours"] = hours
    return body


def _experience_body(
    reaction: str, intensity: float, reflection: str | None, mode_deltas: Mapping[str, float] | None
) -> dict[str, Any]:
    body: dict[str, Any] = {"reaction": _reaction(reaction), "intensity": _intensity(intensity)}
    if reflection is not None:
        body["reflection"] = _text("reflection", reflection, 300)
    if mode_deltas:
        if len(mode_deltas) > 12:
            raise BrainValidationError(422, f"mode_deltas takes at most 12 modes, got {len(mode_deltas)}.")
        deltas: dict[str, float] = {}
        for name, delta in mode_deltas.items():
            number = _finite_number(f"mode_deltas[{name!r}]", delta)
            if not -1.0 <= number <= 1.0:
                raise BrainValidationError(422, f"mode_deltas[{name!r}] must be within [-1, 1], got {number}.")
            deltas[str(name)] = number
        body["mode_deltas"] = deltas
    return body


def _complete_body(
    intention_id: str, status: str, result: Mapping[str, Any] | None, reason: str | None
) -> dict[str, Any]:
    if status not in INTENTION_STATUSES:
        raise BrainValidationError(422, f"status must be one of {', '.join(INTENTION_STATUSES)}, got {status!r}.")
    body: dict[str, Any] = {
        "intention_id": _text("intention_id", intention_id, 64).strip(),
        "status": status,
        "result": dict(result or {}),
    }
    if reason is not None:
        body["reason"] = _text("reason", reason, 200)
    return body


_EXPECTATION_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}$")
_EXPECTATION_OUTCOMES = ("occurred", "did_not_occur", "unknown", "withdrawn")


def _expectation_id(name: str, value: str | None) -> str:
    if not isinstance(value, str) or not _EXPECTATION_ID_RE.fullmatch(value):
        raise BrainValidationError(422, f"{name} must match {_EXPECTATION_ID_RE.pattern}.")
    return value


def _open_expectation_body(
    expectation_id: str,
    key: str,
    source_event_id: str,
    prediction: float | None,
    delivered_reply_id: str | None,
) -> dict[str, Any]:
    body: dict[str, Any] = {
        "expectation_id": _expectation_id("expectation_id", expectation_id),
        "key": _expectation_id("key", key),
        "source_event_id": _expectation_id("source_event_id", source_event_id),
    }
    if prediction is not None:
        if (
            isinstance(prediction, bool)
            or not isinstance(prediction, (int, float))
            or not 0.0 <= prediction <= 1.0
        ):
            raise BrainValidationError(422, "prediction must be a finite number within [0, 1].")
        body["prediction"] = float(prediction)
    if delivered_reply_id is not None:
        body["delivered_reply_id"] = _expectation_id("delivered_reply_id", delivered_reply_id)
    return body


def _resolve_expectation_body(
    expectation_id: str, outcome_event_id: str, outcome: str
) -> dict[str, Any]:
    if not isinstance(outcome, str) or outcome not in _EXPECTATION_OUTCOMES:
        raise BrainValidationError(422, f"outcome must be one of {', '.join(_EXPECTATION_OUTCOMES)}.")
    return {
        "expectation_id": _expectation_id("expectation_id", expectation_id),
        "outcome_event_id": _expectation_id("outcome_event_id", outcome_event_id),
        "outcome": outcome,
    }


_SCENE_SOURCES = ("observed", "confirmed", "reported", "hypothesis", "dream")
_SCENE_FIELDS = frozenset({"subject", "relation", "value"})


def _scene_body(
    event_id: str, source: str, facts: list[dict[str, str | None]]
) -> dict[str, Any]:
    _expectation_id("event_id", event_id)
    if not isinstance(source, str) or source not in _SCENE_SOURCES:
        raise BrainValidationError(422, f"source must be one of {', '.join(_SCENE_SOURCES)}.")
    if not isinstance(facts, list) or not 1 <= len(facts) <= 16:
        raise BrainValidationError(422, "facts must be a list of 1 to 16 entries.")
    seen: set[tuple[str, str]] = set()
    for index, fact in enumerate(facts):
        field = f"facts[{index}]"
        if not isinstance(fact, dict) or fact.keys() - {"replaces"} != _SCENE_FIELDS:
            raise BrainValidationError(
                422, f"{field} requires subject, relation, value and optional replaces."
            )
        slot = (
            _expectation_id(f"{field}.subject", fact["subject"]),
            _expectation_id(f"{field}.relation", fact["relation"]),
        )
        if slot in seen:
            raise BrainValidationError(422, f"{field} repeats a subject and relation.")
        seen.add(slot)
        if "replaces" in fact:
            if source not in ("observed", "confirmed"):
                raise BrainValidationError(422, f"{field}.replaces requires observed or confirmed.")
            _expectation_id(f"{field}.replaces", fact["replaces"])
        if fact["value"] is None:
            if "replaces" not in fact:
                raise BrainValidationError(422, f"{field} needs replaces to remove a value.")
        else:
            _expectation_id(f"{field}.value", fact["value"])
    return {"event_id": event_id, "source": source, "facts": facts}


def _goal_body(
    event_id: str,
    tick: int,
    opportunities: list[dict[str, Any]],
    effect_command_id: str | None = None,
) -> dict[str, Any]:
    if type(tick) is not int or tick < 0:
        raise BrainValidationError(422, "tick must be a non-negative integer.")
    body: dict[str, Any] = {
        "event_id": _expectation_id("event_id", event_id),
        "tick": tick,
        "opportunities": opportunities,
    }
    if effect_command_id is not None:
        body["effect_command_id"] = _expectation_id("effect_command_id", effect_command_id)
    return body


def _goal_step_body(command_id: str, event_id: str, executed: bool) -> dict[str, Any]:
    if not isinstance(executed, bool):
        raise BrainValidationError(422, "executed must be a boolean.")
    return {
        "command_id": _expectation_id("command_id", command_id),
        "event_id": _expectation_id("event_id", event_id),
        "executed": executed,
    }


def _character_fields(character_id: str | None, game_hour: float | None) -> dict[str, Any]:
    """Optional ADR-0003 fields; absent when unused, so older engines see the old body."""
    fields: dict[str, Any] = {}
    if character_id is not None:
        fields["character_id"] = _character_id(character_id)
    if game_hour is not None:
        fields["game_hour"] = _game_hour(game_hour)
    return fields


def _heartbeat_body(commit: bool, character_id: str | None, game_hour: float | None) -> dict[str, Any]:
    return {"commit_proactive_send": bool(commit), **_character_fields(character_id, game_hour)}


def _reward(value: Any) -> float:
    """A learning reward: a finite number within [-1, 1]; out of range is a caller bug, not a clamp."""
    number = _finite_number("reward_signal", value)
    if not -1.0 <= number <= 1.0:
        raise BrainValidationError(422, f"reward_signal must be within [-1, 1], got {number}.")
    return number


def _build_pulse_body(
    scope_id: str,
    action: str,
    stimuli: dict[str, float] | None,
    reward_signal: float,
) -> dict[str, Any]:
    return {
        "scope_id": scope_id,
        "action": action,
        "stimuli": {key: _finite_number(f"stimuli[{key!r}]", val) for key, val in (stimuli or {}).items()},
        # Same contract as sleep(): out of range raises locally instead of being
        # clamped by the engine (README «Self-Learning»). Before 0.7.1 only
        # finiteness was checked here, so reward=5.0 slipped through this door.
        "reward_signal": _reward(reward_signal),
    }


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
    character_id: str | None = None,
    game_hour: float | None = None,
    topic: str | None = None,
    reflection: str | None = None,
    interest_action: str | None = None,
    source_quote: str | None = None,
) -> dict[str, Any]:
    extra = _character_fields(character_id, game_hour)
    extra.update(
        _appraisal_fields(
            reaction, topic=topic, reflection=reflection, interest_action=interest_action, source_quote=source_quote
        )
    )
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
        payload["reaction"] = _reaction(reaction)
    if intensity is not None:
        payload["intensity"] = _intensity(intensity)
    if detected_location is not None:
        payload["detected_location"] = detected_location
    if detected_timezone is not None:
        payload["detected_timezone"] = detected_timezone
    if environment_cue is not None:
        payload["environment_cue"] = environment_cue
    payload.update(extra)
    return payload


# -- player forecast (engine 1.13.0+, ADR-0007) ---------------------------------------------

_SCHEMA_NAME_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,39}$")
FORECAST_MAX_OBSERVATIONS = 500
FORECAST_MAX_PREDICTIONS = 100


def _schema_name(value: Any) -> str:
    name = value.strip() if isinstance(value, str) else ""
    if not _SCHEMA_NAME_RE.match(name):
        raise BrainValidationError(422, f"forecast schema name must be 1-40 characters of [a-z0-9_-], got {value!r}.")
    return name


def _player(value: Any) -> str:
    if not isinstance(value, str) or not value.strip() or len(value) > 128 or not value.isprintable():
        raise BrainValidationError(422, f"player_id must be 1-128 printable characters, got {value!r}.")
    return value


def _forecast_features(value: Any) -> dict[str, Any] | None:
    if value is None:
        return None
    if not isinstance(value, Mapping) or len(value) > 8:
        raise BrainValidationError(422, "features must be a mapping of at most 8 names to str, int or bool.")
    out: dict[str, Any] = {}
    for key, item in value.items():
        if not isinstance(key, str) or not isinstance(item, (str, int, bool)):
            raise BrainValidationError(422, f"feature {key!r} must map a str name to a str, int or bool value.")
        out[key] = item
    return out


def _forecast_step_body(observations: Any, predict: Any) -> dict[str, Any]:
    obs_list = list(observations or ())
    req_list = list(predict or ())
    if len(obs_list) > FORECAST_MAX_OBSERVATIONS:
        raise BrainValidationError(422, f"at most {FORECAST_MAX_OBSERVATIONS} observations per call.")
    if len(req_list) > FORECAST_MAX_PREDICTIONS:
        raise BrainValidationError(422, f"at most {FORECAST_MAX_PREDICTIONS} forecasts per call.")
    body_obs = []
    for item in obs_list:
        if not isinstance(item, Mapping):
            raise BrainValidationError(422, "each observation must be a mapping with player_id and action.")
        action = item.get("action")
        if not isinstance(action, str) or not action:
            raise BrainValidationError(422, "each observation needs a non-empty action.")
        entry: dict[str, Any] = {"player_id": _player(item.get("player_id")), "action": action}
        feats = _forecast_features(item.get("features"))
        if feats is not None:
            entry["features"] = feats
        body_obs.append(entry)
    body_req = []
    for item in req_list:
        if not isinstance(item, Mapping):
            raise BrainValidationError(422, "each forecast request must be a mapping with player_id.")
        req: dict[str, Any] = {"player_id": _player(item.get("player_id"))}
        feats = _forecast_features(item.get("features"))
        if feats is not None:
            req["features"] = feats
        body_req.append(req)
    return {"observations": body_obs, "predict": body_req}


def _forecast_schema_body(
    version: int,
    actions: Any,
    features: Mapping[str, Any] | None,
    action_renames: Mapping[str, str] | None,
    value_renames: Mapping[str, Mapping[str, str]] | None,
) -> dict[str, Any]:
    if isinstance(version, bool) or not isinstance(version, int) or version < 1:
        raise BrainValidationError(422, "version must be an integer >= 1.")
    acts = list(actions or ())
    if len(acts) < 2 or not all(isinstance(a, str) and a for a in acts):
        raise BrainValidationError(422, "a forecast schema needs at least two action names.")
    feats: dict[str, list[str]] = {}
    for name, values in (features or {}).items():
        vals = [values] if isinstance(values, str) else list(values)
        if not isinstance(name, str) or not vals or not all(isinstance(v, str) for v in vals):
            raise BrainValidationError(422, f"feature {name!r} needs a list of string values.")
        feats[name] = vals
    body: dict[str, Any] = {"version": version, "actions": acts, "features": feats}
    migration: dict[str, Any] = {}
    if action_renames:
        migration["action_renames"] = dict(action_renames)
    if value_renames:
        migration["value_renames"] = {k: dict(v) for k, v in value_renames.items()}
    if migration:
        body["migration"] = migration
    return body


def _build_bus_body(public: bool, scope_id: str, extra: dict[str, Any] | None) -> dict[str, Any]:
    body: dict[str, Any] = dict(extra or {})
    body["scope_id"] = scope_id  # `extra` must not silently retarget the request to another scope
    _check_public_scope(public, scope_id, "sandbox_bus()")
    return body


class BrainEngine:
    """Synchronous client for BrainEngine Cloud (`https://brain.drydock.co`).

    Pass ``api_key`` (or set ``BRAINENGINE_API_KEY``) for your own scopes, or create the
    client with ``public=True`` to use the keyless, shared ``demo:sandbox`` scope only.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        public: bool = False,
        base_url: str | None = None,
        timeout: float = 20.0,
        max_retries: int = 2,
        transport: httpx.BaseTransport | None = None,
    ) -> None:
        resolved_url, headers = _resolve_client_config(api_key, base_url, public)
        self.base_url = resolved_url
        self.public = public
        self.max_retries = max(0, int(max_retries))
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
        _require_key(self.public, "usage()")
        return self._request("GET", "/v1/tenant/usage")

    def profile(self) -> dict[str, Any]:
        _require_key(self.public, "profile()")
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
        character_id: str | None = None,
        game_hour: float | None = None,
        topic: str | None = None,
        reflection: str | None = None,
        interest_action: str | None = None,
        source_quote: str | None = None,
    ) -> dict[str, Any]:
        """Ingests a user message/event into an isolated scope.

        Retries inside the SDK reuse the same ``event_id``. Pass a stable ``event_id``
        (e.g. your platform's message id) so your own retries are deduplicated too.

        The cloud does not interpret ``user_input``: only ``reaction`` (one of `REACTIONS`)
        with ``intensity`` in [0, 1] moves the mood. Without it the event counts as neutral.

        Engine 1.11.0+: clients with their own LLM can pass the rest of their appraisal:
        ``topic``, ``reflection``, ``source_quote`` and ``interest_action`` (`INTEREST_ACTIONS`);
        ``"open"`` with ``intensity`` >= 0.6 makes the engine plan an intention on ``topic``.

        Engine 1.9.0+: ``character_id`` binds the scope to a character set with
        `set_character` (its temperament); ``game_hour`` in [0, 24) is the game world's
        hour, used when that character has ``"clock": "game"``.
        """
        _require_key(self.public, "ingest()")
        payload = _build_ingest_payload(
            scope_id,
            user_input,
            event_id=event_id,
            reaction=reaction,
            intensity=intensity,
            detected_location=detected_location,
            detected_timezone=detected_timezone,
            environment_cue=environment_cue,
            character_id=character_id,
            game_hour=game_hour,
            topic=topic,
            reflection=reflection,
            interest_action=interest_action,
            source_quote=source_quote,
        )
        return self._request("POST", "/v1/ingest", json_body=payload, idempotent=True)

    # -- characters (engine 1.9.0+, ADR-0003) -------------------------------------------

    def set_character(self, character_id: str, sheet: Mapping[str, Any]) -> dict[str, Any]:
        """Creates or replaces a character sheet: a partial persona profile (Big Five
        ``traits``, ``proactive_threshold``, ``night_hours``, ``clock``, prompts, ...).
        Missing fields come from your tenant's ``__default__`` character, then the engine.
        ``"template": "game_npc"`` starts from a vertical pack. Returns the effective profile."""
        _require_key(self.public, "set_character()")
        path = f"/v1/characters/{_character_id(character_id)}"
        return self._request("PUT", path, json_body=_character_sheet(sheet), idempotent=True)

    def get_character(self, character_id: str) -> dict[str, Any] | None:
        """The sheet, revision and effective profile of a character, or None if it does not exist."""
        _require_key(self.public, "get_character()")
        try:
            return self._request("GET", f"/v1/characters/{_character_id(character_id)}")
        except BrainHTTPError as exc:
            if exc.status_code == 404:
                return None
            raise

    def delete_character(self, character_id: str) -> bool:
        """Deletes a character; scopes bound to it fall back to the tenant default. True if it existed."""
        _require_key(self.public, "delete_character()")
        res = self._request("DELETE", f"/v1/characters/{_character_id(character_id)}", idempotent=True)
        return bool(res.get("deleted"))

    def state(self, scope_id: str) -> dict[str, Any]:
        """Fetches 7 fast affective axes, 12 slow organism modes, world context, and intentions."""
        _require_key(self.public, "state()")
        return self._request("GET", f"/v1/state/{_encode_scope_path(scope_id)}")

    def heartbeat(
        self,
        scope_id: str,
        *,
        commit_proactive_send: bool = False,
        character_id: str | None = None,
        game_hour: float | None = None,
    ) -> dict[str, Any]:
        """Evaluates the silence/cooldown policy and decides whether to reach out proactively.

        By default this only evaluates. Pass ``commit_proactive_send=True`` only when you are
        actually going to deliver the message: committing starts the cooldown and counts
        towards the daily limit, even if your delivery later fails.

        On engine 1.8.0+ the response carries ``learning``: when the tenant's profile has
        adaptive learning on, a heartbeat in the agent's quiet hours also runs the
        automatic sleep, so keep heartbeats going at night for the agent to learn.

        ``character_id`` and ``game_hour`` work as in `ingest` (engine 1.9.0+).
        """
        _require_key(self.public, "heartbeat()")
        body = _heartbeat_body(commit_proactive_send, character_id, game_hour)
        return self._request(
            "POST",
            f"/v1/heartbeat/{_encode_scope_path(scope_id)}",
            json_body=body,
            idempotent=False,
        )

    def sleep(self, scope_id: str, *, reward_signal: float = 0.0) -> dict[str, Any]:
        """Runs REM consolidation and three-factor Hebbian plasticity for `scope_id`.

        ``reward_signal`` in [-1, 1] is how well the period since the last sleep went:
        positive strengthens, negative weakens the synapses that were recently active.
        With the default 0.0 no synapse weight changes; only traces decay and the mode
        baselines drift. Not retried: each call is one night of consolidation.
        """
        _require_key(self.public, "sleep()")
        body = {"reward_signal": _reward(reward_signal)}
        return self._request("POST", f"/v1/sleep/{_encode_scope_path(scope_id)}", json_body=body, idempotent=False)

    # -- dialogue clients (engine 1.11.0+) --------------------------------------------------

    def reply(
        self,
        scope_id: str,
        reply_id: str,
        reply_text: str,
        *,
        is_proactive: bool = False,
        pause_hours: float | None = None,
    ) -> dict[str, Any]:
        """Records your agent's turn (a reply or a message it sends first).

        Call it before sending: ``accepted`` is False with ``reason="repeated_question"`` when the
        text asks again what is still waiting for an answer. Not retried automatically.
        """
        _require_key(self.public, "reply()")
        body = _reply_body(reply_id, reply_text, is_proactive, pause_hours)
        return self._request("POST", f"/v1/reply/{_encode_scope_path(scope_id)}", json_body=body, idempotent=False)

    def experience(
        self,
        scope_id: str,
        reaction: str,
        *,
        intensity: float = 0.5,
        reflection: str | None = None,
        mode_deltas: Mapping[str, float] | None = None,
    ) -> dict[str, Any]:
        """An event in the character's own life (good news, a failure): mood and modes, no dialogue turn.

        ``mode_deltas`` shifts up to 12 slow modes by [-1, 1] each. Not retried automatically.
        """
        _require_key(self.public, "experience()")
        body = _experience_body(reaction, intensity, reflection, mode_deltas)
        return self._request(
            "POST", f"/v1/experience/{_encode_scope_path(scope_id)}", json_body=body, idempotent=False
        )

    def claim_proactive_slot(self, scope_id: str, *, intention: str = "event") -> dict[str, Any]:
        """A slot for a message you decided to send yourself, e.g. a reminder of the user's event (engine 1.11.1+).

        No impulse check, but the shared rules apply: not while waiting for an answer or during a
        requested pause, the daily cap and the cooldown. Check ``heartbeat()["silence_reason"]``
        first for night and distance. Returns ``claimed`` and ``reason``. Not retried automatically.
        """
        _require_key(self.public, "claim_proactive_slot()")
        body = {"intention": _text("intention", intention, 32).strip()}
        return self._request(
            "POST", f"/v1/proactive/claim/{_encode_scope_path(scope_id)}", json_body=body, idempotent=False
        )

    def intentions(self, scope_id: str, *, limit: int = 10) -> list[dict[str, Any]]:
        """The scope's intentions, newest first: what the agent planned to think over."""
        _require_key(self.public, "intentions()")
        res = self._request("GET", f"/v1/intentions/{_encode_scope_path(scope_id)}?limit={max(1, min(50, int(limit)))}")
        return list(res.get("intentions", []))

    def claim_intention(self, scope_id: str, *, run_ttl_minutes: int = 15) -> dict[str, Any] | None:
        """Takes the next planned intention into work, or None. Finish it with `complete_intention`."""
        _require_key(self.public, "claim_intention()")
        res = self._request(
            "POST",
            f"/v1/intentions/claim/{_encode_scope_path(scope_id)}",
            json_body={"run_ttl_minutes": max(1, min(120, int(run_ttl_minutes)))},
            idempotent=False,
        )
        intention = res.get("intention")
        return dict(intention) if intention else None

    def complete_intention(
        self,
        scope_id: str,
        intention_id: str,
        *,
        result: Mapping[str, Any] | None = None,
        status: str = "completed",
        reason: str | None = None,
    ) -> bool:
        """Closes an active intention of this scope. False if it is unknown, someone else's or already closed."""
        _require_key(self.public, "complete_intention()")
        body = _complete_body(intention_id, status, result, reason)
        try:
            self._request(
                "POST", f"/v1/intentions/complete/{_encode_scope_path(scope_id)}", json_body=body, idempotent=True
            )
        except BrainHTTPError as exc:
            if exc.status_code == 404:
                return False
            raise
        return True

    def open_expectation(
        self,
        scope_id: str,
        *,
        expectation_id: str,
        key: str,
        source_event_id: str,
        prediction: float | None = None,
        delivered_reply_id: str | None = None,
    ) -> dict[str, Any]:
        """Record an expectation before observing its outcome.

        Omit prediction to let the engine estimate the probability for this key.
        Pass delivered_reply_id only after the delivery channel confirms the reply reached
        the recipient. An accepted reply() alone does not confirm delivery.
        """
        _require_key(self.public, "open_expectation()")
        body = _open_expectation_body(
            expectation_id, key, source_event_id, prediction, delivered_reply_id
        )
        return self._request(
            "POST",
            f"/v1/expectations/open/{_encode_scope_path(scope_id)}",
            json_body=body,
            idempotent=False,
        )

    def resolve_expectation(
        self,
        scope_id: str,
        *,
        expectation_id: str,
        outcome_event_id: str,
        outcome: str,
    ) -> dict[str, Any]:
        """Report occurred, did_not_occur, unknown or withdrawn for an open expectation."""
        _require_key(self.public, "resolve_expectation()")
        body = _resolve_expectation_body(expectation_id, outcome_event_id, outcome)
        return self._request(
            "POST",
            f"/v1/expectations/resolve/{_encode_scope_path(scope_id)}",
            json_body=body,
            idempotent=False,
        )

    def expectations(self, scope_id: str) -> dict[str, Any]:
        """Read the expectation state for this scope."""
        _require_key(self.public, "expectations()")
        return self._request("GET", f"/v1/expectations/{_encode_scope_path(scope_id)}")

    def clear_expectations(self, scope_id: str) -> dict[str, Any]:
        """Delete this scope's expectations, goals and scene memory without retrying."""
        _require_key(self.public, "clear_expectations()")
        return self._request(
            "DELETE", f"/v1/expectations/{_encode_scope_path(scope_id)}", idempotent=False
        )

    def scene_memory(self, scope_id: str) -> dict[str, Any]:
        """Read this observer's facts, alias candidates and unconfirmed leads."""
        _require_key(self.public, "scene_memory()")
        return self._request("GET", f"/v1/scene/{_encode_scope_path(scope_id)}")

    def observe_scene(
        self,
        scope_id: str,
        *,
        event_id: str,
        source: str,
        facts: list[dict[str, str | None]],
    ) -> dict[str, Any]:
        """Attach scene evidence to the latest ingested event (core 1.16.0+).

        Use stable entity IDs for subjects. Only observed and confirmed evidence can
        replace a fact. Supply its previous event ID in replaces and use a null value
        to retract it. Reports, hypotheses and dreams stay separate as leads.
        """
        _require_key(self.public, "observe_scene()")
        return self._request(
            "POST",
            f"/v1/scene/{_encode_scope_path(scope_id)}",
            json_body=_scene_body(event_id, source, facts),
            idempotent=False,
        )

    def goals(self, scope_id: str) -> dict[str, Any]:
        """Read the goal state and history for this scope."""
        _require_key(self.public, "goals()")
        return self._request("GET", f"/v1/goals/{_encode_scope_path(scope_id)}")

    def consider_goals(
        self,
        scope_id: str,
        *,
        event_id: str,
        tick: int,
        opportunities: list[dict[str, Any]],
        effect_command_id: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate the current observation without executing a step.

        Supply effect_command_id only if the environment confirms the command caused this change.
        """
        _require_key(self.public, "consider_goals()")
        return self._request(
            "POST",
            f"/v1/goals/consider/{_encode_scope_path(scope_id)}",
            json_body=_goal_body(event_id, tick, opportunities, effect_command_id),
            idempotent=False,
        )

    def claim_goal(
        self,
        scope_id: str,
        *,
        goal_id: str,
        event_id: str,
        tick: int,
        opportunities: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Recheck the current world before claiming one step for an existing goal."""
        _require_key(self.public, "claim_goal()")
        body = _goal_body(event_id, tick, opportunities)
        body["goal_id"] = _expectation_id("goal_id", goal_id)
        return self._request(
            "POST",
            f"/v1/goals/claim/{_encode_scope_path(scope_id)}",
            json_body=body,
            idempotent=False,
        )

    def record_goal_step(
        self, scope_id: str, *, command_id: str, event_id: str, executed: bool
    ) -> dict[str, Any]:
        """Confirm execution of a command. Its outcome is observed separately."""
        _require_key(self.public, "record_goal_step()")
        return self._request(
            "POST",
            f"/v1/goals/step/{_encode_scope_path(scope_id)}",
            json_body=_goal_step_body(command_id, event_id, executed),
            idempotent=False,
        )

    # -- player forecast (engine 1.13.0+) -------------------------------------------------

    def define_forecast_schema(
        self,
        name: str,
        *,
        version: int,
        actions: list[str] | tuple[str, ...],
        features: Mapping[str, list[str] | tuple[str, ...]] | None = None,
        action_renames: Mapping[str, str] | None = None,
        value_renames: Mapping[str, Mapping[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Registers a forecast schema or publishes its next version (engine 1.13.0+).

        A schema lists the decisions a player can make (``actions``) and the categorical
        game context you send (``features``: name -> allowed values). Published versions
        never change: the same version with the same content is a no-op, with different
        content a 409. Version ``n + 1`` may rename actions and values; learned habits are
        carried over where that is exact, and the response's ``migration`` says what was
        reset. Send only features that drive the player's choice: each extra one splits
        the data.
        """
        _require_key(self.public, "define_forecast_schema()")
        body = _forecast_schema_body(version, actions, features, action_renames, value_renames)
        return self._request("PUT", f"/v1/forecast/schemas/{_schema_name(name)}", json_body=body, idempotent=True)

    def get_forecast_schema(self, name: str) -> dict[str, Any] | None:
        """The current version of a forecast schema and its version list, or None."""
        _require_key(self.public, "get_forecast_schema()")
        try:
            return self._request("GET", f"/v1/forecast/schemas/{_schema_name(name)}")
        except BrainHTTPError as exc:
            if exc.status_code == 404:
                return None
            raise

    def forecast_step(
        self,
        name: str,
        *,
        observations: Any = (),
        predict: Any = (),
    ) -> dict[str, Any]:
        """One combined call: player decisions observed since the last call, then forecasts.

        ``observations``: up to 500 ``{"player_id", "action", "features"}`` in the order
        they happened. ``predict``: up to 100 ``{"player_id", "features"}``. Each forecast
        comes back with ``probabilities``, ``top_action`` and the bot's ``zone``:
        ``"counter"`` (commit to your counter of ``top_action``), ``"mixed"`` (hedge) or
        ``"default"``. The next observed decision of that player tells the engine whether
        the call was right. Batch decisions (e.g. every few seconds) instead of one call
        per action: every call is one tick. Not retried automatically, so a lost response
        never applies the same decisions twice.
        """
        _require_key(self.public, "forecast_step()")
        body = _forecast_step_body(observations, predict)
        return self._request("POST", f"/v1/forecast/step/{_schema_name(name)}", json_body=body, idempotent=False)

    def forget_players(self, name: str, player_ids: list[str] | tuple[str, ...]) -> int:
        """Deletes everything the forecast stores about these players; returns how many existed."""
        _require_key(self.public, "forget_players()")
        ids = [_player(p) for p in player_ids]
        if not ids or len(ids) > FORECAST_MAX_PREDICTIONS:
            raise BrainValidationError(422, f"pass 1-{FORECAST_MAX_PREDICTIONS} player ids.")
        res = self._request("POST", f"/v1/forecast/forget/{_schema_name(name)}", json_body={"player_ids": ids}, idempotent=True)
        return int(res.get("deleted", 0))

    def forecast_metrics(self, name: str) -> dict[str, Any]:
        """Forecast quality per schema version and the bot's wrong-counter rate."""
        _require_key(self.public, "forecast_metrics()")
        return self._request("GET", f"/v1/forecast/metrics/{_schema_name(name)}")

    def learning_status(self, scope_id: str) -> dict[str, Any]:
        """Returns the self-learning state of `scope_id` (engine 1.8.0+).

        Pending outcome rewards, recent outcomes, the last automatic sleep and the
        learned outreach multiplier.
        """
        _require_key(self.public, "learning_status()")
        return self._request("GET", f"/v1/learning/{_encode_scope_path(scope_id)}")

    def live_connectome(self, scope_id: str = SANDBOX_SCOPE) -> dict[str, Any]:
        """Fetches Zero-PII 9-neuron connectome, 5 neurotransmitters, and SHA-256 Drydock chain."""
        _check_public_scope(self.public, scope_id, "live_connectome()")
        prefix = "/neuro-studio/api/live" if self.public else "/v1/neuro/live"
        return self._request("GET", f"{prefix}/{_encode_scope_path(scope_id)}")

    def sandbox_pulse(
        self,
        *,
        scope_id: str = SANDBOX_SCOPE,
        action: str = "pulse",
        stimuli: dict[str, float] | None = None,
        reward_signal: float = 0.8,
    ) -> dict[str, Any]:
        """Fires a synaptic pulse, sleep consolidation, or circuit reset in Neuro Studio.

        ``reward_signal`` in [-1, 1] is validated locally like `sleep()`: out of
        range raises `BrainValidationError` instead of being clamped by the
        engine. It is used only by ``action="sleep"`` / ``"sleep_rem_cycle"``; a
        plain ``"pulse"`` only marks the active synapses as eligible, and the
        next sleep applies the reward to them.

        ``stimuli`` values are sensor currents in [0, 1]; the engine clamps
        anything outside that range, so pass [0, 1] to keep the effect explicit.
        """
        _check_public_scope(self.public, scope_id, "sandbox_pulse()")
        return self._request(
            "POST",
            "/neuro-studio/api/sandbox-pulse" if self.public else "/v1/neuro/sandbox-pulse",
            json_body=_build_pulse_body(scope_id, action, stimuli, reward_signal),
            idempotent=False,
        )

    def sandbox_bus(
        self,
        *,
        scope_id: str = SANDBOX_SCOPE,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Executes the deterministic 5-hop SubAgentBus chain and records SHA-256 receipts."""
        body = _build_bus_body(self.public, scope_id, extra)
        return self._request(
            "POST",
            "/neuro-studio/api/sandbox-bus" if self.public else "/v1/neuro/sandbox-bus",
            json_body=body,
            idempotent=False,
        )

    def drydock_eval(self, payload: dict[str, Any]) -> dict[str, Any]:
        """Evaluates Wilson 95% CI, Bonferroni Z-test, and Drydock readiness gate."""
        return self._request("POST", "/v1/neuro/drydock-eval", json_body=payload, idempotent=True)


class AsyncBrainEngine:
    """Asynchronous client for BrainEngine Cloud (`https://brain.drydock.co`).

    Pass ``api_key`` (or set ``BRAINENGINE_API_KEY``) for your own scopes, or create the
    client with ``public=True`` to use the keyless, shared ``demo:sandbox`` scope only.
    """

    def __init__(
        self,
        api_key: str | None = None,
        *,
        public: bool = False,
        base_url: str | None = None,
        timeout: float = 20.0,
        max_retries: int = 2,
        transport: httpx.AsyncBaseTransport | None = None,
    ) -> None:
        resolved_url, headers = _resolve_client_config(api_key, base_url, public)
        self.base_url = resolved_url
        self.public = public
        self.max_retries = max(0, int(max_retries))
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
        """Returns live scope & daily tick quota usage for the authenticated `be_live_...` key."""
        _require_key(self.public, "usage()")
        return await self._request("GET", "/v1/tenant/usage")

    async def profile(self) -> dict[str, Any]:
        _require_key(self.public, "profile()")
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
        character_id: str | None = None,
        game_hour: float | None = None,
        topic: str | None = None,
        reflection: str | None = None,
        interest_action: str | None = None,
        source_quote: str | None = None,
    ) -> dict[str, Any]:
        """Ingests a user message/event into an isolated scope (see `BrainEngine.ingest`)."""
        _require_key(self.public, "ingest()")
        payload = _build_ingest_payload(
            scope_id,
            user_input,
            event_id=event_id,
            reaction=reaction,
            intensity=intensity,
            detected_location=detected_location,
            detected_timezone=detected_timezone,
            environment_cue=environment_cue,
            character_id=character_id,
            game_hour=game_hour,
            topic=topic,
            reflection=reflection,
            interest_action=interest_action,
            source_quote=source_quote,
        )
        return await self._request("POST", "/v1/ingest", json_body=payload, idempotent=True)

    # -- characters (engine 1.9.0+, ADR-0003) -------------------------------------------

    async def set_character(self, character_id: str, sheet: Mapping[str, Any]) -> dict[str, Any]:
        """Creates or replaces a character sheet (see `BrainEngine.set_character`)."""
        _require_key(self.public, "set_character()")
        path = f"/v1/characters/{_character_id(character_id)}"
        return await self._request("PUT", path, json_body=_character_sheet(sheet), idempotent=True)

    async def get_character(self, character_id: str) -> dict[str, Any] | None:
        """The sheet, revision and effective profile of a character, or None if it does not exist."""
        _require_key(self.public, "get_character()")
        try:
            return await self._request("GET", f"/v1/characters/{_character_id(character_id)}")
        except BrainHTTPError as exc:
            if exc.status_code == 404:
                return None
            raise

    async def delete_character(self, character_id: str) -> bool:
        """Deletes a character (see `BrainEngine.delete_character`)."""
        _require_key(self.public, "delete_character()")
        res = await self._request("DELETE", f"/v1/characters/{_character_id(character_id)}", idempotent=True)
        return bool(res.get("deleted"))

    async def state(self, scope_id: str) -> dict[str, Any]:
        _require_key(self.public, "state()")
        return await self._request("GET", f"/v1/state/{_encode_scope_path(scope_id)}")

    async def heartbeat(
        self,
        scope_id: str,
        *,
        commit_proactive_send: bool = False,
        character_id: str | None = None,
        game_hour: float | None = None,
    ) -> dict[str, Any]:
        """Evaluates the proactive-outreach policy (see `BrainEngine.heartbeat` for commit semantics)."""
        _require_key(self.public, "heartbeat()")
        body = _heartbeat_body(commit_proactive_send, character_id, game_hour)
        return await self._request(
            "POST",
            f"/v1/heartbeat/{_encode_scope_path(scope_id)}",
            json_body=body,
            idempotent=False,
        )

    async def sleep(self, scope_id: str, *, reward_signal: float = 0.0) -> dict[str, Any]:
        """Runs rewarded sleep consolidation (see `BrainEngine.sleep`)."""
        _require_key(self.public, "sleep()")
        body = {"reward_signal": _reward(reward_signal)}
        return await self._request(
            "POST", f"/v1/sleep/{_encode_scope_path(scope_id)}", json_body=body, idempotent=False
        )

    # -- dialogue clients (engine 1.11.0+) --------------------------------------------------

    async def reply(
        self,
        scope_id: str,
        reply_id: str,
        reply_text: str,
        *,
        is_proactive: bool = False,
        pause_hours: float | None = None,
    ) -> dict[str, Any]:
        """Records your agent's turn (see `BrainEngine.reply`)."""
        _require_key(self.public, "reply()")
        body = _reply_body(reply_id, reply_text, is_proactive, pause_hours)
        return await self._request("POST", f"/v1/reply/{_encode_scope_path(scope_id)}", json_body=body, idempotent=False)

    async def experience(
        self,
        scope_id: str,
        reaction: str,
        *,
        intensity: float = 0.5,
        reflection: str | None = None,
        mode_deltas: Mapping[str, float] | None = None,
    ) -> dict[str, Any]:
        """An event in the character's own life (see `BrainEngine.experience`)."""
        _require_key(self.public, "experience()")
        body = _experience_body(reaction, intensity, reflection, mode_deltas)
        return await self._request(
            "POST", f"/v1/experience/{_encode_scope_path(scope_id)}", json_body=body, idempotent=False
        )

    async def claim_proactive_slot(self, scope_id: str, *, intention: str = "event") -> dict[str, Any]:
        """A slot for a message you decided to send yourself (see `BrainEngine.claim_proactive_slot`)."""
        _require_key(self.public, "claim_proactive_slot()")
        body = {"intention": _text("intention", intention, 32).strip()}
        return await self._request(
            "POST", f"/v1/proactive/claim/{_encode_scope_path(scope_id)}", json_body=body, idempotent=False
        )

    async def intentions(self, scope_id: str, *, limit: int = 10) -> list[dict[str, Any]]:
        """The scope's intentions, newest first: what the agent planned to think over."""
        _require_key(self.public, "intentions()")
        res = await self._request("GET", f"/v1/intentions/{_encode_scope_path(scope_id)}?limit={max(1, min(50, int(limit)))}")
        return list(res.get("intentions", []))

    async def claim_intention(self, scope_id: str, *, run_ttl_minutes: int = 15) -> dict[str, Any] | None:
        """Takes the next planned intention into work, or None. Finish it with `complete_intention`."""
        _require_key(self.public, "claim_intention()")
        res = await self._request(
            "POST",
            f"/v1/intentions/claim/{_encode_scope_path(scope_id)}",
            json_body={"run_ttl_minutes": max(1, min(120, int(run_ttl_minutes)))},
            idempotent=False,
        )
        intention = res.get("intention")
        return dict(intention) if intention else None

    async def complete_intention(
        self,
        scope_id: str,
        intention_id: str,
        *,
        result: Mapping[str, Any] | None = None,
        status: str = "completed",
        reason: str | None = None,
    ) -> bool:
        """Closes an active intention of this scope. False if it is unknown, someone else's or already closed."""
        _require_key(self.public, "complete_intention()")
        body = _complete_body(intention_id, status, result, reason)
        try:
            await self._request(
                "POST", f"/v1/intentions/complete/{_encode_scope_path(scope_id)}", json_body=body, idempotent=True
            )
        except BrainHTTPError as exc:
            if exc.status_code == 404:
                return False
            raise
        return True

    async def open_expectation(
        self,
        scope_id: str,
        *,
        expectation_id: str,
        key: str,
        source_event_id: str,
        prediction: float | None = None,
        delivered_reply_id: str | None = None,
    ) -> dict[str, Any]:
        """Record an expectation (see `BrainEngine.open_expectation`).

        Pass delivered_reply_id only after confirmed delivery. An accepted reply() alone
        does not confirm delivery.
        """
        _require_key(self.public, "open_expectation()")
        body = _open_expectation_body(
            expectation_id, key, source_event_id, prediction, delivered_reply_id
        )
        return await self._request(
            "POST",
            f"/v1/expectations/open/{_encode_scope_path(scope_id)}",
            json_body=body,
            idempotent=False,
        )

    async def resolve_expectation(
        self,
        scope_id: str,
        *,
        expectation_id: str,
        outcome_event_id: str,
        outcome: str,
    ) -> dict[str, Any]:
        """Report the observed outcome (see `BrainEngine.resolve_expectation`)."""
        _require_key(self.public, "resolve_expectation()")
        body = _resolve_expectation_body(expectation_id, outcome_event_id, outcome)
        return await self._request(
            "POST",
            f"/v1/expectations/resolve/{_encode_scope_path(scope_id)}",
            json_body=body,
            idempotent=False,
        )

    async def expectations(self, scope_id: str) -> dict[str, Any]:
        """Read the expectation state for this scope."""
        _require_key(self.public, "expectations()")
        return await self._request("GET", f"/v1/expectations/{_encode_scope_path(scope_id)}")

    async def clear_expectations(self, scope_id: str) -> dict[str, Any]:
        """Delete this scope's expectations, goals and scene memory without retrying."""
        _require_key(self.public, "clear_expectations()")
        return await self._request(
            "DELETE", f"/v1/expectations/{_encode_scope_path(scope_id)}", idempotent=False
        )

    async def scene_memory(self, scope_id: str) -> dict[str, Any]:
        """Read this observer's facts, alias candidates and unconfirmed leads."""
        _require_key(self.public, "scene_memory()")
        return await self._request("GET", f"/v1/scene/{_encode_scope_path(scope_id)}")

    async def observe_scene(
        self,
        scope_id: str,
        *,
        event_id: str,
        source: str,
        facts: list[dict[str, str | None]],
    ) -> dict[str, Any]:
        """Attach evidence to the latest ingested event (see `BrainEngine.observe_scene`)."""
        _require_key(self.public, "observe_scene()")
        return await self._request(
            "POST",
            f"/v1/scene/{_encode_scope_path(scope_id)}",
            json_body=_scene_body(event_id, source, facts),
            idempotent=False,
        )

    async def goals(self, scope_id: str) -> dict[str, Any]:
        """Read the goal state and history for this scope."""
        _require_key(self.public, "goals()")
        return await self._request("GET", f"/v1/goals/{_encode_scope_path(scope_id)}")

    async def consider_goals(
        self,
        scope_id: str,
        *,
        event_id: str,
        tick: int,
        opportunities: list[dict[str, Any]],
        effect_command_id: str | None = None,
    ) -> dict[str, Any]:
        """Evaluate the current observation without executing a step.

        Supply effect_command_id only if the environment confirms the command caused this change.
        """
        _require_key(self.public, "consider_goals()")
        return await self._request(
            "POST",
            f"/v1/goals/consider/{_encode_scope_path(scope_id)}",
            json_body=_goal_body(event_id, tick, opportunities, effect_command_id),
            idempotent=False,
        )

    async def claim_goal(
        self,
        scope_id: str,
        *,
        goal_id: str,
        event_id: str,
        tick: int,
        opportunities: list[dict[str, Any]],
    ) -> dict[str, Any]:
        """Recheck the current world before claiming one step for an existing goal."""
        _require_key(self.public, "claim_goal()")
        body = _goal_body(event_id, tick, opportunities)
        body["goal_id"] = _expectation_id("goal_id", goal_id)
        return await self._request(
            "POST",
            f"/v1/goals/claim/{_encode_scope_path(scope_id)}",
            json_body=body,
            idempotent=False,
        )

    async def record_goal_step(
        self, scope_id: str, *, command_id: str, event_id: str, executed: bool
    ) -> dict[str, Any]:
        """Confirm execution of a command. Its outcome is observed separately."""
        _require_key(self.public, "record_goal_step()")
        return await self._request(
            "POST",
            f"/v1/goals/step/{_encode_scope_path(scope_id)}",
            json_body=_goal_step_body(command_id, event_id, executed),
            idempotent=False,
        )

    # -- player forecast (engine 1.13.0+) -------------------------------------------------

    async def define_forecast_schema(
        self,
        name: str,
        *,
        version: int,
        actions: list[str] | tuple[str, ...],
        features: Mapping[str, list[str] | tuple[str, ...]] | None = None,
        action_renames: Mapping[str, str] | None = None,
        value_renames: Mapping[str, Mapping[str, str]] | None = None,
    ) -> dict[str, Any]:
        """Registers a forecast schema or publishes its next version (see `BrainEngine.define_forecast_schema`)."""
        _require_key(self.public, "define_forecast_schema()")
        body = _forecast_schema_body(version, actions, features, action_renames, value_renames)
        return await self._request("PUT", f"/v1/forecast/schemas/{_schema_name(name)}", json_body=body, idempotent=True)

    async def get_forecast_schema(self, name: str) -> dict[str, Any] | None:
        """The current version of a forecast schema and its version list, or None."""
        _require_key(self.public, "get_forecast_schema()")
        try:
            return await self._request("GET", f"/v1/forecast/schemas/{_schema_name(name)}")
        except BrainHTTPError as exc:
            if exc.status_code == 404:
                return None
            raise

    async def forecast_step(self, name: str, *, observations: Any = (), predict: Any = ()) -> dict[str, Any]:
        """Observed decisions, then forecasts with the bot's zone (see `BrainEngine.forecast_step`)."""
        _require_key(self.public, "forecast_step()")
        body = _forecast_step_body(observations, predict)
        return await self._request("POST", f"/v1/forecast/step/{_schema_name(name)}", json_body=body, idempotent=False)

    async def forget_players(self, name: str, player_ids: list[str] | tuple[str, ...]) -> int:
        """Deletes everything the forecast stores about these players (see `BrainEngine.forget_players`)."""
        _require_key(self.public, "forget_players()")
        ids = [_player(p) for p in player_ids]
        if not ids or len(ids) > FORECAST_MAX_PREDICTIONS:
            raise BrainValidationError(422, f"pass 1-{FORECAST_MAX_PREDICTIONS} player ids.")
        res = await self._request(
            "POST", f"/v1/forecast/forget/{_schema_name(name)}", json_body={"player_ids": ids}, idempotent=True
        )
        return int(res.get("deleted", 0))

    async def forecast_metrics(self, name: str) -> dict[str, Any]:
        """Forecast quality per schema version and the bot's wrong-counter rate."""
        _require_key(self.public, "forecast_metrics()")
        return await self._request("GET", f"/v1/forecast/metrics/{_schema_name(name)}")

    async def learning_status(self, scope_id: str) -> dict[str, Any]:
        """Returns the self-learning state of `scope_id` (see `BrainEngine.learning_status`)."""
        _require_key(self.public, "learning_status()")
        return await self._request("GET", f"/v1/learning/{_encode_scope_path(scope_id)}")

    async def live_connectome(self, scope_id: str = SANDBOX_SCOPE) -> dict[str, Any]:
        _check_public_scope(self.public, scope_id, "live_connectome()")
        prefix = "/neuro-studio/api/live" if self.public else "/v1/neuro/live"
        return await self._request("GET", f"{prefix}/{_encode_scope_path(scope_id)}")

    async def sandbox_pulse(
        self,
        *,
        scope_id: str = SANDBOX_SCOPE,
        action: str = "pulse",
        stimuli: dict[str, float] | None = None,
        reward_signal: float = 0.8,
    ) -> dict[str, Any]:
        _check_public_scope(self.public, scope_id, "sandbox_pulse()")
        return await self._request(
            "POST",
            "/neuro-studio/api/sandbox-pulse" if self.public else "/v1/neuro/sandbox-pulse",
            json_body=_build_pulse_body(scope_id, action, stimuli, reward_signal),
            idempotent=False,
        )

    async def sandbox_bus(
        self,
        *,
        scope_id: str = SANDBOX_SCOPE,
        extra: dict[str, Any] | None = None,
    ) -> dict[str, Any]:
        """Executes the deterministic 5-hop SubAgentBus chain and records SHA-256 receipts."""
        body = _build_bus_body(self.public, scope_id, extra)
        return await self._request(
            "POST",
            "/neuro-studio/api/sandbox-bus" if self.public else "/v1/neuro/sandbox-bus",
            json_body=body,
            idempotent=False,
        )

    async def drydock_eval(self, payload: dict[str, Any]) -> dict[str, Any]:
        return await self._request("POST", "/v1/neuro/drydock-eval", json_body=payload, idempotent=True)
