"""Transport contract for observer-specific evidence in both SDK clients."""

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

ALIAS = {"subject": "npc:medic", "relation": "alias", "value": "name-7"}
NAMESAKE = {**ALIAS, "subject": "npc:pilot"}
SIGHTING = {"event_id": "visit:7", "source": "observed", "facts": [ALIAS, NAMESAKE]}


@pytest.fixture(params=["sync", "async"])
def call(request: pytest.FixtureRequest) -> Any:
    def send(
        handler: Any, method: str, body: dict[str, Any], *, public: bool = False
    ) -> dict[str, Any]:
        scope = "demo:sandbox" if public else "npc:mira/p%2F42"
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


def test_scene_preserves_alias_candidates_and_leads_in_a_private_scope(call: Any) -> None:
    memory = {
        "facts": [ALIAS, NAMESAKE],
        "aliases": {"name-7": ["npc:medic", "npc:pilot"]},
        "leads": [{"subject": "npc:pilot", "relation": "at", "value": "tavern"}],
    }
    requests = []

    def capture(req: httpx.Request) -> httpx.Response:
        requests.append(req)
        return httpx.Response(
            200, json=memory if req.method == "GET" else {**memory, "applied": True}
        )

    for method, body in (("observe_scene", SIGHTING), ("scene_memory", {})):
        with pytest.raises(BrainConfigError):
            call(capture, method, body, public=True)
    assert call(capture, "observe_scene", SIGHTING) == {**memory, "applied": True}
    assert call(capture, "scene_memory", {}) == memory
    assert [req.method for req in requests] == ["POST", "GET"]
    for req in requests:
        assert req.headers["X-API-Key"] == "test-key"
        assert req.url.raw_path == b"/v1/scene/npc:mira%2Fp%252F42"
    assert json.loads(requests[0].content) == SIGHTING
    assert requests[1].content == b""


def test_source_and_explicit_retractions_survive_transport(call: Any) -> None:
    def echo(req: httpx.Request) -> httpx.Response:
        return httpx.Response(200, json=json.loads(req.content))

    for source in ("reported", "hypothesis", "dream"):
        body = {**SIGHTING, "source": source}
        assert call(echo, "observe_scene", body) == body
    for source in ("observed", "confirmed"):
        facts = [
            {**ALIAS, "value": "name-8", "replaces": "visit:7"},
            {**NAMESAKE, "value": None, "replaces": "visit:7"},
        ]
        body = {"event_id": "visit:8", "source": source, "facts": facts}
        assert call(echo, "observe_scene", body) == body


def test_ambiguous_or_untrusted_changes_are_refused_before_sending(call: Any) -> None:
    def unexpected(req: httpx.Request) -> httpx.Response:
        pytest.fail(f"Unexpected request to {req.url}")

    invalid = [
        {"event_id": "bad/id"},
        {"source": "guess"},
        {"facts": []},
        {"facts": [{**ALIAS, "subject": f"npc:{i}"} for i in range(17)]},
        {"facts": [ALIAS, {**ALIAS, "value": "name-8"}]},
        {"facts": [{"subject": "npc:pilot", "relation": "alias"}]},
        {"facts": [{**ALIAS, "target": "npc:pilot"}]},
        {"facts": [{**ALIAS, "value": None}]},
        {"facts": [{**ALIAS, "replaces": None}]},
        *({"facts": [{**ALIAS, key: "bad/id"}]} for key in (*ALIAS, "replaces")),
        *(
            {"source": source, "facts": [{**ALIAS, "replaces": "visit:1"}]}
            for source in ("reported", "hypothesis", "dream")
        ),
    ]
    for change in invalid:
        with pytest.raises(BrainValidationError):
            call(unexpected, "observe_scene", {**SIGHTING, **change})


def test_stale_corrections_and_ambiguous_delivery_never_replay_the_write(call: Any) -> None:
    attempts = []

    def fail(req: httpx.Request) -> httpx.Response:
        attempts.append(req)
        if len(attempts) == 1:
            return httpx.Response(409, json={"detail": "stale fact"})
        if len(attempts) == 2:
            return httpx.Response(503, json={"detail": "busy"})
        raise httpx.ReadTimeout("reply lost", request=req)

    update = {**SIGHTING, "facts": [{**ALIAS, "replaces": "visit:1"}]}
    with pytest.raises(BrainHTTPError, match="stale fact") as conflict:
        call(fail, "observe_scene", update)
    assert conflict.value.status_code == 409
    with pytest.raises(BrainHTTPError, match="busy"):
        call(fail, "observe_scene", update)
    with pytest.raises(BrainTransportError):
        call(fail, "observe_scene", update)
    assert len(attempts) == 3
