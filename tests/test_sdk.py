from __future__ import annotations

import asyncio
import json
import unittest
from typing import Any

import httpx

from brainengine import (
    AsyncBrainEngine,
    BrainAuthError,
    BrainEngine,
    BrainQuotaExceededError,
    BrainValidationError,
    jcs_canonicalize,
    jcs_sha256,
    is_trade_or_upsell_vetoed,
    sanitize_npc_line,
    sign_webhook_payload,
    verify_webhook_signature,
)


class BrainEngineSDKTests(unittest.TestCase):
    def test_jcs_rfc8785_parity(self) -> None:
        self.assertEqual(jcs_canonicalize({"b": 10.0, "a": 10, "z": -0.0}), '{"a":10,"b":10,"z":0}')
        self.assertEqual(jcs_sha256({"x": 10.0}), jcs_sha256({"x": 10}))

    def test_webhook_hmac_signature(self) -> None:
        secret = "whsec_test_991"
        raw = b'{"scope_id":"vip:42","effective_decision":{"action":"message"}}'
        sig_prefixed = sign_webhook_payload(secret, raw, prefix=True)
        sig_bare = sign_webhook_payload(secret, raw, prefix=False)

        self.assertTrue(sig_prefixed.startswith("sha256="))
        self.assertTrue(verify_webhook_signature(secret, raw, sig_prefixed))
        self.assertTrue(verify_webhook_signature(secret, raw.decode("utf-8"), sig_bare))
        self.assertFalse(verify_webhook_signature(secret, raw + b"tamper", sig_prefixed))
        self.assertFalse(verify_webhook_signature("wrong", raw, sig_prefixed))
        self.assertFalse(verify_webhook_signature(secret, raw, None))
        self.assertFalse(verify_webhook_signature(secret, raw, "sha256=short"))

    def test_sync_client_lifecycle_and_errors(self) -> None:
        def handler(request: httpx.Request) -> httpx.Response:
            key = request.headers.get("X-API-Key", "")
            body: dict[str, Any] = json.loads(request.content.decode("utf-8")) if request.content else {}

            if request.url.path == "/healthz":
                return httpx.Response(200, json={"status": "ok", "version": "1.6.0"})
            if key != "be_live_valid":
                return httpx.Response(401, json={"detail": "Invalid tenant API key"})
            if request.url.path == "/v1/ingest":
                if body["scope_id"] == "overflow":
                    return httpx.Response(429, json={"detail": "max_scopes quota reached"})
                return httpx.Response(200, json={"scope_id": body["scope_id"], "event_id": body["event_id"]})
            if request.url.path == "/v1/heartbeat/vip:guest_42":
                return httpx.Response(200, json={"scope_id": "vip:guest_42", "effective_decision": {"action": "none"}})
            if request.url.path == "/v1/tenant/usage":
                return httpx.Response(200, json={"plan": "pro", "active_scopes": 1, "max_scopes": 5000})
            return httpx.Response(404, json={"detail": "not found"})

        transport = httpx.MockTransport(handler)
        with BrainEngine(api_key="be_live_valid", transport=transport) as brain:
            self.assertEqual(brain.health()["version"], "1.6.0")
            ing = brain.ingest("vip:guest_42", "Hello!")
            self.assertEqual(ing["scope_id"], "vip:guest_42")
            self.assertTrue(ing["event_id"].startswith("evt_"))
            hb = brain.heartbeat("vip:guest_42")
            self.assertEqual(hb["effective_decision"]["action"], "none")
            self.assertEqual(brain.usage()["plan"], "pro")

            with self.assertRaises(BrainQuotaExceededError) as q_err:
                brain.ingest("overflow", "Too many scopes")
            self.assertEqual(q_err.exception.status_code, 429)

            with self.assertRaises(BrainValidationError):
                brain.ingest("   ", "Empty scope")

        with BrainEngine(api_key="be_live_revoked", transport=transport) as bad:
            with self.assertRaises(BrainAuthError):
                bad.usage()

    def test_async_client_with_retry_on_503(self) -> None:
        calls = 0

        def handler(request: httpx.Request) -> httpx.Response:
            nonlocal calls
            calls += 1
            if calls == 1:
                return httpx.Response(503, text="Temporary upstream maintenance")
            return httpx.Response(200, json={"scope_id": "u_1", "fast_state": {"warmth": 0.8}})

        async def _run() -> None:
            transport = httpx.MockTransport(handler)
            async with AsyncBrainEngine(api_key="be_live_ok", max_retries=2, transport=transport) as brain:
                st = await brain.state("u_1")
                self.assertEqual(st["fast_state"]["warmth"], 0.8)
                self.assertEqual(calls, 2)

        asyncio.run(_run())

    def test_npc_sanitizer_and_trade_veto(self) -> None:
        raw_mira = "Ох, бедные boys... Позвольте我先 напоить вас настойкой!"
        self.assertEqual(
            sanitize_npc_line(raw_mira, strict_cyrillic=False),
            "Ох, бедные boys... Позвольте напоить вас настойкой!",
        )
        self.assertEqual(
            sanitize_npc_line(raw_mira, strict_cyrillic=True),
            "Ох, бедные... Позвольте напоить вас настойкой!",
        )
        crisis_pulse = {"pulse": {"opened_motor_gates": ["gate_urgent_escalation"]}}
        calm_pulse = {"pulse": {"opened_motor_gates": ["gate_proactive_outreach"]}}
        self.assertTrue(is_trade_or_upsell_vetoed(crisis_pulse))
        self.assertFalse(is_trade_or_upsell_vetoed(calm_pulse))



    def test_domain_lexicon_and_enterprise_aliases(self) -> None:
        from brainengine import ENTERPRISE_SLOW_MODE_ALIASES, adapt_domain_terms, sanitize_npc_line
        raw = "Ох, гость, вызовите скорую помощь и службу безопасности отеля! Позвольте我先 pomóc boys."
        cleaned = sanitize_npc_line(raw, strict_cyrillic=True, domain="fantasy_rpg")
        self.assertNotIn("гость", cleaned.lower())
        self.assertIn("путник", cleaned.lower())
        self.assertIn("лекаря", cleaned.lower())
        self.assertIn("стражу", cleaned.lower())
        self.assertEqual(ENTERPRISE_SLOW_MODE_ALIASES["abandonment_wound"], "retention_churn_sensitivity")
        self.assertEqual(ENTERPRISE_SLOW_MODE_ALIASES["core_741"], "identity_anchor_stability")

    def test_sandbox_bus_route_selection(self) -> None:
        seen_paths: list[str] = []

        def handler(req: httpx.Request) -> httpx.Response:
            seen_paths.append(req.url.path)
            return httpx.Response(200, json={"chain_verified": True, "hops": 5})

        transport = httpx.MockTransport(handler)
        with BrainEngine(public=True, base_url="https://brain.drydock.co", transport=transport) as pub_client:
            res = pub_client.sandbox_bus()
            self.assertTrue(res["chain_verified"])
        with BrainEngine(api_key="be_live_studio_secret", base_url="https://brain.drydock.co", transport=transport) as auth_client:
            res2 = auth_client.sandbox_bus(scope_id="npc:bran")
            self.assertEqual(res2["hops"], 5)
        self.assertEqual(seen_paths, ["/neuro-studio/api/sandbox-bus", "/v1/neuro/sandbox-bus"])


class NumericInputTests(unittest.TestCase):
    """Non-finite or boolean numbers are rejected locally, before any request is sent."""

    BAD: tuple[Any, ...] = (float("nan"), float("inf"), float("-inf"), True)

    def _brain(self, sent: list[httpx.Request]) -> BrainEngine:
        def handler(req: httpx.Request) -> httpx.Response:
            sent.append(req)
            return httpx.Response(200, json={"ok": True})

        return BrainEngine(api_key="be_live_ok", transport=httpx.MockTransport(handler))

    def test_bad_intensity_reward_and_stimuli_never_leave_the_sdk(self) -> None:
        sent: list[httpx.Request] = []
        with self._brain(sent) as brain:
            for bad in self.BAD:
                with self.subTest(field="intensity", value=bad), self.assertRaises(BrainValidationError):
                    brain.ingest("s1", "hello", intensity=bad)
                with self.subTest(field="reward_signal", value=bad), self.assertRaises(BrainValidationError):
                    brain.sandbox_pulse(scope_id="s1", reward_signal=bad)
                with self.subTest(field="stimuli", value=bad), self.assertRaises(BrainValidationError):
                    brain.sandbox_pulse(scope_id="s1", stimuli={"sensor_conflict": bad})
        self.assertEqual(sent, [])

    def test_async_client_validates_the_same_way(self) -> None:
        sent: list[httpx.Request] = []

        def handler(req: httpx.Request) -> httpx.Response:
            sent.append(req)
            return httpx.Response(200, json={"ok": True})

        async def scenario() -> None:
            async with AsyncBrainEngine(api_key="be_live_ok", transport=httpx.MockTransport(handler)) as brain:
                with self.assertRaises(BrainValidationError):
                    await brain.ingest("s1", "hello", intensity=float("nan"))
                with self.assertRaises(BrainValidationError):
                    await brain.sandbox_pulse(scope_id="s1", reward_signal=float("inf"))
                with self.assertRaises(BrainValidationError):
                    await brain.sandbox_pulse(scope_id="s1", stimuli={"x": float("-inf")})

        asyncio.run(scenario())
        self.assertEqual(sent, [])

    def test_finite_numbers_are_sent_as_floats(self) -> None:
        sent: list[httpx.Request] = []
        with self._brain(sent) as brain:
            brain.ingest("s1", "hello", intensity=1)
            brain.sandbox_pulse(scope_id="s1", stimuli={"sensor_conflict": 2}, reward_signal=0)
        ingest, pulse = (json.loads(r.content) for r in sent)
        self.assertEqual(ingest["intensity"], 1.0)
        self.assertEqual(pulse["stimuli"], {"sensor_conflict": 2.0})
        self.assertEqual(pulse["reward_signal"], 0.0)


    def test_sandbox_pulse_reward_range_matches_the_sleep_contract(self) -> None:
        """[-1, 1] on both doors: before 0.7.1 only sleep() rejected out-of-range rewards."""
        sent: list[httpx.Request] = []
        with self._brain(sent) as brain:
            for bad in (1.01, -1.5, 5.0):
                with self.subTest(value=bad), self.assertRaises(BrainValidationError):
                    brain.sandbox_pulse(scope_id="s1", reward_signal=bad)
            brain.sandbox_pulse(scope_id="s1", action="sleep", reward_signal=1.0)
            brain.sandbox_pulse(scope_id="s1", action="sleep", reward_signal=-1.0)
        pulse_hi, pulse_lo = (json.loads(r.content) for r in sent)
        self.assertEqual(pulse_hi["reward_signal"], 1.0)
        self.assertEqual(pulse_lo["reward_signal"], -1.0)


if __name__ == "__main__":
    unittest.main()
