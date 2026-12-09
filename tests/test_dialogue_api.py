"""Dialogue clients (SDK 0.6.0, engine 1.11.0): full appraisal, replies, own life, intentions."""

from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

import httpx

from brainengine import (
    INTEREST_ACTIONS,
    AsyncBrainEngine,
    BrainEngine,
    BrainHTTPError,
    BrainValidationError,
)

INTENTION = {"intention_id": "abc", "kind": "topic_followup", "topic": "Лиссабон", "status": "running"}


class _Cloud:
    def __init__(self, *, reply_status: int = 200) -> None:
        self.requests: list[httpx.Request] = []
        self.reply_status = reply_status
        self.claimed = False

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path = request.url.path
        if path == "/v1/ingest":
            return httpx.Response(200, json={"event_applied": True})
        if path.startswith("/v1/reply/"):
            return httpx.Response(self.reply_status, json={"accepted": True, "reason": "recorded"})
        if path.startswith("/v1/experience/"):
            return httpx.Response(200, json={"modes_changed": ["aesthetic_drive"]})
        if path.startswith("/v1/proactive/claim/"):
            return httpx.Response(200, json={"scope_id": "u:1", "claimed": True, "reason": "claimed"})
        if path.startswith("/v1/intentions/claim/"):
            first, self.claimed = not self.claimed, True
            return httpx.Response(200, json={"intention": INTENTION if first else None})
        if path.startswith("/v1/intentions/complete/"):
            body = json.loads(request.content)
            if body["intention_id"] != "abc":
                return httpx.Response(404, json={"detail": "No active intention"})
            return httpx.Response(200, json={"status": body["status"]})
        if path.startswith("/v1/intentions/"):
            return httpx.Response(200, json={"intentions": [INTENTION]})
        return httpx.Response(404, json={"detail": "unexpected " + path})

    def body(self, prefix: str) -> dict[str, Any]:
        return [json.loads(r.content) for r in self.requests if r.url.path.startswith(prefix)][-1]


def _sync(cloud: _Cloud, **kw: Any) -> BrainEngine:
    return BrainEngine(api_key="be_live_k", transport=httpx.MockTransport(cloud), **kw)


class AppraisalTests(unittest.TestCase):
    def test_full_appraisal_is_sent_with_the_reaction(self) -> None:
        cloud = _Cloud()
        with _sync(cloud) as brain:
            brain.ingest("u:1", "Хочу в Лиссабон", reaction="curiosity", intensity=0.8, topic="переезд",
                         reflection="Что его держит?", interest_action="open", source_quote="Хочу в Лиссабон")
        sent = cloud.body("/v1/ingest")
        self.assertEqual(
            {k: sent[k] for k in ("reaction", "topic", "reflection", "interest_action", "source_quote")},
            {"reaction": "curiosity", "topic": "переезд", "reflection": "Что его держит?", "interest_action": "open",
             "source_quote": "Хочу в Лиссабон"},
        )
        self.assertIn("open", INTEREST_ACTIONS)

    def test_appraisal_mistakes_fail_locally(self) -> None:
        cloud = _Cloud()
        with _sync(cloud) as brain:
            for kw in ({"topic": "x"}, {"reaction": "warmth", "interest_action": "dive"},
                       {"reaction": "warmth", "reflection": "я" * 301}, {"reaction": "warmth", "topic": "  "}):
                with self.subTest(kw=kw), self.assertRaises(BrainValidationError):
                    brain.ingest("u:1", "hi", **kw)  # type: ignore[arg-type]
        self.assertEqual(cloud.requests, [])


class ReplyAndExperienceTests(unittest.TestCase):
    def test_reply_and_experience_bodies(self) -> None:
        cloud = _Cloud()
        with _sync(cloud) as brain:
            self.assertTrue(brain.reply("companion:1", "r1", "Как прошёл день?", is_proactive=True)["accepted"])
            brain.experience("life:k", "warmth", intensity=0.7, reflection="Эссе приняли",
                             mode_deltas={"aesthetic_drive": 0.2})
        self.assertEqual(cloud.requests[0].url.path, "/v1/reply/companion:1")
        self.assertEqual(cloud.body("/v1/reply/"), {"reply_id": "r1", "reply_text": "Как прошёл день?",
                                                    "is_proactive": True})
        self.assertEqual(cloud.body("/v1/experience/"), {"reaction": "warmth", "intensity": 0.7,
                                                         "reflection": "Эссе приняли",
                                                         "mode_deltas": {"aesthetic_drive": 0.2}})

    def test_bad_values_fail_locally(self) -> None:
        cloud = _Cloud()
        with _sync(cloud) as brain:
            for call in (lambda: brain.reply("u:1", "", "x"), lambda: brain.reply("u:1", "r", "x", pause_hours=0),
                         lambda: brain.experience("u:1", "joy"),
                         lambda: brain.experience("u:1", "warmth", mode_deltas={"m": 2.0}),
                         lambda: brain.experience("u:1", "warmth", mode_deltas={f"m{i}": 0.1 for i in range(13)})):
                with self.assertRaises(BrainValidationError):
                    call()
        self.assertEqual(cloud.requests, [])

    def test_writes_that_are_not_idempotent_are_not_retried(self) -> None:
        cloud = _Cloud(reply_status=503)
        with _sync(cloud, max_retries=3) as brain, self.assertRaises(BrainHTTPError):
            brain.reply("u:1", "r1", "Привет")
        self.assertEqual(len(cloud.requests), 1)


class ProactiveSlotTests(unittest.TestCase):
    def test_claim_slot_sends_the_intention_and_checks_it(self) -> None:
        cloud = _Cloud()
        with _sync(cloud) as brain:
            self.assertTrue(brain.claim_proactive_slot("u:1", intention="exam")["claimed"])
            with self.assertRaises(BrainValidationError):
                brain.claim_proactive_slot("u:1", intention="")

        async def go() -> None:
            async with AsyncBrainEngine(api_key="be_live_k", transport=httpx.MockTransport(cloud)) as brain:
                self.assertEqual((await brain.claim_proactive_slot("u:1"))["reason"], "claimed")

        asyncio.run(go())
        self.assertEqual(cloud.requests[0].url.path, "/v1/proactive/claim/u:1")
        self.assertEqual(cloud.body("/v1/proactive/claim/"), {"intention": "event"})


class IntentionTests(unittest.TestCase):
    def test_claim_work_off_and_complete(self) -> None:
        cloud = _Cloud()

        async def go() -> None:
            async with AsyncBrainEngine(api_key="be_live_k", transport=httpx.MockTransport(cloud)) as brain:
                self.assertEqual([i["topic"] for i in await brain.intentions("u:1", limit=500)], ["Лиссабон"])
                claimed = await brain.claim_intention("u:1")
                assert claimed is not None
                self.assertIsNone(await brain.claim_intention("u:1"))
                self.assertTrue(await brain.complete_intention("u:1", claimed["intention_id"],
                                                               result={"summary": "Спрошу про работу"}))
                self.assertFalse(await brain.complete_intention("u:1", "someone-elses"))
                with self.assertRaises(BrainValidationError):
                    await brain.complete_intention("u:1", "abc", status="done")

        asyncio.run(go())
        self.assertIn("limit=50", str(cloud.requests[0].url))
        self.assertEqual(cloud.body("/v1/intentions/complete/")["intention_id"], "someone-elses")


if __name__ == "__main__":
    unittest.main()
