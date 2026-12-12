"""Offline experiment. Run python -m examples.npc_initiative with the matching
core (cloud extra) and SDK installed. Uses the server from relationship_expectations.py.

The core learns demand. This example derives a stock goal in the game, saves it,
then checks the inventory again before it lets Mira act. One guest per simulation.
"""

from __future__ import annotations

import asyncio
import json
import tempfile
from dataclasses import asdict, dataclass, field
from pathlib import Path

from brainengine import AsyncBrainEngine, rank_choices

if __package__:
    from .relationship_expectations import local_server
else:
    from relationship_expectations import local_server


CAPACITY = 3
# Each recipe spends one unit of a different resource to supply one dose.
COST = {"brew": 1.0, "trade": 1.25}


@dataclass
class Tavern:
    scope: str
    stock: int = 1
    tick: int = 8
    arrival: int | None = 18
    herbs: int = 2
    coins: int = 1
    receipts: dict[str, str] = field(default_factory=dict)

    def supply(self, command: str, method: str) -> None:
        """Supply one dose in a game tick. Retried commands cost nothing."""
        if command in self.receipts:
            return
        if self.stock >= CAPACITY:
            raise ValueError("Shelf full")
        if method == "brew" and self.herbs:
            self.herbs -= 1
        elif method == "trade" and self.coins:
            self.coins -= 1
        else:
            raise ValueError("Unavailable recipe")
        self.stock += 1
        self.tick += 1
        self.receipts[command] = method


@dataclass(frozen=True)
class Goal:
    scope: str
    due: int
    target: int
    first_step: str
    evidence: list[str]


async def remember(
    brain: AsyncBrainEngine, scope: str, requests: tuple[int, ...], first_visit: int = 0
) -> None:
    # Count requests, even when the shelf was empty. Each closed visit supplies
    # one observation per possible level of demand, including negative evidence.
    for visit, count in enumerate(requests, first_visit):
        start, end = f"arrival-{visit}", f"closed-{visit}"
        await brain.ingest(scope, "Guest arrived", event_id=start, reaction="neutral")
        for n in range(1, CAPACITY + 1):
            await brain.open_expectation(
                scope, expectation_id=f"{visit}-{n}", key=f"asks-{n}", source_event_id=start
            )
        await brain.ingest(scope, f"Requested {count} doses", event_id=end, reaction="neutral")
        for n in range(1, CAPACITY + 1):
            await brain.resolve_expectation(
                scope,
                expectation_id=f"{visit}-{n}",
                outcome_event_id=end,
                outcome="occurred" if count >= n else "did_not_occur",
            )


async def propose(brain: AsyncBrainEngine, world: Tavern, value: float = 2.0) -> Goal | None:
    """Value is Mira's preference for satisfying one more request."""
    if world.arrival is None or world.tick >= world.arrival:
        return None
    memory = await brain.expectations(world.scope)
    remaining = {"brew": world.herbs, "trade": world.coins}
    plan, evidence = [], set()
    for n in range(world.stock + 1, CAPACITY + 1):
        key = f"asks-{n}"
        belief = memory["beliefs"].get(key)
        if not belief or world.tick + len(plan) >= world.arrival:
            break
        events = {
            e["outcome_event_id"]
            for e in memory["history"]
            if e["key"] == key and e["outcome"] in ("occurred", "did_not_occur")
        }
        if not events:  # A bounded history may lose all sources for this item.
            break
        choices = {"wait": (0.0, 0.0)}  # Keep resources on a tie.
        for method, cost in COST.items():
            if remaining[method]:
                choices[method] = (value - cost, -cost)
        method, _ = rank_choices(belief["probability"], choices)[0]
        if method == "wait":
            break
        remaining[method] -= 1
        plan.append(method)
        evidence.update(events)
    if not plan:
        return None
    return Goal(world.scope, world.arrival, world.stock + len(plan), plan[0], sorted(evidence))


async def resume(brain: AsyncBrainEngine, world: Tavern, goal: Goal, value: float = 2.0) -> str:
    """One step in an isolated game tick. A changed world can veto a saved plan."""
    if world.scope != goal.scope or world.arrival != goal.due:
        return "cancelled"
    if world.tick >= goal.due:
        return "expired"
    if world.stock >= goal.target:
        return "already supplied"
    fresh = await propose(brain, world, value)
    if not fresh or fresh.target < goal.target or fresh.evidence != goal.evidence:
        return "reconsider"
    command = f"{world.scope}:{goal.due}:dose-{world.stock + 1}"
    world.supply(command, fresh.first_step)
    return "fulfilled" if world.stock >= goal.target else "in progress"


async def replay(folder: Path) -> None:
    database, save = folder / "visits.db", folder / "goal.json"
    a, b, c = "mira:a", "mira:b", "mira:c"
    async with local_server(database) as brain:
        for scope, history in ((a, (2, 2)), (b, (1, 1)), (c, (3, 3))):
            await remember(brain, scope, history)
            for n in range(25):
                await brain.ingest(
                    scope, "Weather update", event_id=f"weather-{n}", reaction="neutral"
                )

    # Fresh client and server. Only SQLite retains the earlier requests.
    async with local_server(database) as brain:
        goals = []
        for scope in (a, b, c):
            world = Tavern(scope)
            await brain.ingest(scope, "Evening visit", event_id="evening", reaction="neutral")
            goal = await propose(brain, world)
            goals.append(goal)
            assert world == Tavern(scope)  # Planning has no effects.
            print(scope, goal or "wait")
        first, second, third = goals
        assert first and first.target == 2 and first.evidence == ["closed-0", "closed-1"]
        assert second is None and third and third.target == 3
        assert await propose(brain, Tavern(a), value=1.0) is None
        save.write_text(json.dumps(asdict(first)), encoding="utf-8")

    async with local_server(database) as brain:
        saved = Goal(**json.loads(save.read_text(encoding="utf-8")))
        assert saved == await propose(brain, Tavern(a))
        assert await resume(brain, Tavern(a), saved, value=1.0) == "reconsider"
        late = Tavern(c, tick=17)
        assert await resume(brain, late, third) == "reconsider"
        assert not late.receipts
        large = Tavern(c)
        step_one = await resume(brain, large, third)
        step_two = await resume(brain, large, third)
        assert (step_one, step_two) == ("in progress", "fulfilled")
        assert (large.stock, large.herbs, len(large.receipts)) == (3, 0, 2)
        for world, expected in (
            (Tavern(a), "fulfilled"),
            (Tavern(a, herbs=0), "fulfilled"),
            (Tavern(a, stock=2), "already supplied"),  # Bran got there first.
            (Tavern(a, herbs=0, coins=0), "reconsider"),
            (Tavern(a, arrival=None), "cancelled"),
            (Tavern(a, tick=18), "expired"),
            (Tavern(b), "cancelled"),
        ):
            before = asdict(world)
            status = await resume(brain, world, saved)
            print(status, world.receipts, "stock", world.stock)
            assert status == expected
            if status == "fulfilled":
                assert world.stock == 2 and len(world.receipts) == 1
                command, method = next(iter(world.receipts.items()))
                assert method == ("brew" if before["herbs"] else "trade")
                assert world.herbs == before["herbs"] - (method == "brew")
                assert world.coins == before["coins"] - (method == "trade")
                after = asdict(world)
                world.supply(command, method)
                assert await resume(brain, world, saved) == "already supplied"
                assert asdict(world) == after
            else:
                assert asdict(world) == before

        # Hold the visitor and the current world fixed. New demand can reverse a
        # previous decision to wait, and falling demand can invalidate an old goal.
        await remember(brain, b, (2, 2, 2), first_visit=2)
        changed = await propose(brain, Tavern(b))
        assert changed and changed.target == 2
        await remember(brain, a, (1, 1), first_visit=2)
        stale = Tavern(a)
        assert await resume(brain, stale, saved) == "reconsider"
        assert await propose(brain, stale) is None and not stale.receipts
        print("New observations: a waits, b now aims for", changed.target)

        await brain.clear_expectations(a)
        save.unlink()  # The game owns this derived record.
        assert await resume(brain, Tavern(a), saved) == "reconsider"
        assert await propose(brain, Tavern(c)) == third
        for scope in (a, b, c):
            await brain.clear_expectations(scope)
            assert await propose(brain, Tavern(scope)) is None
        print("Demand history cleared. All three wait.")


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(replay(Path(tmp)))
