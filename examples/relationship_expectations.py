"""Offline replay with the matching BrainEngine core (cloud extra, Python 3.11+).

Run 'python examples/relationship_expectations.py' with both projects installed.
Uses a temporary SQLite file and an in-process HTTP server. No external requests.
"""

from __future__ import annotations

import asyncio
import tempfile
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager
from datetime import datetime, timezone
from pathlib import Path

import httpx
from kristina_brain import AsyncSQLiteStateStore, FixedClock, create_control_plane_app

from brainengine import AsyncBrainEngine, rank_choices

KEY = "partner_signs_in"
# Values for the NEXT shift if this partner shows up or misses it.
# These belong to the example's game rules and are identical across histories.
UTILITIES = {"reserve_pair": (4.0, -4.0), "solo": (0.0, 0.0)}


@asynccontextmanager
async def local_server(path: Path) -> AsyncIterator[AsyncBrainEngine]:
    app = create_control_plane_app(
        store=AsyncSQLiteStateStore(path),
        clock=FixedClock(datetime(2026, 1, 1, 12, tzinfo=timezone.utc)),
        api_key="offline-example",
        webhook_url="",
    )
    async with (
        app.router.lifespan_context(app),
        AsyncBrainEngine(
            api_key="offline-example",
            base_url="http://offline.test",
            transport=httpx.ASGITransport(app=app),
        ) as brain,
    ):
        yield brain


async def invite(brain: AsyncBrainEngine, scope: str, n: int) -> float:
    event_id, reply_id = f"request-{n}", f"offer-{n}"
    await brain.ingest(scope, "Partner requests a slot.", event_id=event_id, reaction="neutral")
    reply = await brain.reply(scope, reply_id, "Pair slot offered.")
    assert reply["accepted"]
    # The simulation delivers the offer immediately. A real host waits for delivery.
    result = await brain.open_expectation(
        scope,
        expectation_id=f"shift-{n}",
        key=KEY,
        source_event_id=event_id,
        delivered_reply_id=reply_id,
    )
    return float(result["pending"][0]["prediction"])


async def roster(
    brain: AsyncBrainEngine, scope: str, n: int, attended: bool
) -> tuple[float, float]:
    # The authoritative roster is complete. Missing or incomplete records are unknown.
    event_id = f"roster-{n}"
    await brain.ingest(
        scope,
        f"Shift closed. Partner signed in = {attended}.",
        event_id=event_id,
        reaction="neutral",
    )
    result = await brain.resolve_expectation(
        scope,
        expectation_id=f"shift-{n}",
        outcome_event_id=event_id,
        outcome="occurred" if attended else "did_not_occur",
    )
    return result["beliefs"][KEY]["probability"], result["history"][-1]["prediction_error"]


async def replay(path: Path) -> None:
    histories = {"npc:keeper:p:1": False, "npc:keeper:p:2": True}
    async with local_server(path) as brain:
        for scope, attended in histories.items():
            for n in (1, 2):
                await invite(brain, scope, n)
                await roster(brain, scope, n, attended)
            await invite(brain, scope, 3)
            for n in range(25):
                await brain.ingest(
                    scope, "Weather update.", event_id=f"weather-{n}", reaction="neutral"
                )

    # New engine and new SDK client. Only the database survives.
    async with local_server(path) as brain:
        for scope, attended in histories.items():
            prior = (await brain.expectations(scope))["pending"][0]["prediction"]
            probability, error = await roster(brain, scope, 3, True)
            best, _ = rank_choices(probability, UTILITIES)[0]
            print(
                f"{scope}  prior={prior:.2f}  error={error:+.2f}  p={probability:.2f}  next={best}"
            )
            assert (prior, error, probability, best) == (
                (0.75, 0.25, 0.8, "reserve_pair") if attended else (0.25, 0.75, 0.4, "solo")
            )
        # Later evidence can reverse the decision for the first partner.
        scope = "npc:keeper:p:1"
        for n in (4, 5):
            await invite(brain, scope, n)
            probability, _ = await roster(brain, scope, n, True)
        best, _ = rank_choices(probability, UTILITIES)[0]
        assert probability == 4 / 7 and best == "reserve_pair"
        print(f"{scope}  two more sign-ins  p={probability:.2f}  next={best}")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as folder:
        asyncio.run(replay(Path(folder) / "memory.db"))
