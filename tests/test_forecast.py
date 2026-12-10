"""Player forecast in the SDK (engine 1.13.0+): client methods and NpcGateway batching."""

from __future__ import annotations

import asyncio
import json
from collections.abc import Awaitable
from typing import Any, TypeVar

import httpx
import pytest

from brainengine import (
    AsyncBrainEngine,
    BrainEngine,
    BrainHTTPError,
    BrainTransportError,
    BrainValidationError,
    GatewayError,
    NpcGateway,
)

T = TypeVar("T")
NEAR = {"distance": "near"}


def run(coro: Awaitable[T]) -> T:
    async def _wrap() -> T:
        return await coro

    return asyncio.run(_wrap())


class FakeForecastCloud:
    """Records forecast requests and answers like the engine."""

    def __init__(self, *, step_status: int = 200) -> None:
        self.requests: list[httpx.Request] = []
        self.step_status = step_status
        self.forgotten: list[str] = []

    def bodies(self, prefix: str) -> list[dict[str, Any]]:
        return [json.loads(r.content) for r in self.requests if r.url.path.startswith(prefix) and r.content]

    def __call__(self, request: httpx.Request) -> httpx.Response:
        self.requests.append(request)
        path, method = request.url.path, request.method
        if method == "PUT" and path.startswith("/v1/forecast/schemas/"):
            body = json.loads(request.content)
            return httpx.Response(200, json={"status": "created", "name": path.rsplit("/", 1)[-1], **body})
        if method == "GET" and path == "/v1/forecast/schemas/missing":
            return httpx.Response(404, json={"detail": "unknown forecast schema"})
        if method == "GET" and path.startswith("/v1/forecast/schemas/"):
            return httpx.Response(200, json={"name": "duel", "version": 1, "versions": [1]})
        if method == "POST" and path.startswith("/v1/forecast/step/"):
            if self.step_status != 200:
                return httpx.Response(self.step_status, json={"detail": "busy"})
            body = json.loads(request.content)
            preds = [{"player_id": p["player_id"], "top_action": "dodge", "top_probability": 0.8,
                      "probabilities": {"dodge": 0.8, "attack": 0.2}, "zone": "counter", "capped": False}
                     for p in body["predict"]]
            return httpx.Response(200, json={"schema": "duel", "version": 1, "observed": len(body["observations"]),
                                             "predictions": preds, "migrated_players": 0, "pruned_players": 0})
        if method == "POST" and path.startswith("/v1/forecast/forget/"):
            if path.endswith("/never"):
                return httpx.Response(404, json={"detail": "unknown forecast schema"})
            ids = json.loads(request.content)["player_ids"]
            self.forgotten.extend(ids)
            return httpx.Response(200, json={"deleted": len(ids)})
        if method == "GET" and path.startswith("/v1/forecast/metrics/"):
            return httpx.Response(200, json={"version": 1, "players": 3})
        return httpx.Response(404, json={"detail": f"unexpected {method} {path}"})


def _client(cloud: FakeForecastCloud) -> BrainEngine:
    return BrainEngine(api_key="be_live_server_only", transport=httpx.MockTransport(cloud), max_retries=2)


def _async(cloud: FakeForecastCloud) -> AsyncBrainEngine:
    return AsyncBrainEngine(api_key="be_live_server_only", transport=httpx.MockTransport(cloud), max_retries=2)


# -- client -------------------------------------------------------------------------------


def test_define_schema_sends_versions_features_and_migration() -> None:
    cloud = FakeForecastCloud()
    with _client(cloud) as brain:
        brain.define_forecast_schema("duel", version=2, actions=["strike", "block"],
                                     features={"distance": ("near", "far")},
                                     action_renames={"attack": "strike"})
        assert brain.get_forecast_schema("duel") is not None
        assert brain.get_forecast_schema("missing") is None
    body = cloud.bodies("/v1/forecast/schemas/duel")[0]
    assert body == {"version": 2, "actions": ["strike", "block"], "features": {"distance": ["near", "far"]},
                    "migration": {"action_renames": {"attack": "strike"}}}


def test_step_body_and_no_automatic_retry() -> None:
    cloud = FakeForecastCloud()
    with _client(cloud) as brain:
        res = brain.forecast_step("duel", observations=[{"player_id": "p1", "action": "attack", "features": NEAR}],
                                  predict=[{"player_id": "p1", "features": NEAR}])
    assert res["predictions"][0]["zone"] == "counter"
    assert cloud.bodies("/v1/forecast/step/duel")[0] == {
        "observations": [{"player_id": "p1", "action": "attack", "features": NEAR}],
        "predict": [{"player_id": "p1", "features": NEAR}],
    }
    busy = FakeForecastCloud(step_status=503)
    with _client(busy) as brain, pytest.raises(BrainHTTPError):
        brain.forecast_step("duel", observations=[{"player_id": "p1", "action": "attack"}])
    # 503 is normally retried; the step is not, so decisions are never applied twice
    assert len(busy.bodies("/v1/forecast/step/")) == 1


def test_client_validates_before_sending() -> None:
    cloud = FakeForecastCloud()
    bad_calls = [
        lambda b: b.forecast_step("Duel!", predict=[{"player_id": "p"}]),
        lambda b: b.forecast_step("duel", observations=[{"player_id": "", "action": "attack"}]),
        lambda b: b.forecast_step("duel", observations=[{"player_id": "p"}]),
        lambda b: b.forecast_step("duel", observations=[{"player_id": "p", "action": "a", "features": {"x": 1.5}}]),
        lambda b: b.forecast_step("duel", observations=[{"player_id": "p", "action": "a"}] * 501),
        lambda b: b.forecast_step("duel", predict=[{"player_id": "p"}] * 101),
        lambda b: b.define_forecast_schema("duel", version=0, actions=["a", "b"]),
        lambda b: b.define_forecast_schema("duel", version=1, actions=["a"]),
        lambda b: b.forget_players("duel", []),
    ]
    with _client(cloud) as brain:
        for call in bad_calls:
            with pytest.raises(BrainValidationError):
                call(brain)
    assert cloud.requests == []


def test_forget_and_metrics() -> None:
    cloud = FakeForecastCloud()
    with _client(cloud) as brain:
        assert brain.forget_players("duel", ["p1", "p2"]) == 2
        assert brain.forecast_metrics("duel")["players"] == 3


def test_async_client_has_the_same_calls() -> None:
    cloud = FakeForecastCloud()

    async def scenario() -> None:
        async with _async(cloud) as brain:
            await brain.define_forecast_schema("duel", version=1, actions=["attack", "dodge"])
            res = await brain.forecast_step("duel", predict=[{"player_id": "p1"}])
            assert res["predictions"][0]["top_action"] == "dodge"
            assert await brain.forget_players("duel", ["p1"]) == 1
            assert (await brain.forecast_metrics("duel"))["version"] == 1

    run(scenario())


# -- gateway --------------------------------------------------------------------------------


def _gateway(cloud: FakeForecastCloud, **kwargs: Any) -> NpcGateway:
    return NpcGateway(_async(cloud), allowed_npcs={"duelist"}, forecast_schemas={"duel"}, **kwargs)


def test_gateway_buffers_decisions_and_flushes_with_the_forecast() -> None:
    cloud = FakeForecastCloud()
    gw = _gateway(cloud)

    async def scenario() -> dict[str, Any]:
        for action in ("attack", "attack", "dodge"):
            out = await gw.record_decision("p1", "duel", action, features=NEAR)
            assert out["flushed"] is False
        return await gw.forecast_next("p1", "duel", features=NEAR)

    res = run(scenario())
    assert res == {"schema": "duel", "top_action": "dodge", "top_probability": 0.8,
                   "probabilities": {"dodge": 0.8, "attack": 0.2}, "zone": "counter"}
    steps = cloud.bodies("/v1/forecast/step/duel")
    assert len(steps) == 1  # three decisions and the forecast in one call (one tick)
    assert [o["action"] for o in steps[0]["observations"]] == ["attack", "attack", "dodge"]


def test_gateway_flushes_a_full_buffer_and_on_demand() -> None:
    cloud = FakeForecastCloud()
    gw = _gateway(cloud, forecast_batch_size=2)

    async def scenario() -> int:
        await gw.record_decision("p1", "duel", "attack")
        flushed = await gw.record_decision("p2", "duel", "dodge")
        assert flushed["flushed"] is True
        await gw.record_decision("p1", "duel", "block")
        return await gw.flush_decisions()

    assert run(scenario()) == 1
    steps = cloud.bodies("/v1/forecast/step/duel")
    assert [len(s["observations"]) for s in steps] == [2, 1]
    assert all(s["predict"] == [] for s in steps)


def test_gateway_refuses_bad_client_input() -> None:
    cloud = FakeForecastCloud()
    gw = _gateway(cloud)
    cases = [
        (gw.record_decision("bad player!", "duel", "attack"), 401),
        (gw.record_decision("p1", "other", "attack"), 404),
        (gw.record_decision("p1", "duel", "drop table"), 400),
        (gw.record_decision("p1", "duel", "attack", features={"x": [1]}), 400),
        (gw.forecast_next("p1", "other"), 404),
    ]
    for coro, status in cases:
        with pytest.raises(GatewayError) as err:
            run(coro)
        assert err.value.status == status
    assert cloud.requests == []
    with pytest.raises(ValueError):
        _gateway(cloud, forecast_batch_size=0)
    with pytest.raises(ValueError):
        NpcGateway(_async(cloud), allowed_npcs={"duelist"}, forecast_schemas={"Bad Name"})


def test_gateway_rate_limits_forecasts_per_player() -> None:
    cloud = FakeForecastCloud()
    now = [1000.0]
    gw = _gateway(cloud, burst=2, rate_per_minute=60.0, clock=lambda: now[0])
    run(gw.forecast_next("p1", "duel"))
    run(gw.forecast_next("p1", "duel"))
    with pytest.raises(GatewayError) as err:
        run(gw.forecast_next("p1", "duel"))
    assert err.value.status == 429
    run(gw.record_decision("p1", "duel", "attack"))  # recording is not rate-limited, it is buffered


def test_gateway_forget_player_drops_buffer_and_stored_state() -> None:
    cloud = FakeForecastCloud()
    gw = NpcGateway(_async(cloud), allowed_npcs={"duelist"}, forecast_schemas={"duel", "never"})

    async def scenario() -> int:
        await gw.record_decision("p1", "duel", "attack")
        await gw.record_decision("p2", "duel", "attack")
        deleted = await gw.forget_player("p1")
        await gw.flush_decisions()
        return deleted

    assert run(scenario()) == 1  # "never" was not registered: its 404 is not an error
    assert cloud.forgotten == ["p1"]
    assert [o["player_id"] for o in cloud.bodies("/v1/forecast/step/duel")[0]["observations"]] == ["p2"]


def test_gateway_drops_a_batch_on_transport_error_instead_of_resending() -> None:
    def broken(request: httpx.Request) -> httpx.Response:
        raise httpx.ConnectError("down", request=request)

    gw = NpcGateway(AsyncBrainEngine(api_key="be_live_x", transport=httpx.MockTransport(broken)),
                    allowed_npcs={"duelist"}, forecast_schemas={"duel"})
    run(gw.record_decision("p1", "duel", "attack"))
    with pytest.raises(BrainTransportError):
        run(gw.flush_decisions())
    assert run(gw.flush_decisions()) == 0  # nothing left to send twice
