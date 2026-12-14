"""Run python examples/tavern_memory.py with SDK 0.10+ and core 1.16+ (cloud extra).

Two guests go by Rowan. Three NPCs work independent tables at the same inn.
They remember the same demand for maps, but have different evidence about
their visitor. All requests stay inside the process, using temporary SQLite.
"""

from __future__ import annotations

import asyncio
import tempfile
from pathlib import Path
from typing import Any

from brainengine import AsyncBrainEngine

if __package__:
    from .relationship_expectations import local_server
else:
    from relationship_expectations import local_server


BRAN, MIRA, TOR = "npc:bran:p:7", "npc:mira:p:7", "npc:tor:p:7"
PILOT, GUIDE = "guest-17", "guest-29"
CHARTS = {PILOT: "river-chart", GUIDE: "trail-chart"}
PLACE: dict[str, str | None] = {"subject": "visit-7", "relation": "place", "value": "inn-4"}


def visitor(guest: str) -> dict[str, str | None]:
    return {"subject": "visit-7", "relation": "visitor", "value": guest}


def opportunities(delivered: int = 0) -> list[dict[str, Any]]:
    # The same menu for everyone. The game never picks a method based on the NPC.
    return [
        {
            "metric": "maps-delivered",
            "level": delivered,
            "keys": ["map-requested"],
            "value": 2.0,
            "deadline": 40,
            "actions": [
                {"name": chart, "cost": 1, "limit": 1, "requires": [PLACE, visitor(guest)]}
                for guest, chart in CHARTS.items()
            ],
        }
    ]


async def event(brain: AsyncBrainEngine, scope: str, event_id: str) -> None:
    await brain.ingest(scope, "Tavern update", event_id=event_id, reaction="neutral")


async def prepare(brain: AsyncBrainEngine, scope: str, source: str, guest: str) -> None:
    await event(brain, scope, "last-visit")
    await brain.open_expectation(
        scope, expectation_id="order", key="map-requested", source_event_id="last-visit"
    )
    await event(brain, scope, "order-book")
    await brain.resolve_expectation(
        scope, expectation_id="order", outcome_event_id="order-book", outcome="occurred"
    )

    await event(brain, scope, "register")
    await brain.observe_scene(
        scope,
        event_id="register",
        source="observed",
        facts=[
            PLACE,
            {"subject": PILOT, "relation": "alias", "value": "name-3"},
            {"subject": GUIDE, "relation": "alias", "value": "name-3"},
        ],
    )
    await event(brain, scope, "arrival")
    await brain.observe_scene(scope, event_id="arrival", source=source, facts=[visitor(guest)])
    for n in range(25):
        await event(brain, scope, f"weather-{n}")


async def plan(brain: AsyncBrainEngine, scope: str, tick: int) -> str | None:
    event_id = f"check-{tick}"
    await event(brain, scope, event_id)
    decision = await brain.consider_goals(
        scope, event_id=event_id, tick=tick, opportunities=opportunities()
    )
    assert decision["command"] is None
    choice = decision["active"]["first_step"] if decision["active"] else None
    print(scope, "tick", tick, choice or "wait")
    return choice


async def deliver(brain: AsyncBrainEngine, scope: str, guest: str, pack: dict[str, str]) -> None:
    goal = (await brain.goals(scope))["active"]
    await event(brain, scope, "badge-rechecked")
    claim = await brain.claim_goal(
        scope,
        goal_id=goal["goal_id"],
        event_id="badge-rechecked",
        tick=32,
        opportunities=opportunities(),
    )
    command = claim["command"]
    if not claim["applied"] or not command or command["action"] != CHARTS[guest]:
        raise RuntimeError("No valid command for this guest")

    # The game issues one chart per command. A receipt alone cannot prove delivery.
    pack.setdefault(command["command_id"], command["action"])
    await event(brain, scope, "issued")
    await brain.record_goal_step(
        scope, command_id=command["command_id"], event_id="issued", executed=True
    )
    await event(brain, scope, "pack-inspected")
    result = await brain.consider_goals(
        scope,
        event_id="pack-inspected",
        tick=33,
        opportunities=opportunities(len(pack)),
        effect_command_id=command["command_id"],
    )
    assert result["status"] == "fulfilled" and result["active"] is None
    print(scope, result["status"], guest, list(pack.values()))


async def replay(path: Path) -> None:
    async with local_server(path) as brain:
        await prepare(brain, BRAN, "observed", PILOT)
        await prepare(brain, MIRA, "dream", PILOT)
        await prepare(brain, TOR, "confirmed", GUIDE)

    async with local_server(path) as brain:
        for scope, expected in ((BRAN, "river-chart"), (MIRA, None), (TOR, "trail-chart")):
            memory = await brain.scene_memory(scope)
            assert sorted(memory["aliases"]["name-3"]) == [PILOT, GUIDE]
            assert bool(memory["leads"]) == (scope == MIRA)
            choice = await plan(brain, scope, 30)
            assert choice == expected

        # The guide shows a badge. Mira's dream pointed to the other Rowan.
        await event(brain, MIRA, "badge")
        await brain.observe_scene(
            MIRA, event_id="badge", source="confirmed", facts=[visitor(GUIDE)]
        )
        choice = await plan(brain, MIRA, 31)
        assert choice == "trail-chart"

    async with local_server(path) as brain:
        guide_pack: dict[str, str] = {}
        await deliver(brain, MIRA, GUIDE, guide_pack)
        assert list(guide_pack.values()) == ["trail-chart"]
        await brain.clear_expectations(MIRA)
        memory = await brain.scene_memory(MIRA)
        assert not memory["facts"] and not memory["leads"] and not memory["aliases"]
        control = await plan(brain, MIRA, 34)
        assert control is None
        assert (await brain.goals(BRAN))["active"]["first_step"] == "river-chart"


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(replay(Path(tmp) / "tavern.db"))
