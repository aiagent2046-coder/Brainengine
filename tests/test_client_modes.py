"""Explicit public mode, key handling and heartbeat commit semantics."""

from __future__ import annotations

import asyncio
import json
import os
import unittest
from collections.abc import Callable
from typing import Any
from unittest import mock

import httpx

from brainengine import AsyncBrainEngine, BrainConfigError, BrainEngine

_NO_ENV = {"BRAINENGINE_API_KEY": "", "BRAINENGINE_BASE_URL": ""}


class _Recorder:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json={"ok": True, "effective_decision": {"action": "none"}})

    def body(self, index: int = -1) -> dict[str, Any]:
        parsed: dict[str, Any] = json.loads(self.requests[index].content.decode("utf-8"))
        return parsed


class KeyResolutionTests(unittest.TestCase):
    def test_missing_key_without_public_is_an_error(self) -> None:
        with mock.patch.dict(os.environ, _NO_ENV), self.assertRaises(BrainConfigError):
            BrainEngine()

    def test_blank_key_does_not_silently_downgrade_to_public(self) -> None:
        with mock.patch.dict(os.environ, _NO_ENV):
            for blank in ("", "   "):
                with self.subTest(blank=blank), self.assertRaises(BrainConfigError):
                    BrainEngine(api_key=blank)
            with self.assertRaises(BrainConfigError):
                AsyncBrainEngine(api_key=" ")

    def test_env_key_is_used(self) -> None:
        rec = _Recorder()
        with (
            mock.patch.dict(os.environ, {"BRAINENGINE_API_KEY": "be_live_env"}),
            BrainEngine(transport=httpx.MockTransport(rec)) as brain,
        ):
            brain.state("vip:1")
        self.assertEqual(rec.requests[0].headers["X-API-Key"], "be_live_env")

    def test_public_and_key_are_mutually_exclusive(self) -> None:
        with self.assertRaises(BrainConfigError):
            BrainEngine(api_key="be_live_x", public=True)

    def test_public_mode_ignores_env_key(self) -> None:
        rec = _Recorder()
        with (
            mock.patch.dict(os.environ, {"BRAINENGINE_API_KEY": "be_live_env"}),
            BrainEngine(public=True, transport=httpx.MockTransport(rec)) as brain,
        ):
            brain.live_connectome()
        self.assertNotIn("X-API-Key", rec.requests[0].headers)


class PublicModeTests(unittest.TestCase):
    def test_public_client_is_limited_to_demo_sandbox(self) -> None:
        rec = _Recorder()
        with BrainEngine(public=True, transport=httpx.MockTransport(rec)) as brain:
            brain.live_connectome("demo:sandbox")
            brain.sandbox_pulse(stimuli={"sensor_warmth": 0.5})
            brain.sandbox_bus()
            calls: tuple[Callable[[], object], ...] = (
                lambda: brain.live_connectome("vip:guest_42"),
                lambda: brain.sandbox_pulse(scope_id="npc:tor"),
                lambda: brain.sandbox_bus(scope_id="npc:tor"),
                lambda: brain.state("demo:sandbox"),
                lambda: brain.ingest("demo:sandbox", "hi"),
                lambda: brain.heartbeat("demo:sandbox"),
                brain.usage,
                brain.profile,
            )
            for call in calls:
                with self.assertRaises(BrainConfigError):
                    call()
        self.assertEqual(
            [r.url.path for r in rec.requests],
            [
                "/neuro-studio/api/live/demo:sandbox",
                "/neuro-studio/api/sandbox-pulse",
                "/neuro-studio/api/sandbox-bus",
            ],
        )

    def test_authenticated_client_uses_v1_routes(self) -> None:
        rec = _Recorder()
        with BrainEngine(api_key="be_live_k", transport=httpx.MockTransport(rec)) as brain:
            brain.live_connectome("vip:guest_42")
            brain.sandbox_pulse(scope_id="npc:tor")
        self.assertEqual(
            [r.url.path for r in rec.requests],
            ["/v1/neuro/live/vip:guest_42", "/v1/neuro/sandbox-pulse"],
        )

    def test_bus_extra_cannot_retarget_scope(self) -> None:
        rec = _Recorder()
        with BrainEngine(public=True, transport=httpx.MockTransport(rec)) as brain:
            brain.sandbox_bus(extra={"scope_id": "vip:guest_42", "preset": "crisis"})
        self.assertEqual(rec.body(), {"scope_id": "demo:sandbox", "preset": "crisis"})


class HeartbeatCommitTests(unittest.TestCase):
    def test_sync_heartbeat_evaluates_by_default(self) -> None:
        rec = _Recorder()
        with BrainEngine(api_key="be_live_k", transport=httpx.MockTransport(rec)) as brain:
            brain.heartbeat("vip:1")
            brain.heartbeat("vip:1", commit_proactive_send=True)
        self.assertEqual(rec.body(0), {"commit_proactive_send": False})
        self.assertEqual(rec.body(1), {"commit_proactive_send": True})

    def test_async_heartbeat_evaluates_by_default(self) -> None:
        rec = _Recorder()

        async def run() -> None:
            async with AsyncBrainEngine(api_key="be_live_k", transport=httpx.MockTransport(rec)) as brain:
                await brain.heartbeat("vip:1")

        asyncio.run(run())
        self.assertEqual(rec.body(0), {"commit_proactive_send": False})


if __name__ == "__main__":
    unittest.main()
