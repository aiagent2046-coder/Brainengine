"""Run python examples/onyx_initiative.py /path/to/brainengine-duel with Node.js.

Use a local Duel checkout with ArcadeFight's action timeline, Python 3.11+,
the SDK and the matching core (cloud extra). No external requests.
The arena supplies observed outcomes and legal movement. BrainEngine decides
whether opening a recovery window is worth the cost in a shared test scene.
"""

from __future__ import annotations

import argparse
import asyncio
import json
import subprocess
import tempfile
from pathlib import Path
from typing import Any

from brainengine import AsyncBrainEngine

if __package__:
    from .relationship_expectations import local_server
else:
    from relationship_expectations import local_server


SIGNAL = "recovery_interrupted"


async def simulate(checkout: Path, command: str) -> dict[str, Any]:
    script = Path(__file__).with_name("onyx_replay.cjs")
    output = await asyncio.to_thread(
        subprocess.check_output, ["node", script, checkout, command], timeout=30
    )
    return dict(json.loads(output))


def opportunities(distance: int) -> list[dict[str, Any]]:
    # The spacing threshold, cost and value are scenario inputs.
    return [
        {
            "metric": "recovery_window",
            "level": int(distance >= 640),
            "keys": [SIGNAL],
            "value": 2.0,
            "deadline": 18,
            "actions": [{"name": "create_distance", "cost": 1.0, "limit": 1}],
        }
    ]


async def event(brain: AsyncBrainEngine, scope: str, name: str) -> str:
    await brain.ingest(scope, "Arena update", event_id=name, reaction="neutral")
    return name


async def replay(checkout: Path, db: Path) -> None:
    data = await simulate(checkout, "collect")
    before, histories = data["before"], data["histories"]
    assert before["hp"] == 60 and before["heals"] == 2 and before["distance"] == 564
    options = opportunities(before["distance"])
    sources: dict[str, set[str]] = {}
    async with local_server(db) as brain:
        for scope, attempts in histories.items():
            sources[scope] = set()
            for row in attempts:
                seed = row["seed"]
                start, end = f"start-{seed}-{row['start']['tick']}", f"end-{seed}-{row['end']}"
                await brain.open_expectation(
                    scope,
                    expectation_id=f"heal-{seed}",
                    key=SIGNAL,
                    source_event_id=await event(brain, scope, start),
                )
                # A completed heal is explicit negative evidence. Silence is unknown.
                outcome = {"interrupted": "occurred", "healed": "did_not_occur"}[row["outcome"]]
                await brain.resolve_expectation(
                    scope,
                    expectation_id=f"heal-{seed}",
                    outcome=outcome,
                    outcome_event_id=await event(brain, scope, end),
                )
                sources[scope].add(end)
            assert len(attempts) == len(sources[scope]) == 6
            for n in range(25):
                await event(brain, scope, f"unrelated-{n}")

    # First restart. Both scopes see the same offer and observed distance.
    async with local_server(db) as brain:
        for scope, expected in (("onyx:a", "interrupted"), ("onyx:b", "healed")):
            assert all(row["outcome"] == expected for row in histories[scope])
            result = await brain.consider_goals(
                scope, event_id=await event(brain, scope, "scene"), tick=8, opportunities=options
            )
            assert result["command"] is None
            assert (result["active"] is not None) == (scope == "onyx:a")

    # Second restart. Replay movement only after claiming a persisted goal.
    async with local_server(db) as brain:
        for scope in histories:
            goal = (await brain.goals(scope))["active"]
            assert (goal is not None) == (scope == "onyx:a")
            command = None
            if goal:
                assert goal["metric"] == "recovery_window" and goal["target"] == 1
                assert set(goal["evidence"]) == sources[scope]
                claim = await brain.claim_goal(
                    scope,
                    goal_id=goal["goal_id"],
                    event_id=await event(brain, scope, "ready"),
                    tick=9,
                    opportunities=options,
                )
                command = claim["command"]
                assert claim["applied"] and command["action"] == "create_distance"
            action = command["action"] if command else "wait"
            trace = await simulate(checkout, action)
            distance = trace["after"]["distance"]
            assert trace["before"] == before
            assert distance == (664 if scope == "onyx:a" else 564)
            if command:
                receipt = await brain.record_goal_step(
                    scope,
                    command_id=command["command_id"],
                    executed=True,
                    event_id=await event(brain, scope, "receipt"),
                )
                assert receipt["active"] is not None
                inspection = await brain.consider_goals(
                    scope,
                    event_id=await event(brain, scope, "inspection"),
                    tick=10,
                    opportunities=opportunities(distance),
                    effect_command_id=command["command_id"],
                )
                assert inspection["status"] == "fulfilled" and inspection["active"] is None
            print(f"6 {histories[scope][0]['outcome']} -> {action}, gap 564 -> {distance}")

            await brain.clear_expectations(scope)
            control = await brain.consider_goals(
                scope, event_id=await event(brain, scope, "control"), tick=8, opportunities=options
            )
            assert control["active"] is None and control["command"] is None
        print("After clearing both histories, Onyx waits in both scenes.")


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("duel", type=Path, help="local brainengine-duel checkout")
    path = parser.parse_args().duel.resolve()
    if not all((path / "web" / name).is_file() for name in ("engine.js", "combat.js")):
        parser.error("Provide the Duel checkout containing web/engine.js and web/combat.js.")
    with tempfile.TemporaryDirectory() as tmp:
        asyncio.run(replay(path, Path(tmp) / "onyx.db"))
