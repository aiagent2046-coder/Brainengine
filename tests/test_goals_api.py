"""Transport contract for goal evaluation, step claims and receipts."""

from __future__ import annotations

import asyncio
import json
from typing import Any

import httpx
import pytest

from brainengine import (
    AsyncBrainEngine,
    BrainConfigError,
    BrainEngine,
    BrainHTTPError,
    BrainTransportError,
    BrainValidationError,
)

WORLD = {
    "event_id": "visit:7",
    "tick": 0,
    "opportunities": [
        {
            "metric": "stock",
            "level": 1,
            "keys": ["ask-1", "ask-2"],
            "value": 2.0,
            "deadline": 18,
            "actions": [{"name": "brew", "cost": 1, "limit": 1}],
        }
    ],
}
CLAIM = {**WORLD, "goal_id": "goal:1"}
STEP = {"command_id": "cmd:1", "event_id": "receipt:1", "executed": False}
WRITES = [
    ("consider_goals", "consider/", WORLD),
    ("consider_goals", "consider/", {**WORLD, "effect_command_id": "cmd:1"}),
    ("claim_goal", "claim/", CLAIM),
    ("record_goal_step", "step/", STEP),
]


@pytest.fixture(params=["sync", "async"])
def call(request: pytest.FixtureRequest) -> Any:
    def send(
        handler: Any, method: str, body: dict[str, Any], *, public: bool = False
    ) -> dict[str, Any]:
        scope = "demo:sandbox" if public else "npc:1/a%2Fb"
        options: dict[str, Any] = {
            "api_key": None if public else "test-key",
            "public": public,
            "transport": httpx.MockTransport(handler),
            "max_retries": 2,
        }
        if request.param == "sync":
            with BrainEngine(**options) as client:
                return getattr(client, method)(scope, **body)

        async def run() -> dict[str, Any]:
            async with AsyncBrainEngine(**options) as client:
                return await getattr(client, method)(scope, **body)

        return asyncio.run(run())

    return send


def test_private_scope_and_payload_round_trip(call: Any) -> None:
    requests = []

    def capture(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(200, json={"active": None, "history": []})

    for method, segment, body in [("goals", "", {}), *WRITES]:
        with pytest.raises(BrainConfigError):
            call(capture, method, body, public=True)
        assert call(capture, method, body) == {"active": None, "history": []}
        req = requests.pop()
        assert req.method == ("POST" if segment else "GET")
        assert req.headers["X-API-Key"] == "test-key"
        assert req.url.raw_path == f"/v1/goals/{segment}npc:1%2Fa%252Fb".encode()
        assert (json.loads(req.content) if req.content else {}) == body
    assert not requests


def test_unattributed_observation_omits_effect_command_id(call: Any) -> None:
    def echo(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=json.loads(req.content))

    assert call(echo, "consider_goals", {**WORLD, "effect_command_id": None}) == WORLD


def test_scene_requirements_follow_the_action_on_both_goal_checks(call: Any) -> None:
    def echo(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=json.loads(req.content))

    condition = {"subject": "npc:medic", "relation": "at", "value": "tavern"}
    actions = [
        {"name": "trade", "cost": 1, "limit": 1, "requires": [condition]},
        {"name": "brew", "cost": 2, "limit": 1},
    ]
    offer = {**WORLD["opportunities"][0], "actions": actions}
    for method, body in (("consider_goals", WORLD), ("claim_goal", CLAIM)):
        payload = {**body, "opportunities": [offer]}
        assert call(echo, method, payload) == payload


def test_invalid_references_and_ambiguous_scalar_values_do_not_reach_the_engine(call: Any) -> None:
    def unexpected(req: httpx.Request) -> httpx.Response:
        pytest.fail(f"Unexpected request to {req.url}")

    for method, _, body in WRITES:
        for field in (k for k in body if k.endswith("_id")):
            with pytest.raises(BrainValidationError, match=field):
                call(unexpected, method, {**body, field: "invalid/id"})
        if "tick" in body:
            for bad_tick in (True, -1, 0.5, "1"):
                with pytest.raises(BrainValidationError, match="tick"):
                    call(unexpected, method, {**body, "tick": bad_tick})
    for value in (0, 1, "false", None):
        with pytest.raises(BrainValidationError, match="executed"):
            call(unexpected, "record_goal_step", {**STEP, "executed": value})


def test_lost_reply_and_service_errors_never_replay_a_goal_write(call: Any) -> None:
    requests = []

    def timeout(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        raise httpx.ReadTimeout("lost receipt", request=req)

    def busy(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(503, json={"detail": "busy"})

    for method, _, body in WRITES:
        with pytest.raises(BrainTransportError):
            call(timeout, method, body)
        with pytest.raises(BrainHTTPError, match="busy"):
            call(busy, method, body)
    assert len(requests) == 2 * len(WRITES)
