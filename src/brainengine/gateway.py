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
from collections.abc import Callable, Iterable
from dataclasses import dataclass, field
from typing import Any

from .client import AsyncBrainEngine
from .npc import is_trade_or_upsell_vetoed

_ID_RE = re.compile(r"^[a-z0-9][a-z0-9_-]{0,47}$")
_PLAYER_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.@-]{0,63}$")
_EVENT_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.:-]{0,63}$")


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
    """

    brain: AsyncBrainEngine
    allowed_npcs: Iterable[str]
    per_player_memory: bool = False
    max_text_chars: int = 500
    rate_per_minute: float = 30.0
    burst: int = 10
    clock: Callable[[], float] = time.monotonic
    _allowed: frozenset[str] = field(init=False, repr=False)
    _buckets: dict[str, _Bucket] = field(init=False, repr=False, default_factory=dict)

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

    # -- operations ---------------------------------------------------------------------

    async def player_event(
        self,
        player_id: str,
        npc_id: str,
        text: str,
        *,
        environment_cue: str | None = None,
        client_event_id: str | None = None,
    ) -> dict[str, Any]:
        """Feeds a player interaction or world event into the NPC's memory."""
        scope = self._scope(player_id, npc_id)
        cue = None
        if environment_cue is not None:
            cue = environment_cue.strip()[:64] or None
        res = await self.brain.ingest(
            scope,
            self._text(text),
            event_id=self._event_id(player_id, npc_id, client_event_id),
            environment_cue=cue,
        )
        pacing = res.get("response_pacing") or {}
        return {
            "npc_id": npc_id,
            "accepted": bool(res.get("event_applied", True)),
            "delay_seconds": pacing.get("delay_seconds"),
            "verbosity_hint": pacing.get("verbosity_hint"),
        }

    async def evaluate_bark(self, player_id: str, npc_id: str) -> dict[str, Any]:
        """Asks whether the NPC should speak unprompted now. Evaluates only; commits nothing."""
        scope = self._scope(player_id, npc_id)
        tick = await self.brain.heartbeat(scope, commit_proactive_send=False)
        decision = tick.get("effective_decision") or {}
        live = await self.brain.live_connectome(scope)
        return {
            "npc_id": npc_id,
            "should_bark": decision.get("action") == "message",
            "intention": decision.get("intention"),
            "trade_vetoed": is_trade_or_upsell_vetoed(live),
        }

    async def commit_bark(self, player_id: str, npc_id: str) -> dict[str, Any]:
        """Call after the NPC actually played its bark: starts the cooldown in the engine."""
        scope = self._scope(player_id, npc_id)
        tick = await self.brain.heartbeat(scope, commit_proactive_send=True)
        decision = tick.get("effective_decision") or {}
        return {"npc_id": npc_id, "committed": decision.get("action") == "message"}
