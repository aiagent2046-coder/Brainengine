"""Characters (engine 1.9.0, ADR-0003): a temperament per NPC, game time, NpcGateway wiring."""

from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

import httpx

from brainengine import (
    AsyncBrainEngine,
    BrainConfigError,
    BrainEngine,
    BrainValidationError,
    GatewayError,
    NpcGateway,
)

GUARD = {"traits": {"extraversion": 0.1, "neuroticism": 0.8}, "proactive_threshold": 0.95, "clock": "game"}


class _Cloud:
    """Answers like BrainEngine Cloud 1.9.0 and records every request."""

    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []
        self.characters: dict[str, dict[str, Any]] = {}

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, method = request.url.path, request.method
        if path.startswith("/v1/characters/"):
            cid = path.removeprefix("/v1/characters/")
            if method == "PUT":
                self.characters[cid] = json.loads(request.content)
                return httpx.Response(200, json={"character_id": cid, "rev": 1, "effective": {}})
            if method == "GET":
                if cid not in self.characters:
                    return httpx.Response(404, json={"detail": "Character not found"})
                return httpx.Response(200, json={"character_id": cid, "sheet": self.characters[cid], "rev": 1})
            if method == "DELETE":
                return httpx.Response(200, json={"deleted": self.characters.pop(cid, None) is not None})
        if path == "/v1/ingest":
            return httpx.Response(200, json={"event_applied": True, "response_pacing": {}})
        if path.startswith("/v1/heartbeat/"):
            return httpx.Response(200, json={"effective_decision": {"action": "none"}})
        if path.startswith("/v1/neuro/live/"):
            return httpx.Response(200, json={"neurotransmitters": {"GABA": 0.1}, "neurons": []})
        return httpx.Response(404, json={"detail": "unexpected " + path})

    def bodies(self, prefix: str) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests if r.url.path.startswith(prefix) and r.content]


def _sync(cloud: _Cloud) -> BrainEngine:
    return BrainEngine(api_key="be_live_k", transport=httpx.MockTransport(cloud))


class CharacterCrudTests(unittest.TestCase):
    def test_set_get_delete(self) -> None:
        cloud = _Cloud()
        with _sync(cloud) as brain:
            self.assertEqual(brain.set_character("tor_guard", GUARD)["character_id"], "tor_guard")
            self.assertEqual(brain.get_character("tor_guard")["sheet"], GUARD)
            self.assertTrue(brain.delete_character("tor_guard"))
            self.assertIsNone(brain.get_character("tor_guard"))  # 404 -> None, not an exception
            self.assertFalse(brain.delete_character("tor_guard"))
        put = cloud.requests[0]
        self.assertEqual((put.method, put.url.path), ("PUT", "/v1/characters/tor_guard"))

    def test_character_ids_are_validated_locally(self) -> None:
        cloud = _Cloud()
        with _sync(cloud) as brain:
            for bad in ("", "  ", "t$acme$guard", "x" * 161, "a/b"):
                with self.assertRaises(BrainValidationError, msg=bad):
                    brain.set_character(bad, GUARD)
            with self.assertRaises(BrainValidationError):
                brain.set_character("guard", ["not", "a", "dict"])  # type: ignore[arg-type]
        self.assertEqual(cloud.requests, [])

    def test_public_client_cannot_manage_characters(self) -> None:
        with (
            BrainEngine(public=True, transport=httpx.MockTransport(_Cloud())) as brain,
            self.assertRaises(BrainConfigError),
        ):
            brain.set_character("guard", GUARD)

    def test_async_client_has_the_same_surface(self) -> None:
        cloud = _Cloud()

        async def go() -> None:
            async with AsyncBrainEngine(api_key="be_live_k", transport=httpx.MockTransport(cloud)) as brain:
                await brain.set_character("bard", {"traits": {"extraversion": 0.95}})
                self.assertIsNotNone(await brain.get_character("bard"))
                self.assertTrue(await brain.delete_character("bard"))
                await brain.ingest("npc:bard", "hi", character_id="bard", game_hour=21.5)
                await brain.heartbeat("npc:bard", character_id="bard", game_hour=22)

        asyncio.run(go())
        self.assertEqual(cloud.bodies("/v1/ingest")[0]["character_id"], "bard")
        self.assertEqual(cloud.bodies("/v1/heartbeat/")[0]["game_hour"], 22.0)


class CallParameterTests(unittest.TestCase):
    def test_ingest_and_heartbeat_carry_character_and_game_hour(self) -> None:
        cloud = _Cloud()
        with _sync(cloud) as brain:
            brain.ingest("npc:tor", "hello", character_id="tor_guard", game_hour=23)
            brain.heartbeat("npc:tor", character_id="tor_guard", game_hour=0)
            brain.ingest("npc:plain", "hello")
            brain.heartbeat("npc:plain")
        ingest, plain_ingest = cloud.bodies("/v1/ingest")
        self.assertEqual((ingest["character_id"], ingest["game_hour"]), ("tor_guard", 23.0))
        self.assertNotIn("character_id", plain_ingest)
        self.assertNotIn("game_hour", plain_ingest)
        hb, plain_hb = cloud.bodies("/v1/heartbeat/")
        self.assertEqual((hb["character_id"], hb["game_hour"]), ("tor_guard", 0.0))
        self.assertEqual(plain_hb, {"commit_proactive_send": False})  # old engines see the old body

    def test_invalid_game_hour_fails_locally(self) -> None:
        cloud = _Cloud()
        with _sync(cloud) as brain:
            for bad in (-0.1, 24, 99, float("nan"), float("inf"), True, "12"):
                with self.assertRaises(BrainValidationError, msg=repr(bad)):
                    brain.ingest("npc:tor", "hi", game_hour=bad)  # type: ignore[arg-type]
                with self.assertRaises(BrainValidationError, msg=repr(bad)):
                    brain.heartbeat("npc:tor", game_hour=bad)  # type: ignore[arg-type]
        self.assertEqual(cloud.requests, [])


class GatewayCharacterTests(unittest.TestCase):
    def _gateway(self, cloud: _Cloud, **kw: Any) -> tuple[AsyncBrainEngine, NpcGateway]:
        brain = AsyncBrainEngine(api_key="be_live_k", transport=httpx.MockTransport(cloud))
        return brain, NpcGateway(brain, allowed_npcs={"tor_guard", "mira_healer"}, **kw)

    def test_each_npc_gets_its_character_and_the_game_hour(self) -> None:
        cloud = _Cloud()

        async def go() -> None:
            brain, gw = self._gateway(
                cloud,
                characters={"tor_guard": "stern_guard", "mira_healer": "kind_healer"},
                game_clock=lambda: 22.5,
            )
            await gw.player_event("p1", "tor_guard", "hi")
            await gw.evaluate_bark("p1", "mira_healer")
            await gw.commit_bark("p1", "mira_healer", game_hour=6)  # an explicit hour wins
            await brain.aclose()

        asyncio.run(go())
        ingest = cloud.bodies("/v1/ingest")[0]
        self.assertEqual((ingest["character_id"], ingest["game_hour"]), ("stern_guard", 22.5))
        evaluate, commit = cloud.bodies("/v1/heartbeat/")
        self.assertEqual((evaluate["character_id"], evaluate["game_hour"]), ("kind_healer", 22.5))
        self.assertEqual((commit["character_id"], commit["game_hour"]), ("kind_healer", 6.0))

    def test_without_characters_requests_stay_as_before(self) -> None:
        cloud = _Cloud()

        async def go() -> None:
            brain, gw = self._gateway(cloud)
            await gw.player_event("p1", "tor_guard", "hi")
            await gw.evaluate_bark("p1", "tor_guard")
            await brain.aclose()

        asyncio.run(go())
        self.assertNotIn("character_id", cloud.bodies("/v1/ingest")[0])
        self.assertEqual(cloud.bodies("/v1/heartbeat/")[0], {"commit_proactive_send": False})

    def test_characters_must_cover_known_npcs_only(self) -> None:
        brain = AsyncBrainEngine(api_key="be_live_k", transport=httpx.MockTransport(_Cloud()))
        with self.assertRaises(ValueError):
            NpcGateway(brain, allowed_npcs={"tor_guard"}, characters={"ghost": "x"})
        with self.assertRaises(ValueError):
            NpcGateway(brain, allowed_npcs={"tor_guard"}, characters={"tor_guard": "t$other$x"})
        asyncio.run(brain.aclose())

    def test_bad_game_hour_from_a_client_is_a_400(self) -> None:
        cloud = _Cloud()

        async def go() -> None:
            brain, gw = self._gateway(cloud)
            with self.assertRaises(GatewayError) as ctx:
                await gw.player_event("p1", "tor_guard", "hi", game_hour=25)
            self.assertEqual(ctx.exception.status, 400)
            await brain.aclose()

        asyncio.run(go())
        self.assertEqual(cloud.requests, [])

    def test_sync_characters_uploads_sheets(self) -> None:
        cloud = _Cloud()

        async def go() -> None:
            brain, gw = self._gateway(cloud, characters={"tor_guard": "stern_guard"})
            await gw.sync_characters({"stern_guard": GUARD})
            await brain.aclose()

        asyncio.run(go())
        self.assertEqual(cloud.characters, {"stern_guard": GUARD})


if __name__ == "__main__":
    unittest.main()
