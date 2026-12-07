# BrainEngine Python SDK (`brainengine-sdk`)

Official **Apache-2.0** Python client (sync & async) for **BrainEngine Cloud** and **Synaptic Neuro Studio** (`https://brain.drydock.co`).

Give any AI companion, concierge, support bot, or game NPC biological **GABA anti-spam inhibition**, **dual-timescale affective memory** (7 fast axes + 12 slow organism modes), **counterparty quiet-hour clocks**, **Hebbian REM sleep consolidation**, and **RFC 8785 SHA-256 audit receipts** — without hosting cognitive state infrastructure yourself.

- **Live Synaptic Neuro Studio (Zero-PII 60 FPS Connectome)**: https://brain.drydock.co/neuro-studio
- **API Key Vault (Claim / Rotate `be_live_...` Key)**: https://brain.drydock.co/brainengine/claim

## Installation

```bash
pip install brainengine-sdk
```

## 5-Line Quickstart

```python
from brainengine import BrainEngine

brain = BrainEngine(api_key="be_live_...")  # or export BRAINENGINE_API_KEY
brain.ingest("vip:guest_42", "Flight landed late, exhausted.", detected_timezone="Europe/London")
tick = brain.heartbeat("vip:guest_42")  # evaluate only; nothing is committed
if tick["effective_decision"]["action"] == "message":
    send_my_message(...)  # your delivery
    brain.heartbeat("vip:guest_42", commit_proactive_send=True)  # start cooldown only after a real send
```

`heartbeat()` only evaluates by default. Commit (`commit_proactive_send=True`) when you actually deliver the message: a commit starts the cooldown and counts toward the daily limit.

Open https://brain.drydock.co/neuro-studio, paste your `be_live_...` key and `vip:guest_42`, and watch the 9-neuron connectome and 5 neurotransmitters (`DA`, `NE`, `5HT`, `OX`, `GABA`) react in real time with zero PII stored in telemetry.

## Async Usage (`AsyncBrainEngine`)

```python
import asyncio
from brainengine import AsyncBrainEngine

async def main() -> None:
    async with AsyncBrainEngine(api_key="be_live_...") as brain:
        await brain.ingest(
            "user:108",
            "Loved the jazz playlist recommendation!",
            event_id="msg_99412",  # idempotent event key
        )
        state = await brain.state("user:108")
        usage = await brain.usage()
        print("Fast state:", state["fast_state"])
        print(f"Scopes used: {usage['active_scopes']} / {usage['max_scopes']}")

asyncio.run(main())
```

## Try Without an API Key (Public Sandbox)

```python
from brainengine import BrainEngine

with BrainEngine(public=True) as public_brain:  # keyless: limited to the shared demo:sandbox scope
    snap = public_brain.live_connectome("demo:sandbox")
    pulse = public_brain.sandbox_pulse(
        stimuli={"sensor_warmth": 0.9, "sensor_conflict": 0.95},
        reward_signal=-0.8,
    )
    print("Opened gates:", pulse["pulse"]["opened_motor_gates"])
```

A client without a key must be created with `public=True`; it can only touch `demo:sandbox` and raises `BrainConfigError` for anything else. A missing or blank key without `public=True` also raises `BrainConfigError` instead of silently switching to the public sandbox.

## Verifying `X-Brain-Signature` Webhooks

```python
from brainengine import verify_webhook_signature

is_valid = verify_webhook_signature(
    secret=WEBHOOK_SECRET,
    raw_body=request_bytes,
    signature_header=headers.get("X-Brain-Signature"),
)
```

## Verifying RFC 8785 (JCS) Cryptographic Receipts

```python
from brainengine import jcs_canonicalize, jcs_sha256

assert jcs_canonicalize({"b": 10.0, "a": 10}) == '{"a":10,"b":10}'
digest = jcs_sha256({"gate": "PASS", "score": 9.5})
```

Numbers follow ECMAScript `Number.prototype.toString` exactly as RFC 8785 requires (`3.2e-7`, `0.00005`, `100000000000000000000`). Integers outside ±(2^53 − 1), non-`str` member names and lone surrogates raise instead of producing a digest no other implementation can reproduce.

## Autonomous Game NPCs (Python & Unity C#)

BrainEngine keeps RPG guards, healers, and merchants in-character under player provocation while gating routine background ticks at **0 LLM tokens** (`< 0.2 ms` deterministic bus hops). `is_trade_or_upsell_vetoed(response)` keeps shop/upsell prompts blocked for the whole crisis window (urgent-escalation gate fired or still refractory, bus `upsell_blocked`/red zone, or GABA ≥ 0.55) and fails closed on responses it cannot interpret.

- **Python Tavern Demo** (Bran Blacksmith, Mira Healer, Tor Watchman — runs keyless on `demo:sandbox` or persistent with `be_live_...`):
  ```bash
  python examples/game_npc_tavern.py
  ```
- **Unity 2021+ / Unity 6 C# Component**: copy `examples/unity/BrainEngineNpcClient.cs` onto any NPC `GameObject` (`UnityWebRequest`, zero NuGet dependencies). It talks to **your game backend**, never to BrainEngine directly — see below.

### Never ship a `be_live_...` key in a game build

Anything inside a client build (serialized fields, assets, IL2CPP metadata) and anything it sends can be extracted by players, and the key grants access to every scope and the quota of your tenant. Keep the key on your server and put `NpcGateway` in front of it:

```text
Unity client ──(player's game session)──▶ your backend + NpcGateway ──(be_live_ key)──▶ BrainEngine Cloud
```

```python
from brainengine import AsyncBrainEngine, NpcGateway

brain = AsyncBrainEngine(api_key=os.environ["BRAINENGINE_API_KEY"])  # server environment only
gateway = NpcGateway(brain, allowed_npcs={"bran_blacksmith", "mira_healer", "tor_guard"})

await gateway.player_event(player_id, "tor_guard", "Player slaps the guard", client_event_id="int_8812")
decision = await gateway.evaluate_bark(player_id, "tor_guard")   # evaluates only
if decision["should_bark"]:
    ...  # play the bark
    await gateway.commit_bark(player_id, "tor_guard")             # start the cooldown
```

`NpcGateway` builds scopes itself (`npc:<id>` or per-player `npc:<id>:p:<player>`), accepts only allow-listed NPC ids, namespaces event ids per player, caps text length, rate-limits each player, and exposes no profile, usage, sleep, sandbox or arbitrary-scope calls. A complete FastAPI backend for the Unity component is in `examples/unity/game_backend.py`.
- **Multilingual Persona Sanitizer**:
  ```python
  from brainengine import sanitize_npc_line

  clean = sanitize_npc_line("Позвольте我先 дать вам целебную настойку.", strict_cyrillic=True)
  ```

## Error Handling

| Exception | HTTP Status | When Raised |
| :--- | :--- | :--- |
| `BrainAuthError` | `401` / `403` | Missing, invalid, or revoked `be_live_...` API key |
| `BrainQuotaExceededError` | `429` | Plan `max_scopes` or `daily_tick_limit` reached |
| `BrainValidationError` | `422` | Empty `scope_id` or malformed request fields |
| `BrainTransportError` | Network | Timeout or connection error after automatic retries |
| `BrainConfigError` | — (local) | No API key without `public=True`, or a public client used outside `demo:sandbox` |

## License

Apache License 2.0 — Copyright 2026 Lavalane LTD.
