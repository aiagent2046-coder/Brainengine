"""Server-side NPC gateway: keeps the `be_live_...` key on your game backend.

Game clients (Unity, Unreal, web) must never hold a BrainEngine API key: anything shipped
in a build can be extracted, and the key grants access to every scope and the quota of
your tenant. Instead, the client calls your own backend with the player's game session,
and the backend forwards a narrow set of NPC operations through `NpcGateway`:

    brain = AsyncBrainEngine(api_key=os.environ["BRAINENGINE_API_KEY"])
    gateway = NpcGateway(brain, allowed_npcs={"tor_guard", "mira_healer"})
    result = await gateway.player_event(player_id, "tor_guard", "Player slaps the guard")

The gateway never lets a client choose a scope, call profile/usage/sleep/sandbox
endpoints, or commit an outreach it did not evaluate first.
"""

from __future__ import annotations

import math
import re
import time
import uuid
from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from typing import Any

from .client import (
    AsyncBrainEngine,
    _character_id,
    _forecast_features,
    _game_hour,
    _intensity,
    _reaction,
    _schema_name,
)
from .exceptions import BrainHTTPError, BrainValidationError
from .npc import is_trade_or_upsell_vetoed

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_PLAYER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}$")
_EVENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")
_ACTION_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,39}$")


class GatewayError(Exception):
    """A request the gateway refuses; `status` is the HTTP status to return to the game client."""

    def __init__(self, status: int, message: str) -> None:
        self.status = status
        self.message = message
        super().__init__(f"{status}: {message}")


@dataclass
class _Bucket:
    tokens: float
    updated: float


@dataclass
class NpcGateway:
    """Validated, rate-limited bridge between game clients and BrainEngine Cloud.

    Args:
        brain: an authenticated `AsyncBrainEngine` (created with your server-side key).
        allowed_npcs: NPC ids a client may address; anything else is rejected with 404.
        per_player_memory: when True each player gets their own memory of each NPC
            (`npc:<npc_id>:p:<player_id>`); when False all players share `npc:<npc_id>`.
        max_text_chars: longest player utterance/world event forwarded to the engine.
        rate_per_minute / burst: per-player token bucket applied to every call.
        characters: NPC id -> character id (engine 1.9.0+). Each NPC then answers with its own
            temperament; upload the sheets once with `sync_characters`. NPCs left out use the
            tenant's default character.
        game_clock: returns the game world's hour [0, 24); sent with every call so characters
            with ``"clock": "game"`` sleep when it is night in the game. A per-call
            ``game_hour`` (e.g. from the client) wins over it.
        forecast_schemas: forecast schema names clients may use (engine 1.13.0+). Player
            decisions are buffered here and sent in batches: `forecast_next` flushes them
            together with its forecast, and a full buffer (``forecast_batch_size``) or
            `flush_decisions` sends them on their own.
    """

    brain: AsyncBrainEngine
    allowed_npcs: Iterable[str]
    per_player_memory: bool = False
    max_text_chars: int = 500
    rate_per_minute: float = 30.0
    burst: int = 10
    clock: Callable[[], float] = time.monotonic
    characters: Mapping[str, str] | None = None
    game_clock: Callable[[], float] | None = None
    forecast_schemas: Iterable[str] = ()
    forecast_batch_size: int = 50
    _allowed: frozenset[str] = field(init=False, repr=False)
    _buckets: dict[str, _Bucket] = field(init=False, repr=False, default_factory=dict)
    _forecast_allowed: frozenset[str] = field(init=False, repr=False)
    _decisions: dict[str, list[dict[str, Any]]] = field(init=False, repr=False, default_factory=dict)

    def __post_init__(self) -> None:
        if self.brain.public:
            raise ValueError("NpcGateway needs an authenticated AsyncBrainEngine, not public=True.")
        allowed = frozenset(self.allowed_npcs)
        bad = sorted(n for n in allowed if not _ID_RE.match(n))
        if not allowed or bad:
            raise ValueError(f"allowed_npcs must be non-empty lowercase ids ([a-z0-9_-]); invalid: {bad}")
        self._allowed = allowed
        if isinstance(self.burst, bool) or not isinstance(self.burst, int) or self.burst < 1:
            raise ValueError(f"burst must be an integer >= 1, got {self.burst!r}.")
        rate = self.rate_per_minute
        if isinstance(rate, bool) or not isinstance(rate, (int, float)) or not (math.isfinite(rate) and rate > 0):
            raise ValueError(f"rate_per_minute must be a finite number > 0, got {rate!r}.")
        mapping = dict(self.characters or {})
        unknown = sorted(set(mapping) - allowed)
        if unknown:
            raise ValueError(f"characters name NPCs outside allowed_npcs: {unknown}")
        for npc_id, character_id in mapping.items():
            try:
                _character_id(character_id)
            except BrainValidationError as exc:
                raise ValueError(f"characters[{npc_id!r}]: {exc.detail}") from exc
        self.characters = mapping
        schemas = frozenset(self.forecast_schemas)
        for name in schemas:
            try:
                _schema_name(name)
            except BrainValidationError as exc:
                raise ValueError(f"forecast_schemas: {exc.detail}") from exc
        self._forecast_allowed = schemas
        size = self.forecast_batch_size
        if isinstance(size, bool) or not isinstance(size, int) or not 1 <= size <= 500:
            raise ValueError(f"forecast_batch_size must be an integer in [1, 500], got {size!r}.")

    # -- validation -------------------------------------------------------------------

    def _scope(self, player_id: str, npc_id: str) -> str:
        if not _PLAYER_RE.match(player_id or ""):
            raise GatewayError(401, "Unknown player session.")
        if npc_id not in self._allowed:
            raise GatewayError(404, "Unknown NPC.")
        self._take_token(player_id)
        return f"npc:{npc_id}:p:{player_id}" if self.per_player_memory else f"npc:{npc_id}"

    def _take_token(self, player_id: str) -> None:
        now = self.clock()
        bucket = self._buckets.get(player_id)
        if bucket is None:
            if len(self._buckets) > 50_000:  # bound memory under many distinct players
                self._buckets.clear()
            bucket = self._buckets[player_id] = _Bucket(tokens=float(self.burst), updated=now)
        bucket.tokens = min(float(self.burst), bucket.tokens + (now - bucket.updated) * self.rate_per_minute / 60.0)
        bucket.updated = now
        if bucket.tokens < 1.0:
            raise GatewayError(429, "Too many NPC requests; slow down.")
        bucket.tokens -= 1.0

    def _text(self, text: str) -> str:
        cleaned = (text or "").strip()
        if not cleaned:
            raise GatewayError(400, "Empty text.")
        if len(cleaned) > self.max_text_chars:
            raise GatewayError(413, f"Text longer than {self.max_text_chars} characters.")
        return cleaned

    @staticmethod
    def _event_id(player_id: str, npc_id: str, client_event_id: str | None) -> str:
        if not client_event_id:  # Unity JsonUtility sends "" for null strings
            return f"g:{npc_id}:{player_id}:{uuid.uuid4().hex[:20]}"
        if not _EVENT_RE.match(client_event_id):
            raise GatewayError(400, "Invalid event id.")
        # Namespaced by player and NPC so one client cannot replay or collide with another's events.
        return f"g:{npc_id}:{player_id}:{client_event_id}"

    def _character_args(self, npc_id: str, game_hour: float | None) -> dict[str, Any]:
        hour = game_hour if game_hour is not None else (self.game_clock() if self.game_clock else None)
        args: dict[str, Any] = {}
        if hour is not None:
            try:
                args["game_hour"] = _game_hour(hour)
            except BrainValidationError as exc:
                raise GatewayError(400, "Invalid game hour.") from exc
        character_id = (self.characters or {}).get(npc_id)
        if character_id is not None:
            args["character_id"] = character_id
        return args

    # -- operations ---------------------------------------------------------------------

    async def sync_characters(self, sheets: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
        """Uploads character sheets (character id -> sheet), e.g. once at server start.
        Returns each character's revision."""
        revisions: dict[str, int] = {}
        for character_id, sheet in sheets.items():
            res = await self.brain.set_character(character_id, sheet)
            revisions[character_id] = int(res.get("rev", 0))
        return revisions

    async def player_event(
        self,
        player_id: str,
        npc_id: str,
        text: str,
        *,
        environment_cue: str | None = None,
        client_event_id: str | None = None,
        game_hour: float | None = None,
        reaction: str | None = None,
        intensity: float | None = None,
    ) -> dict[str, Any]:
        """Feeds a player interaction or world event into the NPC's memory.

        ``reaction`` (one of `REACTIONS`) and ``intensity`` in [0, 1] are what move the NPC's
        mood: the cloud does not read ``text``. Map your game events to them, e.g. an attack
        to ``"frustration"``, a gift to ``"warmth"``. Without a reaction the event is neutral.
        """
        scope = self._scope(player_id, npc_id)
        character = self._character_args(npc_id, game_hour)
        feeling: dict[str, Any] = {}
        try:
            if reaction is not None:
                feeling["reaction"] = _reaction(reaction)
            if intensity is not None:
                feeling["intensity"] = _intensity(intensity)
        except BrainValidationError as exc:
            raise GatewayError(400, exc.detail) from exc
        cue = None
        if environment_cue is not None:
            cue = environment_cue.strip()[:64] or None
        res = await self.brain.ingest(
            scope,
            self._text(text),
            event_id=self._event_id(player_id, npc_id, client_event_id),
            environment_cue=cue,
            **feeling,
            **character,
        )
        pacing = res.get("response_pacing") or {}
        return {
            "npc_id": npc_id,
            "accepted": bool(res.get("event_applied", True)),
            "delay_seconds": pacing.get("delay_seconds"),
            "verbosity_hint": pacing.get("verbosity_hint"),
        }

    async def evaluate_bark(self, player_id: str, npc_id: str, *, game_hour: float | None = None) -> dict[str, Any]:
        """Asks whether the NPC should speak unprompted now. Evaluates only; commits nothing."""
        scope = self._scope(player_id, npc_id)
        character = self._character_args(npc_id, game_hour)
        tick = await self.brain.heartbeat(scope, commit_proactive_send=False, **character)
        decision = tick.get("effective_decision") or {}
        live = await self.brain.live_connectome(scope)
        return {
            "npc_id": npc_id,
            "should_bark": decision.get("action") == "message",
            "intention": decision.get("intention"),
            "trade_vetoed": is_trade_or_upsell_vetoed(live),
        }

    async def commit_bark(self, player_id: str, npc_id: str, *, game_hour: float | None = None) -> dict[str, Any]:
        """Call after the NPC actually played its bark: starts the cooldown in the engine."""
        scope = self._scope(player_id, npc_id)
        character = self._character_args(npc_id, game_hour)
        tick = await self.brain.heartbeat(scope, commit_proactive_send=True, **character)
        decision = tick.get("effective_decision") or {}
        return {"npc_id": npc_id, "committed": decision.get("action") == "message"}

    # -- player forecast (engine 1.13.0+) ---------------------------------------------------

    def _forecast_schema(self, player_id: str, schema: str) -> None:
        if not _PLAYER_RE.match(player_id or ""):
            raise GatewayError(401, "Unknown player session.")
        if schema not in self._forecast_allowed:
            raise GatewayError(404, "Unknown forecast schema.")

    @staticmethod
    def _features(features: Mapping[str, Any] | None) -> dict[str, Any] | None:
        try:
            return _forecast_features(features)
        except BrainValidationError as exc:
            raise GatewayError(400, exc.detail) from exc

    async def sync_forecast_schemas(self, definitions: Mapping[str, Mapping[str, Any]]) -> dict[str, int]:
        """Registers forecast schemas (name -> ``define_forecast_schema`` arguments), e.g. once
        at server start. Re-sending an unchanged version is a no-op. Returns each version."""
        versions: dict[str, int] = {}
        for name, definition in definitions.items():
            res = await self.brain.define_forecast_schema(name, **dict(definition))
            versions[name] = int(res.get("version", 0))
        return versions

    async def record_decision(
        self, player_id: str, schema: str, action: str, *, features: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """Buffers one decision the player actually made (cheap: no network call unless the
        buffer is full). Record decisions in the order they happened."""
        self._forecast_schema(player_id, schema)
        if not isinstance(action, str) or not _ACTION_RE.match(action):
            raise GatewayError(400, "Invalid action.")
        entry: dict[str, Any] = {"player_id": player_id, "action": action}
        feats = self._features(features)
        if feats is not None:
            entry["features"] = feats
        buffer = self._decisions.setdefault(schema, [])
        buffer.append(entry)
        if len(buffer) >= self.forecast_batch_size:
            await self.flush_decisions(schema)
            return {"buffered": 0, "flushed": True}
        return {"buffered": len(buffer), "flushed": False}

    async def _step(self, schema: str, predict: list[dict[str, Any]]) -> dict[str, Any]:
        # The buffer is taken before the call: a failed call drops these decisions rather than
        # risk applying them twice (the step endpoint is not idempotent).
        observations = self._decisions.pop(schema, [])
        try:
            return await self.brain.forecast_step(schema, observations=observations, predict=predict)
        except BrainValidationError as exc:
            raise GatewayError(400, exc.detail) from exc

    async def flush_decisions(self, schema: str | None = None) -> int:
        """Sends buffered decisions without asking for a forecast (call it periodically and
        on shutdown). Returns how many decisions were sent."""
        sent = 0
        for name in [schema] if schema is not None else list(self._decisions):
            if self._decisions.get(name):
                res = await self._step(name, [])
                sent += int(res.get("observed", 0))
        return sent

    async def forecast_next(
        self, player_id: str, schema: str, *, features: Mapping[str, Any] | None = None
    ) -> dict[str, Any]:
        """Flushes buffered decisions, then forecasts this player's next decision.

        Returns ``top_action``, ``top_probability``, ``probabilities`` and the bot's
        ``zone``: ``"counter"`` (commit to your counter of ``top_action``), ``"mixed"``
        (hedge) or ``"default"``. Rate-limited per player like every NPC call.
        """
        self._forecast_schema(player_id, schema)
        self._take_token(player_id)
        request: dict[str, Any] = {"player_id": player_id}
        feats = self._features(features)
        if feats is not None:
            request["features"] = feats
        res = await self._step(schema, [request])
        prediction = (res.get("predictions") or [{}])[0]
        return {
            "schema": schema,
            "top_action": prediction.get("top_action"),
            "top_probability": prediction.get("top_probability"),
            "probabilities": prediction.get("probabilities") or {},
            "zone": prediction.get("zone", "default"),
        }

    async def forget_player(self, player_id: str) -> int:
        """Deletes what every allowed forecast schema stores about this player (and drops
        their buffered decisions). Returns how many stored records were deleted."""
        if not _PLAYER_RE.match(player_id or ""):
            raise GatewayError(401, "Unknown player session.")
        deleted = 0
        for name in sorted(self._forecast_allowed):
            self._decisions[name] = [d for d in self._decisions.get(name, []) if d["player_id"] != player_id]
            try:
                deleted += await self.brain.forget_players(name, [player_id])
            except BrainHTTPError as exc:
                if exc.status_code != 404:  # schema never registered: nothing stored
                    raise
        return deleted
