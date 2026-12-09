"""Reference game backend for `BrainEngineNpcClient.cs` (FastAPI).

The BrainEngine key lives ONLY here, in the server environment. Unity clients send the
player's own game session token; this backend resolves it to a player id and forwards a
narrow, validated set of NPC operations through `NpcGateway`.

    pip install "brainengine-sdk" fastapi uvicorn
    export BRAINENGINE_API_KEY=be_live_...      # server side only, never in the game build
    uvicorn game_backend:app --port 8000

Replace `current_player` with your real session check (Steam ticket, PlayFab, JWT, ...).
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import Depends, FastAPI, Header, HTTPException, Request
from fastapi.responses import JSONResponse
from pydantic import BaseModel, Field

from brainengine import AsyncBrainEngine, BrainEngineError, GatewayError, NpcGateway

TAVERN_NPCS = {"bran_blacksmith", "mira_healer", "tor_guard"}

# One character per NPC (engine 1.9.0+): same brain architecture, different temperaments.
# Sheets are partial profiles; anything missing comes from your tenant's __default__ character.
CHARACTERS = {
    "gruff_artisan": {
        "template": "game_npc",
        "traits": {"extraversion": 0.35, "agreeableness": 0.3, "conscientiousness": 0.85},
        "proactive_threshold": 0.8,
        "clock": "game",
    },
    "kind_healer": {
        "template": "game_npc",
        "traits": {"extraversion": 0.7, "agreeableness": 0.95, "neuroticism": 0.35},
        "proactive_threshold": 0.45,
        "clock": "game",
    },
    "stern_guard": {
        "template": "game_npc",
        "traits": {"extraversion": 0.2, "agreeableness": 0.25, "neuroticism": 0.6, "conscientiousness": 0.95},
        "proactive_threshold": 0.9,
        "night_hours": [2, 5],  # the night watch sleeps late and little
        "clock": "game",
    },
}
NPC_CHARACTERS = {"bran_blacksmith": "gruff_artisan", "mira_healer": "kind_healer", "tor_guard": "stern_guard"}

state: dict[str, NpcGateway] = {}


@asynccontextmanager
async def lifespan(_app: FastAPI) -> AsyncIterator[None]:
    brain = AsyncBrainEngine(api_key=os.environ["BRAINENGINE_API_KEY"])
    gateway = NpcGateway(brain, allowed_npcs=TAVERN_NPCS, per_player_memory=True, characters=NPC_CHARACTERS)
    await gateway.sync_characters(CHARACTERS)  # idempotent: safe on every start
    state["gateway"] = gateway
    try:
        yield
    finally:
        await brain.aclose()


app = FastAPI(lifespan=lifespan)


@app.exception_handler(BrainEngineError)
async def brain_unavailable(_request: Request, _exc: BrainEngineError) -> JSONResponse:
    # Do not leak upstream details (quota, auth, tenant info) to game clients.
    return JSONResponse(status_code=502, content={"detail": "NPC brain temporarily unavailable"})


async def current_player(authorization: str | None = Header(default=None)) -> str:
    """Resolve the game session token to a player id. DEMO ONLY: replace with real auth."""
    token = (authorization or "").removeprefix("Bearer ").strip()
    if not token:
        raise HTTPException(status_code=401, detail="Missing game session")
    if token.startswith("be_live_"):
        raise HTTPException(status_code=400, detail="Never send BrainEngine keys from the client")
    # Real backends look the token up in their session store and return the stored player id.
    # Never use the raw token as the id: player ids end up in BrainEngine scope ids, storage and logs.
    return hashlib.sha256(token.encode()).hexdigest()[:32]


class EventIn(BaseModel):
    text: str = Field(max_length=2000)
    environment_cue: str | None = None
    event_id: str | None = None
    # The game world's hour [0, 24); Unity's JsonUtility cannot send null, so < 0 means "not set".
    game_hour: float = -1.0
    # How the event feels to the NPC (brainengine.REACTIONS); the cloud does not read `text`.
    # JsonUtility sends "" for a null string and -1 for an unset intensity.
    reaction: str = ""
    intensity: float = -1.0


class BarkIn(BaseModel):
    game_hour: float = -1.0


def _hour(value: float) -> float | None:
    return value if value >= 0 else None


def _gateway() -> NpcGateway:
    return state["gateway"]


def _fail(exc: GatewayError) -> HTTPException:
    return HTTPException(status_code=exc.status, detail=exc.message)


@app.post("/npc/{npc_id}/events")
async def npc_event(npc_id: str, body: EventIn, player: str = Depends(current_player)) -> dict[str, object]:
    try:
        return await _gateway().player_event(
            player,
            npc_id,
            body.text,
            environment_cue=body.environment_cue,
            client_event_id=body.event_id,
            game_hour=_hour(body.game_hour),
            reaction=body.reaction or None,
            intensity=body.intensity if body.intensity >= 0 else None,
        )
    except GatewayError as exc:
        raise _fail(exc) from exc


@app.post("/npc/{npc_id}/bark/evaluate")
async def npc_bark_evaluate(
    npc_id: str, body: BarkIn | None = None, player: str = Depends(current_player)
) -> dict[str, object]:
    try:
        return await _gateway().evaluate_bark(player, npc_id, game_hour=_hour((body or BarkIn()).game_hour))
    except GatewayError as exc:
        raise _fail(exc) from exc


@app.post("/npc/{npc_id}/bark/commit")
async def npc_bark_commit(
    npc_id: str, body: BarkIn | None = None, player: str = Depends(current_player)
) -> dict[str, object]:
    try:
        return await _gateway().commit_bark(player, npc_id, game_hour=_hour((body or BarkIn()).game_hour))
    except GatewayError as exc:
        raise _fail(exc) from exc
