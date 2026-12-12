"""Expectation lifecycle and failure semantics for both HTTP clients."""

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

OPEN = {"expectation_id": "e:1", "key": "Market.opens_on-time", "source_event_id": "s:1"}
RESOLVE = {"expectation_id": "e:1", "outcome_event_id": "o:2", "outcome": "occurred"}
WRITES = [
    ("open_expectation", OPEN),
    ("resolve_expectation", RESOLVE),
    ("clear_expectations", {}),
]


@pytest.fixture(params=["sync", "async"])
def call(request: pytest.FixtureRequest) -> Any:
    """Exercise the same public API against an HTTP mock, without an event-loop plugin."""

    def invoke(
        handler: Any,
        method: str,
        body: dict[str, Any],
        *,
        public: bool = False,
        scope: str = "npc:1",
    ) -> dict[str, Any]:
        options: dict[str, Any] = {
            "transport": httpx.MockTransport(handler),
            "public": public,
            "api_key": None if public else "test-key",
            "max_retries": 2,
        }
        if request.param == "sync":
            with BrainEngine(**options) as client:
                result = getattr(client, method)(scope, **body)
                assert isinstance(result, dict)
                return result

        async def run() -> dict[str, Any]:
            async with AsyncBrainEngine(**options) as client:
                result = await getattr(client, method)(scope, **body)
                assert isinstance(result, dict)
                return result

        return asyncio.run(run())

    return invoke


def test_authenticated_contract_and_scope_encoding(call: Any) -> None:
    requests: list[httpx.Request] = []

    def handler(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(200, json={"scope_id": "npc:1/2", "details": {"count": 2}})

    for method, verb, operation, body in (
        ("open_expectation", "POST", "open/", OPEN),
        ("open_expectation", "POST", "open/", {**OPEN, "prediction": 0}),
        ("open_expectation", "POST", "open/", {**OPEN, "prediction": 1, "key": "A" * 96}),
        ("resolve_expectation", "POST", "resolve/", RESOLVE),
        ("expectations", "GET", "", {}),
        ("clear_expectations", "DELETE", "", {}),
    ):
        result = call(handler, method, body, scope="npc:1/2")
        assert result == {"scope_id": "npc:1/2", "details": {"count": 2}}
        req = requests[-1]
        assert req.method == verb
        assert req.url.raw_path == f"/v1/expectations/{operation}npc:1%2F2".encode()
        assert req.headers["X-API-Key"] == "test-key"
        if body:
            assert json.loads(req.content) == body
        else:
            assert req.content == b""


def test_reply_link_is_optional_and_rejects_invalid_identifiers(call: Any) -> None:
    bodies = []

    def capture(req: httpx.Request) -> httpx.Response:
        bodies.append(json.loads(req.content))
        return httpx.Response(200, json={})

    call(capture, "open_expectation", {**OPEN, "delivered_reply_id": None})
    linked = {**OPEN, "delivered_reply_id": "reply:77"}
    call(capture, "open_expectation", linked)
    for value in ("", "_reply", "id/1", "x" * 97, True):
        with pytest.raises(BrainValidationError, match="delivered_reply_id"):
            call(capture, "open_expectation", {**OPEN, "delivered_reply_id": value})
    assert bodies == [OPEN, linked]


def test_inconclusive_outcomes_stay_distinct_from_negative_evidence(call: Any) -> None:
    def echo(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=json.loads(req.content))

    for outcome in ("unknown", "withdrawn", "did_not_occur"):
        body = {**RESOLVE, "outcome": outcome}
        assert call(echo, "resolve_expectation", body) == body


def test_wrong_scope_credentials_and_bad_observations_never_reach_the_network(call: Any) -> None:
    def unreachable(req: httpx.Request) -> httpx.Response:
        pytest.fail(f"Unexpected HTTP request to {req.url}")

    for method, body in [*WRITES, ("expectations", {})]:
        with pytest.raises(BrainConfigError):
            call(unreachable, method, body, public=True, scope="demo:sandbox")
        with pytest.raises(BrainValidationError, match="scope_id"):
            call(unreachable, method, body, scope=" ")

    for invalid in (True, -0.01, 1.1, float("inf"), float("nan"), "0.5"):
        with pytest.raises(BrainValidationError, match="prediction"):
            call(unreachable, "open_expectation", {**OPEN, "prediction": invalid})

    for method, body in WRITES[:2]:
        for name in body:
            for invalid in ("", "_id", "x/y", "id\n", "a" * 97, 3):
                with pytest.raises(BrainValidationError, match=name):
                    call(unreachable, method, {**body, name: invalid})

    with pytest.raises(BrainValidationError, match="outcome"):
        call(unreachable, "resolve_expectation", {**RESOLVE, "outcome": "failed"})


def test_mutations_never_replay_on_uncertain_delivery(call: Any) -> None:
    requests: list[httpx.Request] = []

    def unavailable(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(503, json={"detail": "busy"})

    def timeout(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        raise httpx.ReadTimeout("reply lost", request=req)

    for method, body in WRITES:
        with pytest.raises(BrainHTTPError, match="busy") as error:
            call(unavailable, method, body)
        assert error.value.status_code == 503
        with pytest.raises(BrainTransportError):
            call(timeout, method, body)
    assert len(requests) == 2 * len(WRITES)
