"""Duel in the tavern: a bot that learns a player's habits (BrainEngine 1.13.0+).

Runs a scripted player through `NpcGateway` the way a game backend would: every move is
recorded (buffered, sent in batches), and before its own move the bot asks for the
player's likely next move. Watch the forecast pick up the player's combo.

    export BRAINENGINE_API_KEY=be_live_...   # server side only
    python examples/duel_forecast.py [--base-url https://brain.drydock.co] [--rounds 120]
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random

from brainengine import AsyncBrainEngine, NpcGateway

SCHEMA = {
    "version": 1,
    "actions": ["attack", "block", "dodge", "heal", "idle"],
    "features": {"distance": ["near", "far"]},
}
COUNTERS = {"attack": "block", "block": "dodge", "dodge": "attack", "heal": "attack"}


def scripted_player(history: list[str], near: bool, rng: random.Random) -> str:
    """Attack, attack, dodge at close range; heals at range. 85% consistent."""
    if not near:
        return "heal" if rng.random() < 0.85 else "idle"
    if len(history) >= 2 and history[-1] == history[-2] == "attack":
        return "dodge" if rng.random() < 0.85 else "attack"
    return "attack" if rng.random() < 0.85 else "block"


async def main(base_url: str, rounds: int, seed: int) -> None:
    async with AsyncBrainEngine(api_key=os.environ["BRAINENGINE_API_KEY"], base_url=base_url) as brain:
        gateway = NpcGateway(brain, allowed_npcs={"duelist"}, forecast_schemas={"duel"},
                             rate_per_minute=6000, burst=1000)
        await gateway.sync_forecast_schemas({"duel": SCHEMA})
        rng = random.Random(seed)
        player = f"demo-{seed}"
        history: list[str] = []
        hits = counters = 0
        near = True
        for turn in range(1, rounds + 1):
            if rng.random() < 0.15:
                near = not near
            features = {"distance": "near" if near else "far"}
            forecast = await gateway.forecast_next(player, "duel", features=features)
            move = scripted_player(history, near, rng)
            hit = forecast["top_action"] == move
            hits += hit
            if forecast["zone"] == "counter":
                counters += 1
            await gateway.record_decision(player, "duel", move, features=features)
            history.append(move)
            if turn % 20 == 0:
                print(f"turn {turn:4d}: predicted {forecast['top_action']:<6} p={forecast['top_probability']:.2f} "
                      f"zone={forecast['zone']:<7} actual {move:<6} | accuracy so far {hits / turn:.0%}, "
                      f"counters {counters}")
        await gateway.flush_decisions()
        metrics = await brain.forecast_metrics("duel")
        print("engine metrics:", metrics["by_version"].get(str(metrics["version"])), metrics["counter_policy"])
        await brain.forget_players("duel", [player])  # demo cleanup


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="https://brain.drydock.co")
    parser.add_argument("--rounds", type=int, default=120)
    parser.add_argument("--seed", type=int, default=1)
    args = parser.parse_args()
    asyncio.run(main(args.base_url, args.rounds, args.seed))
