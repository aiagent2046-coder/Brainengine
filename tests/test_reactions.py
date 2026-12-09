"""Reactions (SDK 0.5.1): the cloud does not read event text, so the game says how an event feels."""

from __future__ import annotations

import asyncio
import unittest

import httpx
from test_characters import _Cloud, _sync

from brainengine import REACTIONS, AsyncBrainEngine, BrainValidationError, GatewayError, NpcGateway


class ClientReactionTests(unittest.TestCase):
    def test_known_reactions_and_intensity_are_sent(self) -> None:
        cloud = _Cloud()
        with _sync(cloud) as brain:
            for reaction in REACTIONS:
                brain.ingest("npc:tor", "The player slapped the guard.", reaction=reaction, intensity=0.9)
        sent = cloud.bodies("/v1/ingest")
        self.assertEqual([b["reaction"] for b in sent], list(REACTIONS))
        self.assertTrue(all(b["intensity"] == 0.9 for b in sent))

    def test_unknown_reaction_or_bad_intensity_fails_locally(self) -> None:
        cloud = _Cloud()
        with _sync(cloud) as brain:
            for kw in ({"reaction": "anger"}, {"reaction": ""}, {"reaction": "Warmth"},
                       {"intensity": 1.5}, {"intensity": -0.1}, {"intensity": float("nan")}):
                with self.subTest(kw=kw), self.assertRaises(BrainValidationError):
                    brain.ingest("npc:tor", "hi", **kw)  # type: ignore[arg-type]
        self.assertEqual(cloud.requests, [])

    def test_without_a_reaction_the_body_stays_as_before(self) -> None:
        cloud = _Cloud()
        with _sync(cloud) as brain:
            brain.ingest("npc:tor", "hi")
        self.assertEqual(set(cloud.bodies("/v1/ingest")[0]), {"scope_id", "event_id", "user_input"})


class GatewayReactionTests(unittest.TestCase):
    def test_player_event_forwards_the_reaction(self) -> None:
        cloud = _Cloud()

        async def go() -> None:
            brain = AsyncBrainEngine(api_key="be_live_k", transport=httpx.MockTransport(cloud))
            gw = NpcGateway(brain, allowed_npcs={"tor_guard"})
            await gw.player_event("p1", "tor_guard", "slap", reaction="frustration", intensity=0.8)
            await gw.player_event("p1", "tor_guard", "hello")
            await brain.aclose()

        asyncio.run(go())
        with_reaction, plain = cloud.bodies("/v1/ingest")
        self.assertEqual((with_reaction["reaction"], with_reaction["intensity"]), ("frustration", 0.8))
        self.assertNotIn("reaction", plain)

    def test_bad_reaction_from_a_client_is_a_400(self) -> None:
        cloud = _Cloud()

        async def go() -> None:
            brain = AsyncBrainEngine(api_key="be_live_k", transport=httpx.MockTransport(cloud))
            gw = NpcGateway(brain, allowed_npcs={"tor_guard"})
            for kw in ({"reaction": "rage"}, {"reaction": "warmth", "intensity": 2.0}):
                with self.assertRaises(GatewayError) as ctx:
                    await gw.player_event("p1", "tor_guard", "x", **kw)  # type: ignore[arg-type]
                self.assertEqual(ctx.exception.status, 400)
            await brain.aclose()

        asyncio.run(go())
        self.assertEqual(cloud.requests, [])
