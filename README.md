# BrainEngine Python SDK (`brainengine-sdk`)

Official **Apache-2.0** Python client (sync & async) for **BrainEngine Cloud** and **Synaptic Neuro Studio** (`https://brain.drydock.co`).

Give any AI companion, concierge, support bot, or game NPC biological **GABA anti-spam inhibition**, **dual-timescale affective memory** (7 fast axes + 12 slow organism modes), **counterparty quiet-hour clocks**, **Hebbian REM sleep consolidation**, and **RFC 8785 SHA-256 audit receipts** — without hosting cognitive state infrastructure yourself.

- **Live Synaptic Neuro Studio (Zero-PII 60 FPS Connectome)**: https://brain.drydock.co/neuro-studio
- **API Key Vault (Claim / Rotate `be_live_...` Key)**: https://brain.drydock.co/brainengine/claim

**New to BrainEngine in games?** Start with [A living NPC in 30 minutes](docs/npc-in-30-minutes.md): Python, your backend and Unity, step by step.

## Installation

```bash
pip install brainengine-sdk
```

## 5-Line Quickstart

```python
from brainengine import BrainEngine

brain = BrainEngine(api_key="be_live_...")  # or export BRAINENGINE_API_KEY
brain.ingest("vip:guest_42", "Flight landed late, exhausted.", reaction="concern", intensity=0.7,
             detected_timezone="Europe/London")
tick = brain.heartbeat("vip:guest_42")  # evaluate only; nothing is committed
if tick["effective_decision"]["action"] == "message":
    send_my_message(...)  # your delivery
    brain.heartbeat("vip:guest_42", commit_proactive_send=True)  # start cooldown only after a real send
```

`heartbeat()` only evaluates by default. Commit (`commit_proactive_send=True`) when you actually deliver the message: a commit starts the cooldown and counts toward the daily limit.

### How events change the mood

BrainEngine Cloud does **not** read the event text: it is stored as context, and the mood moves only by the `reaction` you pass. Your app or game knows what happened, so it says how it feels:

| `reaction` | Use it for | Moves the mood towards |
| :--- | :--- | :--- |
| `warmth` | thanks, gifts, help, a kind word | happiness up; loneliness, anxiety and irritation down |
| `frustration` | insults, attacks, theft, a broken promise | irritation and anxiety up, happiness down |
| `concern` | danger, bad news, someone hurt | anxiety up |
| `curiosity` | news, a question, a stranger, a new place | curiosity and energy up |
| `neutral` | small talk, routine (the default) | almost nothing |

`intensity` in [0, 1] scales the effect (default 0.6). Both are checked locally: an unknown reaction raises `BrainValidationError` instead of silently counting as neutral. `brainengine.REACTIONS` lists them.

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
    )
    print("Opened gates:", pulse["pulse"]["opened_motor_gates"])
```

A client without a key must be created with `public=True`; it can only touch `demo:sandbox` and raises `BrainConfigError` for anything else. A missing or blank key without `public=True` also raises `BrainConfigError` instead of silently switching to the public sandbox.

## Self-Learning (Hebbian Sleep)

Each scope learns from experience with a three-factor Hebbian rule: **activity × reward × dopamine**.

1. **During the day**, `ingest()` and pulses fire neurons. Every plastic synapse that carried a spike gets an *eligibility trace*, which fades with an 18-hour half-life.
2. **At sleep**, the reward is applied to the synapses that still have a trace. A positive reward strengthens them and a negative one weakens them. The 12 slow mode baselines also drift a little towards lived experience.

```python
brain.ingest("vip:guest_42", "Thanks, the late check-in saved my night!", reaction="warmth")
night = brain.sleep("vip:guest_42", reward_signal=0.7)  # how well the day went, in [-1, 1]
print(night["synapses_adjusted"], night["synapse_deltas"])
```

- With the default `reward_signal=0.0` the weights do not change: traces fade and the baselines drift, but nothing is learned. Pass the outcome you care about, for example from user ratings or conversions.
- `reward_signal` must be within [-1, 1]. Values outside the range raise `BrainValidationError` locally instead of being clamped.
- In `sandbox_pulse()`, `reward_signal` is used only with `action="sleep"`. A plain `"pulse"` just marks synapses as eligible.

### Adaptive learning (engine 1.8.0+)

When adaptive learning is enabled in the engine profile, the loop closes on its own and you do not call `sleep()` yourself:

- The reply to a proactive message is scored. A fast warm reply earns up to +1, an irritated one down to −1, and silence for 12 h scores −0.4.
- A heartbeat during the agent's quiet hours (23:00–07:00 by default) runs the sleep at most once every 20 h, using the mean reward collected since the last sleep. **Keep heartbeats running at night** or the agent never sleeps.
- The learned outreach pathway scales the desire to write first by up to ±15%. Cooldown, the daily cap and quiet hours still apply.

```python
status = brain.learning_status("vip:guest_42")
print(status["outreach_multiplier"], status["pending_outcomes"], status["last_auto_sleep_at"])
```

`heartbeat()` responses carry a `learning` block and `ingest()` responses carry `learning_outcome`. On older engines `learning_status()` returns an HTTP error.

## Dialogue Products With Their Own LLM (engine 1.11.0+)

If your bot already asks its own LLM how a message feels, send the whole appraisal and let the engine keep the rest: dialogue state, intentions, the character's own life.

```python
scope = "companion:42"
brain.ingest(scope, text, event_id=f"tg:{update_id}", reaction="curiosity", intensity=0.8,
             topic="moving to Lisbon", reflection="What keeps him there?", interest_action="open")

reply = my_llm(...)                                        # your prompt, with brain.state(scope)["fast_state"]["for_llm"]
if brain.reply(scope, f"reply:{update_id}", reply)["accepted"]:
    send(reply)                                            # not accepted = it would repeat an unanswered question

intention = brain.claim_intention(scope)                   # later, between conversations
if intention:
    summary = my_llm(f"Think over: {intention['topic']}")
    brain.complete_intention(scope, intention["intention_id"], result={"summary": summary})

brain.experience(scope, "warmth", intensity=0.6, reflection="My essay got accepted",
                 mode_deltas={"aesthetic_drive": 0.15})    # the character's own life, no dialogue turn
```

`interest_action` is one of `keep`, `open`, `resolve`, `ignore`; `"open"` with `intensity` >= 0.6 plans an intention on `topic`. Messages the agent sends first go through `heartbeat()` as before, then `reply(..., is_proactive=True)`.

For a message your app decides on itself (a reminder of the user's exam), check `heartbeat(scope)["silence_reason"]` (empty means it will not disturb), then take `claim_proactive_slot(scope)`: it shares the daily cap and cooldown with the agent's own first messages.

## Learning from a delayed outcome (engine 1.14.0+)

Use one scope per agent–partner pair. A prediction is about a specific observable event, such as a partner signing in for a shift. Your app decides what counts as evidence. It supplies an opaque event ID and a stable key. This feature requires BrainEngine 1.14.0 or later and an API key.

```python
from brainengine import rank_choices

scope = "npc:keeper:p:42"
brain.ingest(scope, "Partner requests a slot.", event_id="request-7", reaction="neutral")
brain.open_expectation(scope, expectation_id="shift-7", key="partner_signs_in",
                       source_event_id="request-7")

# Other events may pass. Later, the authoritative roster closes.
brain.ingest(scope, "Partner signed in.", event_id="roster-7", reaction="neutral")
state = brain.resolve_expectation(scope, expectation_id="shift-7",
                                  outcome_event_id="roster-7", outcome="occurred")
probability = state["beliefs"]["partner_signs_in"]["probability"]
choices = rank_choices(probability, {"reserve_pair": (4.0, -4.0), "solo": (0.0, 0.0)})
```

- Open and resolve immediately after their respective successful `ingest` calls in the same scope. Use distinct event IDs and a unique expectation ID. All IDs used by these methods except the scope, including `key`, must match `[A-Za-z0-9][A-Za-z0-9_.:-]{0,95}`.
- To track your agent's own action, call `reply` after the source event, deliver the accepted reply and pass `delivered_reply_id` to `open_expectation` only after delivery is confirmed. The server checks the accepted turn. The application owns the delivery receipt.
- `occurred` and `did_not_occur` require actual observations. `unknown` keeps the expectation pending. `withdrawn` closes it with no evidence. Silence alone never changes the counts.
- The estimate starts at 0.5 and uses `(1 + positive) / (2 + positive + negative)`. Optional `prediction` records your prior forecast for measuring signed error. It adds no observations. `rank_choices` takes pairs of values for occurrence and nonoccurrence. Only offer eligible actions. The caller decides whether to act.
- `expectations(scope)` returns `pending`, `beliefs` and the latest 64 closed episodes in `history`. Each scope can hold 32 pending expectations and 128 distinct keys across pending and learned entries. Only one expectation per key can be open. `clear_expectations(scope)` erases all three collections, derived goals and any scene memory.
- Both clients leave writes unretried. Read the state after an ambiguous response. An identical replay of a retained record returns `applied=False`. Stale or conflicting evidence returns HTTP 409.

[Run the offline replay](examples/relationship_expectations.py) with Python 3.11+ and both matching source checkouts installed (core with its `cloud` extra). Two different histories receive 25 unrelated events, a server restart and the same final observation. The next choice differs and can change again with further evidence.

### Goals from experience

Both Python clients support the goal API with core 1.15.0+. The core selects and saves one goal per relationship. The game supplies the current state, signals for each level, preferences, deadline and allowed actions. The SDK forwards those facts and returns the decision. The same planner serves both examples.

| Call | When to use it |
| --- | --- |
| `consider_goals(scope, event_id=..., tick=..., opportunities=...)` | Evaluate the scene without executing a step. The result may be to wait. |
| `goals(scope)` | Inspect the active goal, its evidence and the last 32 transitions, including after a restart. |
| `claim_goal(scope, goal_id=..., event_id=..., tick=..., opportunities=...)` | Check a new snapshot. Only a fresh response with `applied=True` and a top-level `command` grants one step. |
| `record_goal_step(scope, command_id=..., event_id=..., executed=...)` | Acknowledge execution or a confirmed refusal. Inspect the world again on a later tick. |

Ingest a distinct event before each write. On inspection, pass `effect_command_id` to `consider_goals` only if the game can attribute the observed change to that command. Reaching the target without attribution yields `satisfied`. A confirmed final step yields `fulfilled`. Record command IDs in the game's own action log so redelivery cannot spend resources twice. After a lost response, reconcile `active.command` with that log before proceeding. The clients do not automatically retry writes.

#### Local replays

Use Python 3.11+, this SDK and the matching core checkout with its `cloud` extra. Both examples use an in-process HTTP server and temporary SQLite databases. Each runs through two restarts and a control after clearing memory.

- [Mira's shop](examples/npc_initiative.py) runs with `python examples/npc_initiative.py`. With one dose on the shelf, different histories lead to waiting, stocking two doses or stocking three. After a restart, Mira can trade if herbs ran out. If Bran stocked the shelf first, she spends nothing.
- [Onyx in Duel](examples/onyx_initiative.py) also needs Node.js and a local [Duel checkout with the action timeline](https://github.com/aiagent2046-coder/brainengine-duel/tree/b40c171b4ac6d75102a8bf53229576ae7b632726). Run `python examples/onyx_initiative.py ../brainengine-duel` with the path to that checkout. Six paired seeds produce interrupted or completed recoveries. In the same test scene, Onyx either increases the gap from 564 to 664 or waits. The replay measures movement in the local simulator. It leaves the live bot and Unity client unchanged.

### What did this NPC actually see?

With SDK 0.10.0+ and core 1.16.0+, both Python clients can save structured scene evidence for one observer. Use an authenticated game backend, a separate scope per NPC, story and player, and stable entity IDs. Keep the display names in the game. When using `NpcGateway`, select `per_player_memory=True` for private player histories.

```python
scope = "npc:mira:p:7"
visitor = {"subject": "visit-7", "relation": "visitor", "value": "guest-29"}
brain.ingest(scope, "Register checked", event_id="book", reaction="neutral")
brain.observe_scene(scope, event_id="book", source="observed", facts=[
    {"subject": "guest-17", "relation": "alias", "value": "name-3"},
    {"subject": "guest-29", "relation": "alias", "value": "name-3"},
])
assert brain.scene_memory(scope)["aliases"]["name-3"] == ["guest-17", "guest-29"]

brain.ingest(scope, "Badge checked", event_id="badge", reaction="neutral")
brain.observe_scene(scope, event_id="badge", source="confirmed", facts=[visitor])
# Add this method to an opportunity when planning and again when claiming.
action = {"name": "trail-chart", "cost": 1, "limit": 1, "requires": [visitor]}
```

- The server decides which events the character witnessed and how reliable each source is. `observed` and `confirmed` supply current facts. `reported`, `hypothesis` and `dream` go to separate `leads`. A shared name is only a list of candidates. The engine never infers a visitor from that list.
- Use one batch of 1–16 distinct `(subject, relation)` pairs per freshly ingested event before calling the planner. Event IDs and fact fields use the same opaque ID format as expectations. To correct a fact, include `"replaces": "badge"` with its current event ID in the new fact. To retract it, also set `value` to `None`. The next authoritative observation of a slot clears its earlier leads.
- An action can require 1–8 verified facts. Use only `subject`, `relation` and `value` in each requirement. The reserved relation `alias` cannot authorize a step. The engine checks all requirements before ranking actions and again at claim. A different recipient requires fresh approval. Look at `scene_evidence` for the supporting scene event IDs and `evidence` for the learned outcomes.
- Each scope retains up to 128 current facts and the most recent 32 leads. Retire outdated facts explicitly. `clear_expectations` also clears facts, leads and goals. Ingest a fresh event after clearing.

Run [the tavern replay](examples/tavern_memory.py) with `python examples/tavern_memory.py` in the same local setup. Two travellers share a name. Three NPCs have the same experience of demand for maps. After 25 unrelated events and a restart, one prepares a river chart, another a trail chart, and the third waits for a badge. The replay checks delivery after a second restart.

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

### A character per NPC (engine 1.9.0+)

Every NPC runs on the same brain architecture but can have its own temperament. A **character** is a partial persona profile: Big Five `traits`, `proactive_threshold`, `night_hours`, prompts, mode baselines. Whatever a sheet leaves out comes from your tenant's `__default__` character, then from the engine. `"template": "game_npc"` starts a sheet from the game NPC pack.

```python
brain.set_character("stern_guard", {
    "template": "game_npc",
    "traits": {"extraversion": 0.2, "neuroticism": 0.6, "conscientiousness": 0.95},
    "proactive_threshold": 0.9,
    "clock": "game",            # night and sleep follow the game's clock, not the server's
    "night_hours": [2, 5],
})
brain.ingest("npc:tor_guard", "Player slaps the guard", reaction="frustration", intensity=0.8,
             character_id="stern_guard", game_hour=21.5)
brain.heartbeat("npc:tor_guard", character_id="stern_guard", game_hour=22)
brain.get_character("stern_guard")      # sheet, revision and effective profile; None if missing
brain.set_character("__default__", {"timezone": "Europe/Berlin"})  # your tenant-wide default
```

- `character_id` binds the scope to the character (once is enough; passing it again is cheap). Fifty guards can share one `stern_guard` sheet and still keep separate memories.
- `game_hour` in `[0, 24)` is the game world's hour. With `"clock": "game"` the NPC's night comes from it; `"game_day_minutes": 24` makes the hour advance by itself between calls (one game day per 24 real minutes). Characters on the default wall clock ignore it.
- Characters are private to your tenant and count towards your plan's scope quota.

With `NpcGateway`, map NPCs to characters once and pass the game clock; every call then carries both:

```python
gateway = NpcGateway(
    brain,
    allowed_npcs={"bran_blacksmith", "mira_healer", "tor_guard"},
    characters={"bran_blacksmith": "gruff_artisan", "mira_healer": "kind_healer", "tor_guard": "stern_guard"},
    game_clock=lambda: world.hour,      # optional; a per-call game_hour wins
)
await gateway.sync_characters(CHARACTER_SHEETS)   # idempotent, e.g. at server start
```

In Unity set `npcClient.GameHour = () => DayNightCycle.Hour;` and the component sends the in-game hour with every call (see `examples/unity/game_backend.py` for three tavern characters).

### Never ship a `be_live_...` key in a game build

Anything inside a client build (serialized fields, assets, IL2CPP metadata) and anything it sends can be extracted by players, and the key grants access to every scope and the quota of your tenant. Keep the key on your server and put `NpcGateway` in front of it:

```text
Unity client ──(player's game session)──▶ your backend + NpcGateway ──(be_live_ key)──▶ BrainEngine Cloud
```

```python
from brainengine import AsyncBrainEngine, NpcGateway

brain = AsyncBrainEngine(api_key=os.environ["BRAINENGINE_API_KEY"])  # server environment only
gateway = NpcGateway(brain, allowed_npcs={"bran_blacksmith", "mira_healer", "tor_guard"})

await gateway.player_event(player_id, "tor_guard", "Player slaps the guard",
                           reaction="frustration", intensity=0.8, client_event_id="int_8812")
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

## Player Forecast: Bots That Learn a Player's Habits (engine 1.13.0+)

A duelist, a rival racer or a card opponent can notice that *this* player always attacks twice and then dodges, and adapt within a few fights. The engine forecasts the player's next **decision** (not frame: calls go over the network, so this is strategy, not reflexes) and tells the bot how sure it is.

```python
await gateway.sync_forecast_schemas({          # once at server start; unchanged versions are a no-op
    "duel": {"version": 1,
             "actions": ["attack", "block", "dodge", "heal", "idle"],
             "features": {"distance": ["near", "far"]}},
})
gateway = NpcGateway(brain, allowed_npcs={"duelist"}, forecast_schemas={"duel"})

await gateway.record_decision(player_id, "duel", "attack", features={"distance": "near"})  # every move, buffered
forecast = await gateway.forecast_next(player_id, "duel", features={"distance": "near"})   # the bot's turn
# {"top_action": "dodge", "top_probability": 0.82, "zone": "counter", "probabilities": {...}}
```

- **`zone`** is the engine's advice: `"counter"` (commit to your counter of `top_action`), `"mixed"` (hedge) or `"default"`. Its thresholds adapt online, and the long-run share of confident counters against the wrong move is bounded (5% by default) whatever the player does.
- **Batch.** Moves are buffered on your backend and sent with the next forecast or by `flush_decisions()` (call it every few seconds and on shutdown). Every call is one tick, however many moves it carries.
- **Features:** send only what drives the player's choice. Each extra feature splits the data the forecast learns from; on players who ignore it, it costs accuracy.
- **Schemas are versioned.** Publish version `n + 1` to add or rename actions or values (`action_renames`, `value_renames`); learned habits carry over where that is exact, and the response lists what was reset.
- **Privacy.** Your player ids are stored only as an HMAC; `gateway.forget_player(player_id)` (or `brain.forget_players`) deletes a player; inactive players expire after 90 days.
- **Make the bot beatable.** A bot that always guesses right is no fun. `examples/unity/DuelBot.cs` adds perception lag, a cap on the share of counters and a commitment window so a feint can be punished.
- Without the gateway: `brain.forecast_step(name, observations=[...], predict=[...])`, plus `define_forecast_schema`, `get_forecast_schema`, `forecast_metrics` and `forget_players`. Try it: `examples/duel_forecast.py`; measure your instance: `examples/forecast_load_test.py`.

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
