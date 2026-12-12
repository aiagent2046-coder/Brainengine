"""Run python examples/npc_initiative.py with the matching SDK and core (cloud extra).

The engine learns demand, selects a goal and persists it across restarts. The game
reports the shelf and available recipes, executes a claimed step and verifies stock.
Each scope simulates an independent visit. No external services are needed.
"""

from __future__ import annotations

import asyncio
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any

from brainengine import AsyncBrainEngine

if __package__:
    from .relationship_expectations import local_server
else:
    from relationship_expectations import local_server


KEYS = ["asks-1", "asks-2", "asks-3"]  # One observation per shelf position.


@dataclass
class Tavern:
    scope: str
    stock: int = 1
    tick: int = 8
    herbs: int = 2
    coins: int = 1
    receipts: dict[str, str] = field(default_factory=dict)

    def opportunities(self) -> list[dict[str, Any]]:
        actions = []
        if self.herbs:
            actions.append({"name": "brew", "cost": 1.0, "limit": self.herbs})
        if self.coins:
            actions.append({"name": "trade", "cost": 1.25, "limit": self.coins})
        return [
            {
                "metric": "stock",
                "level": self.stock,
                "keys": KEYS,
                "value": 2.0,  # Mira's preference for satisfying one more request.
                "deadline": 18,  # Visit time.
                "actions": actions,
            }
        ]

    def supply(self, command_id: str, method: str) -> None:
        """One command can spend a resource only once, even on redelivery."""
        if command_id in self.receipts:
            if self.receipts[command_id] != method:
                raise ValueError("Conflicting command")
            return
        if self.stock >= len(KEYS):
            raise ValueError("Shelf full")
        if method == "brew" and self.herbs:
            self.herbs -= 1
        elif method == "trade" and self.coins:
            self.coins -= 1
        else:
            raise ValueError("Unavailable recipe")
        self.stock += 1
        self.tick += 1
        self.receipts[command_id] = method


async def remember(
    brain: AsyncBrainEngine, scope: str, requests: tuple[int, ...], first_visit: int = 0
) -> None:
    # Count requests, even if Mira could not supply them.
    for visit, count in enumerate(requests, first_visit):
        start, end = f"arrival-{visit}", f"closed-{visit}"
        await brain.ingest(scope, "Guest arrived", event_id=start, reaction="neutral")
        for n, key in enumerate(KEYS, 1):
            await brain.open_expectation(
                scope, expectation_id=f"{visit}-{n}", key=key, source_event_id=start
            )
        await brain.ingest(scope, f"Requested {count} doses", event_id=end, reaction="neutral")
        for n in range(1, len(KEYS) + 1):
            await brain.resolve_expectation(
                scope,
                expectation_id=f"{visit}-{n}",
                outcome_event_id=end,
                outcome="occurred" if count >= n else "did_not_occur",
            )


async def observe(
    brain: AsyncBrainEngine, world: Tavern, event: str, effect_command_id: str | None = None
) -> dict[str, Any]:
    await brain.ingest(world.scope, "Shelf inspected", event_id=event, reaction="neutral")
    return await brain.consider_goals(
        world.scope,
        event_id=event,
        tick=world.tick,
        opportunities=world.opportunities(),
        effect_command_id=effect_command_id,
    )


async def step(brain: AsyncBrainEngine, world: Tavern) -> dict[str, Any]:
    scope = world.scope
    goal = (await brain.goals(scope))["active"]
    world.tick += 1
    event = f"check-{world.tick}"
    await brain.ingest(scope, "Recipes checked", event_id=event, reaction="neutral")
    result = await brain.claim_goal(
        scope,
        goal_id=goal["goal_id"],
        event_id=event,
        tick=world.tick,
        opportunities=world.opportunities(),
    )
    command = result["command"]
    if not command:
        return result

    command_id, method = command["command_id"], command["action"]
    world.supply(command_id, method)
    world.supply(command_id, method)  # A retry must not consume another herb or coin.
    receipt = f"receipt-{world.tick}"
    await brain.ingest(scope, "Recipe executed", event_id=receipt, reaction="neutral")
    await brain.record_goal_step(scope, command_id=command_id, event_id=receipt, executed=True)
    # The receipt confirms a step. A separate inventory reading verifies its effect.
    return await observe(brain, world, f"inventory-{world.tick}", command_id)


async def replay(folder: Path) -> None:
    database = folder / "visits.db"
    visits = {"mira:a": 2, "mira:b": 1, "mira:c": 3, "mira:trade": 2, "mira:bran": 2, "mira:d": 2}
    async with local_server(database) as brain:
        for scope, count in visits.items():
            await remember(brain, scope, (count, count))
            for n in range(25):
                await brain.ingest(
                    scope, "Weather update", event_id=f"weather-{n}", reaction="neutral"
                )

    # Every shelf starts with one dose. The only difference is the request history.
    async with local_server(database) as brain:
        for scope, count in visits.items():
            world = Tavern(scope)
            decision = await observe(brain, world, "evening")
            assert decision["command"] is None and world == Tavern(scope)
            goal = decision["active"]
            if count == 1:
                assert goal is None
            else:
                assert goal["target"] == count and goal["first_step"] == "brew"
                assert goal["evidence"] and goal["deadline"] == 18
            print(scope, "target", goal["target"] if goal else "wait")

    # Reopen the engine before any action. Only its SQLite data carries the goals.
    async with local_server(database) as brain:
        for world, methods in (
            (Tavern("mira:a"), ["brew"]),
            (Tavern("mira:c"), ["brew", "brew"]),
            (Tavern("mira:trade", herbs=0), ["trade"]),  # Herbs ran out overnight.
            (Tavern("mira:bran", stock=2), []),  # Bran got there first.
        ):
            stock, herbs, coins = world.stock, world.herbs, world.coins
            result = await step(brain, world)
            if result["active"]:
                result = await step(brain, world)
            assert result["active"] is None
            assert result["status"] == ("fulfilled" if methods else "satisfied")
            assert list(world.receipts.values()) == methods
            assert world.stock == stock + len(methods)
            assert world.herbs == herbs - methods.count("brew")
            assert world.coins == coins - methods.count("trade")
            print(world.scope, result["status"], methods, "stock", world.stock)

        # Later observations can reverse either decision before a command is issued.
        await remember(brain, "mira:b", (2, 2, 2), first_visit=2)
        rising = await observe(brain, Tavern("mira:b", tick=9), "rise")
        assert rising["active"]["target"] == 2
        await remember(brain, "mira:d", (1, 1), first_visit=2)
        fading = Tavern("mira:d")
        revised = await step(brain, fading)
        assert revised["active"] is None and not fading.receipts
        print("New demand: b prepares a second dose, d waits.")

        for scope in visits:
            await brain.clear_expectations(scope)
            cleared = await brain.goals(scope)
            assert cleared["active"] is None and not cleared["history"]
            control = await observe(brain, Tavern(scope), "control")
            assert control["active"] is None
        print("Demand history cleared. All visits now lead to waiting.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(replay(Path(tmp)))
