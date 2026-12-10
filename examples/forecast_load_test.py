"""Load test for the player forecast: concurrent duels, batched decisions (BrainEngine 1.13.0+).

Each simulated player makes a move every ``--move-every`` seconds; the bot asks for a forecast
every ``--forecast-every`` moves. Moves are buffered and sent together with the forecast, the
way `NpcGateway` does it, so the request rate is players / (move_every * forecast_every).

    export BRAINENGINE_API_KEY=be_live_...   # a test tenant, never a production one
    python examples/forecast_load_test.py --base-url http://127.0.0.1:8080 --players 50 --seconds 60

Prints request rate, latency percentiles and errors. Point it at a test instance, not at the
production cloud: it registers a "loadtest" schema and creates players in the tenant.
"""

from __future__ import annotations

import argparse
import asyncio
import os
import random
import statistics
import time
from typing import Any

from brainengine import AsyncBrainEngine, BrainEngineError

ACTIONS = ["attack", "block", "dodge", "heal", "idle"]


async def player_loop(brain: AsyncBrainEngine, pid: str, args: argparse.Namespace, stats: dict[str, Any]) -> None:
    rng = random.Random(pid)
    buffer: list[dict[str, Any]] = []
    deadline = time.monotonic() + args.seconds
    move = 0
    await asyncio.sleep(rng.random() * args.move_every)  # spread the players out
    while time.monotonic() < deadline:
        near = rng.random() < 0.6
        buffer.append({"player_id": pid, "action": rng.choice(ACTIONS), "features": {"distance": "near" if near else "far"}})
        move += 1
        if move % args.forecast_every == 0:
            t0 = time.perf_counter()
            try:
                await brain.forecast_step("loadtest", observations=buffer,
                                          predict=[{"player_id": pid, "features": {"distance": "near" if near else "far"}}])
                stats["latency_ms"].append((time.perf_counter() - t0) * 1000)
            except BrainEngineError as exc:
                stats["errors"].append(type(exc).__name__)
            buffer = []
        await asyncio.sleep(args.move_every)


async def main(args: argparse.Namespace) -> None:
    async with AsyncBrainEngine(api_key=os.environ["BRAINENGINE_API_KEY"], base_url=args.base_url, timeout=30.0) as brain:
        await brain.define_forecast_schema("loadtest", version=1, actions=ACTIONS,
                                           features={"distance": ["near", "far"]})
        stats: dict[str, Any] = {"latency_ms": [], "errors": []}
        started = time.monotonic()
        await asyncio.gather(*(player_loop(brain, f"lt-{i}", args, stats) for i in range(args.players)))
        elapsed = time.monotonic() - started
        lat = sorted(stats["latency_ms"])
        n = len(lat)
        if n:
            print(f"requests: {n} in {elapsed:.0f} s = {n / elapsed:.1f} req/s; "
                  f"latency p50 {statistics.median(lat):.0f} ms, p95 {lat[int(n * 0.95) - 1]:.0f} ms, "
                  f"p99 {lat[max(0, int(n * 0.99) - 1)]:.0f} ms, max {lat[-1]:.0f} ms")
        print(f"errors: {len(stats['errors'])} {sorted(set(stats['errors']))}")
        await brain.forget_players("loadtest", [f"lt-{i}" for i in range(min(args.players, 100))])


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", required=True)
    parser.add_argument("--players", type=int, default=50)
    parser.add_argument("--seconds", type=float, default=60.0)
    parser.add_argument("--move-every", type=float, default=1.0, help="seconds between a player's moves")
    parser.add_argument("--forecast-every", type=int, default=5, help="moves between the bot's forecasts")
    asyncio.run(main(parser.parse_args()))
