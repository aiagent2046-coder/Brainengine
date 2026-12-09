"""Self-learning surface: rewarded sleep and the learning-status endpoint."""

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
    BrainHTTPError,
    BrainValidationError,
)


class _Recorder:
    def __init__(self) -> None:
        self.requests: list[httpx.Request] = []

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        return httpx.Response(200, json={"ok": True})

    def body(self, index: int = -1) -> dict[str, Any]:
        parsed: dict[str, Any] = json.loads(self.requests[index].content.decode("utf-8"))
        return parsed


class RewardedSleepTests(unittest.TestCase):
    def test_sleep_sends_reward_signal(self) -> None:
        rec = _Recorder()
        with BrainEngine(api_key="be_live_k", transport=httpx.MockTransport(rec)) as brain:
            brain.sleep("vip:1", reward_signal=0.6)
            brain.sleep("vip:1", reward_signal=-1)
        self.assertEqual(rec.requests[0].method, "POST")
        self.assertEqual(rec.requests[0].url.path, "/v1/sleep/vip:1")
        self.assertEqual(rec.body(0), {"reward_signal": 0.6})
        self.assertEqual(rec.body(1), {"reward_signal": -1.0})

    def test_sleep_without_reward_keeps_the_neutral_default(self) -> None:
        rec = _Recorder()
        with BrainEngine(api_key="be_live_k", transport=httpx.MockTransport(rec)) as brain:
            brain.sleep("vip:1")
        self.assertEqual(rec.body(), {"reward_signal": 0.0})

    def test_sleep_rejects_bad_rewards_locally(self) -> None:
        rec = _Recorder()
        bad_values: tuple[Any, ...] = (1.01, -1.5, float("nan"), float("inf"), True, "0.5", None)
        with BrainEngine(api_key="be_live_k", transport=httpx.MockTransport(rec)) as brain:
            for bad in bad_values:
                with self.subTest(value=bad), self.assertRaises(BrainValidationError):
                    brain.sleep("vip:1", reward_signal=bad)
        self.assertEqual(rec.requests, [])

    def test_sleep_is_not_retried(self) -> None:
        calls: list[httpx.Request] = []

        def flaky(request: httpx.Request) -> httpx.Response:
            calls.append(request)
            return httpx.Response(503, json={"detail": "busy"})

        with (
            BrainEngine(api_key="be_live_k", max_retries=3, transport=httpx.MockTransport(flaky)) as brain,
            self.assertRaises(BrainHTTPError),
        ):
            brain.sleep("vip:1", reward_signal=0.5)
        self.assertEqual(len(calls), 1)

    def test_async_sleep_sends_reward_signal_and_validates(self) -> None:
        rec = _Recorder()

        async def run() -> None:
            async with AsyncBrainEngine(api_key="be_live_k", transport=httpx.MockTransport(rec)) as brain:
                await brain.sleep("vip:1", reward_signal=0.25)
                with self.assertRaises(BrainValidationError):
                    await brain.sleep("vip:1", reward_signal=2.0)

        asyncio.run(run())
        self.assertEqual(len(rec.requests), 1)
        self.assertEqual(rec.body(0), {"reward_signal": 0.25})


class LearningStatusTests(unittest.TestCase):
    def test_learning_status_reads_the_scope(self) -> None:
        rec = _Recorder()
        with BrainEngine(api_key="be_live_k", transport=httpx.MockTransport(rec)) as brain:
            result = brain.learning_status("vip:guest 42")
        self.assertEqual(result, {"ok": True})
        self.assertEqual(rec.requests[0].method, "GET")
        self.assertEqual(rec.requests[0].url.raw_path, b"/v1/learning/vip:guest%2042")

    def test_async_learning_status(self) -> None:
        rec = _Recorder()

        async def run() -> None:
            async with AsyncBrainEngine(api_key="be_live_k", transport=httpx.MockTransport(rec)) as brain:
                await brain.learning_status("vip:1")

        asyncio.run(run())
        self.assertEqual(rec.requests[0].url.path, "/v1/learning/vip:1")

    def test_learning_calls_need_a_key(self) -> None:
        rec = _Recorder()
        with BrainEngine(public=True, transport=httpx.MockTransport(rec)) as brain:
            with self.assertRaises(BrainConfigError):
                brain.learning_status("demo:sandbox")
            with self.assertRaises(BrainConfigError):
                brain.sleep("demo:sandbox", reward_signal=0.5)
        self.assertEqual(rec.requests, [])

    def test_learning_status_rejects_empty_scope(self) -> None:
        with (
            BrainEngine(api_key="be_live_k", transport=httpx.MockTransport(_Recorder())) as brain,
            self.assertRaises(BrainValidationError),
        ):
            brain.learning_status("  ")


if __name__ == "__main__":
    unittest.main()
