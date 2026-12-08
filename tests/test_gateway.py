"""NpcGateway: the server-side bridge that keeps the BrainEngine key out of game clients."""

from __future__ import annotations

import asyncio
import json
import unittest
from collections.abc import Awaitable
from typing import Any, TypeVar

import httpx

from brainengine import AsyncBrainEngine, GatewayError, NpcGateway

T = TypeVar("T")


def run(coro: Awaitable[T]) -> T:
    async def _wrap() -> T:
        return await coro

    return asyncio.run(_wrap())


class FakeCloud:
    """Records requests and answers like BrainEngine Cloud."""

    def __init__(self, *, action: str = "message", urgent_refractory: bool = False) -> None:
        self.requests: list[httpx.Request] = []
        self.action = action
        self.urgent_refractory = urgent_refractory

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/v1/ingest":
            body = json.loads(request.content)
            return httpx.Response(
                200,
                json={
                    "scope_id": body["scope_id"],
                    "event_applied": True,
                    "response_pacing": {"delay_seconds": 1.2, "verbosity_hint": "short"},
                    "fast_state": {"for_llm": "secret internal prompt"},
                },
            )
        if path.startswith("/v1/heartbeat/"):
            return httpx.Response(200, json={"effective_decision": {"action": self.action, "intention": "greet"}})
        if path.startswith("/v1/neuro/live/"):
            return httpx.Response(
                200,
                json={
                    "neurotransmitters": {"GABA": 0.15},
                    "neurons": [{"neuron_id": "gate_urgent_escalation", "in_refractory": self.urgent_refractory}],
                },
            )
        return httpx.Response(404, json={"detail": "unexpected path " + path})

    def bodies(self, path: str) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests if r.url.path == path]


def make(cloud: FakeCloud, **kwargs: Any) -> NpcGateway:
    brain = AsyncBrainEngine(api_key="be_live_server_only", transport=httpx.MockTransport(cloud))
    return NpcGateway(brain, allowed_npcs={"tor_guard", "mira_healer"}, **kwargs)


class GatewayTests(unittest.TestCase):
    def test_event_is_forwarded_to_a_gateway_built_scope_with_minimal_response(self) -> None:
        cloud = FakeCloud()
        gw = make(cloud, per_player_memory=True)
        res = run(gw.player_event("player_7", "tor_guard", "  Are you even a real guard?  ", client_event_id="int_1"))
        body = cloud.bodies("/v1/ingest")[0]
        self.assertEqual(body["scope_id"], "npc:tor_guard:p:player_7")
        self.assertEqual(body["event_id"], "g:tor_guard:player_7:int_1")
        self.assertEqual(body["user_input"], "Are you even a real guard?")
        self.assertEqual(res, {"npc_id": "tor_guard", "accepted": True, "delay_seconds": 1.2, "verbosity_hint": "short"})
        self.assertNotIn("fast_state", res)  # internal engine state never reaches the client

    def test_shared_memory_scope(self) -> None:
        cloud = FakeCloud()
        run(make(cloud).player_event("p1", "mira_healer", "Heal me"))
        self.assertEqual(cloud.bodies("/v1/ingest")[0]["scope_id"], "npc:mira_healer")

    def test_empty_client_event_id_from_unity_is_generated(self) -> None:
        cloud = FakeCloud()
        run(make(cloud).player_event("p1", "tor_guard", "hi", client_event_id=""))
        self.assertTrue(cloud.bodies("/v1/ingest")[0]["event_id"].startswith("g:tor_guard:p1:"))

    def test_clients_cannot_choose_scopes_or_npcs(self) -> None:
        cloud = FakeCloud()
        gw = make(cloud)
        for npc in ("vip:guest_42", "../profile", "TOR_GUARD", "merchant"):
            with self.subTest(npc=npc), self.assertRaises(GatewayError) as err:
                run(gw.player_event("p1", npc, "hi"))
            self.assertEqual(err.exception.status, 404)
        self.assertEqual(cloud.requests, [])

    def test_invalid_input_is_rejected_before_any_cloud_call(self) -> None:
        cloud = FakeCloud()
        gw = make(cloud, max_text_chars=10)
        cases = [
            (("", "tor_guard", "hi"), {}, 401),
            (("p 1", "tor_guard", "hi"), {}, 401),
            (("p1", "tor_guard", "   "), {}, 400),
            (("p1", "tor_guard", "x" * 11), {}, 413),
            (("p1", "tor_guard", "hi"), {"client_event_id": "a/b"}, 400),
        ]
        for args, kwargs, status in cases:
            with self.subTest(args=args, kwargs=kwargs), self.assertRaises(GatewayError) as err:
                run(gw.player_event(*args, **kwargs))
            self.assertEqual(err.exception.status, status)
        self.assertEqual(cloud.requests, [])

    def test_bark_is_evaluated_without_commit_then_committed_explicitly(self) -> None:
        cloud = FakeCloud(action="message")
        gw = make(cloud)
        decision = run(gw.evaluate_bark("p1", "tor_guard"))
        self.assertEqual(
            decision, {"npc_id": "tor_guard", "should_bark": True, "intention": "greet", "trade_vetoed": False}
        )
        self.assertEqual(cloud.bodies("/v1/heartbeat/npc:tor_guard"), [{"commit_proactive_send": False}])
        self.assertEqual(run(gw.commit_bark("p1", "tor_guard")), {"npc_id": "tor_guard", "committed": True})
        self.assertEqual(cloud.bodies("/v1/heartbeat/npc:tor_guard")[-1], {"commit_proactive_send": True})

    def test_trade_veto_reflects_crisis_window(self) -> None:
        decision = run(make(FakeCloud(urgent_refractory=True)).evaluate_bark("p1", "tor_guard"))
        self.assertTrue(decision["trade_vetoed"])

    def test_per_player_rate_limit(self) -> None:
        now = [1000.0]
        cloud = FakeCloud()
        gw = make(cloud, rate_per_minute=60.0, burst=2, clock=lambda: now[0])
        run(gw.player_event("p1", "tor_guard", "a"))
        run(gw.player_event("p1", "tor_guard", "b"))
        with self.assertRaises(GatewayError) as err:
            run(gw.player_event("p1", "tor_guard", "c"))
        self.assertEqual(err.exception.status, 429)
        run(gw.player_event("p2", "tor_guard", "other player is not affected"))
        now[0] += 1.0  # 60/min refills one token per second
        run(gw.player_event("p1", "tor_guard", "d"))
        self.assertEqual(len(cloud.bodies("/v1/ingest")), 4)

    def test_gateway_refuses_misconfiguration(self) -> None:
        with self.assertRaises(ValueError):
            NpcGateway(AsyncBrainEngine(public=True), allowed_npcs={"tor_guard"})
        brain = AsyncBrainEngine(api_key="be_live_x", transport=httpx.MockTransport(FakeCloud()))
        for allowed in (set(), {"Tor Guard"}, {"npc:tor"}):
            with self.subTest(allowed=allowed), self.assertRaises(ValueError):
                NpcGateway(brain, allowed_npcs=allowed)

    def test_gateway_refuses_a_rate_limit_that_cannot_work(self) -> None:
        brain = AsyncBrainEngine(api_key="be_live_x", transport=httpx.MockTransport(FakeCloud()))
        bad_settings: list[dict[str, Any]] = [
            {"burst": 0},
            {"burst": -1},
            {"burst": 2.5},
            {"burst": True},
            {"rate_per_minute": 0},
            {"rate_per_minute": -30},
            {"rate_per_minute": float("nan")},
            {"rate_per_minute": float("inf")},
        ]
        for settings in bad_settings:
            with self.subTest(settings=settings), self.assertRaises(ValueError):
                NpcGateway(brain, allowed_npcs={"tor_guard"}, **settings)


class UnityClientTests(unittest.TestCase):
    def test_unity_component_holds_no_brainengine_key(self) -> None:
        with open("examples/unity/BrainEngineNpcClient.cs", encoding="utf-8") as fh:
            source = fh.read()
        self.assertNotIn("X-API-Key", source)
        self.assertNotIn("apiKey", source)
        self.assertNotIn("brain.drydock.co\"", source)
        self.assertIn("[NonSerialized] private string _playerSessionToken", source)


if __name__ == "__main__":
    unittest.main()
