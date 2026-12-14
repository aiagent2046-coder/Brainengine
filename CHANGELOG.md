# Changelog

All notable changes to `brainengine-sdk`. This project follows [Semantic Versioning](https://semver.org/); before 1.0, breaking changes bump the minor version.

## [0.10.0] — Unreleased

- Added `observe_scene` and `scene_memory` to both Python clients for core 1.16.0+. NPCs retain distinct identities for namesakes and keep reports, hypotheses and dreams separate from confirmed facts.
- Goal actions can require verified scene facts. The tavern replay checks three NPCs with different knowledge, two server restarts and a correction to an unverified guess. Clearing expectations also erases scene memory on core 1.16.0+.

## [0.9.0] — Unreleased

- Both Python clients support `consider_goals`, `goals`, `claim_goal` and `record_goal_step` with BrainEngine core 1.15.0+. The core selects and persists the objective. The host confirms execution and can identify the command responsible for an observed effect.
- Added local replays of Mira's shop across six visits and Onyx in the Duel simulator across six paired seeds. Both use the same goal API and check behavior after restarts and memory erasure.

## [0.8.0] — 2026-12-12

- Added `open_expectation`, `resolve_expectation`, `expectations` and `clear_expectations` to both clients. The new calls require BrainEngine 1.14.0 or later.
- Added local `rank_choices` for weighing actions against observed outcomes and an offline replay across two histories and a restart.

## [0.7.1] — 2026-12-10

- `sandbox_pulse()` validates `reward_signal` within [-1, 1] locally — the same contract as `sleep()` ("out of range raises, it is not clamped"). Before, out-of-range rewards slipped through this second door and were silently clamped by the engine. Stimuli values are documented as sensor currents in [0, 1] (the engine clamps outside that range).
- `examples/unity/DuelBot.cs`: `maxCounterShare` now delivers the share it promises. With 0.5 the bot countered only about a third of its moves: the share was measured over the moves played so far and compared strictly. A counter is now allowed if, counting it, the last `shareWindow` moves hold at most `maxCounterShare × shareWindow` counters, the same rule as the cloud's `CounterPolicy`.
- CI compiles the Unity examples (C# 9, as in Unity 2021) against UnityEngine stand-ins and runs checks of `DuelBot` and the client's requests (`tests/unity`). It is not a Unity build.

## [0.7.0] — 2026-12-10

Player forecast: bots that learn a player's habits. Requires BrainEngine 1.13.0+ for the new calls; everything else works with older engines.

- `define_forecast_schema()`, `get_forecast_schema()`, `forecast_step()`, `forget_players()` and `forecast_metrics()` in `BrainEngine` and `AsyncBrainEngine`. `forecast_step` sends player decisions observed since the last call and returns forecasts with the bot's `zone` (`counter`, `mixed`, `default`). It is never retried automatically, so a lost response cannot apply the same decisions twice. Inputs are validated before sending.
- `NpcGateway`: `forecast_schemas`, `sync_forecast_schemas()`, `record_decision()` (buffered), `forecast_next()` (flushes the buffer with the forecast, rate-limited per player), `flush_decisions()` and `forget_player()`. A batch that fails to send is dropped rather than resent.
- Unity: `RecordDecisionAsync` and `ForecastNextAsync` in `BrainEngineNpcClient`, a new `DuelBot` component (counter table, perception lag, counter-share cap, commitment window), and `/forecast` routes with periodic flushing in `examples/unity/game_backend.py`.
- Examples: `examples/duel_forecast.py` (a scripted duel) and `examples/forecast_load_test.py`.

## [0.6.1] — 2026-12-10

- `claim_proactive_slot(scope_id, intention="event")`: a slot for a message you decided to send yourself, such as a reminder of the user's event. No impulse check; waiting for an answer, a requested pause, the daily cap and the cooldown apply. Requires BrainEngine 1.11.1+.
- `heartbeat()` responses from BrainEngine 1.11.1+ carry `silence_reason` (`user_requested_space`, `quiet_hours`, `counterparty_quiet_hours`, `wants_space` or `""`): whether an unsolicited message would disturb now.

## [0.6.0] — 2026-12-10

For dialogue products with their own LLM (companions, concierges, support agents). Requires BrainEngine 1.11.0+ for the new calls; everything else works with older engines.

- `ingest()` takes the rest of your appraisal with the `reaction`: `topic`, `reflection`, `source_quote` and `interest_action` (`INTEREST_ACTIONS`). `"open"` with `intensity` >= 0.6 makes the engine plan an intention on the topic.
- `reply()` records your agent's turn; `accepted` is False when it would ask again what is still unanswered.
- `experience()` applies an event in the character's own life: a reaction plus shifts of up to 12 slow modes, without a dialogue turn.
- `intentions()`, `claim_intention()`, `complete_intention()`: work off what the agent planned to think over. Completing someone else's or an already closed intention returns False.
- `reply()`, `experience()` and `claim_intention()` are not retried automatically. All values are checked locally (`BrainValidationError`).

## [0.5.1] — 2026-12-09

The cloud does not read event text: only an explicit `reaction` moves the mood. 0.5.0 made it easy to miss that, and the game path could not send a reaction at all.

- `REACTIONS`: the five reactions the engine understands (`curiosity`, `warmth`, `concern`, `frustration`, `neutral`). `ingest()` now checks `reaction` against them and `intensity` against [0, 1] locally and raises `BrainValidationError`; before, an unknown reaction reached the engine and was silently treated as neutral (BrainEngine 1.9.2+ rejects it with 422 too).
- `NpcGateway.player_event(..., reaction=, intensity=)`; an invalid value is a `GatewayError` 400.
- Unity: `SendWorldEventAsync(text, ..., reaction: "frustration", intensity: 0.8)`; `examples/unity/game_backend.py` forwards both.
- The tavern demo and the README examples pass reactions.

## [0.5.0] — 2026-12-09

Requires BrainEngine 1.9.0+ for the new parameters; everything else works with older engines.

### Added
- **A character per NPC** (ADR-0003): `set_character(character_id, sheet)`, `get_character(character_id)` (returns `None` when missing) and `delete_character(character_id)` on `BrainEngine` and `AsyncBrainEngine`. Character ids are validated locally (1–160 characters of `[A-Za-z0-9_.:-]`).
- `ingest()` and `heartbeat()` accept `character_id` (binds the scope to a character) and `game_hour` (the game world's hour in `[0, 24)` for characters with `"clock": "game"`). Both are validated locally and left out of the request body when unused, so older engines see the old request.
- `NpcGateway(characters={npc_id: character_id}, game_clock=callable)`: every call carries the NPC's character and the game hour; `player_event`, `evaluate_bark` and `commit_bark` take an optional per-call `game_hour` (an invalid one is a `GatewayError` 400). `sync_characters(sheets)` uploads character sheets.
- Unity: `BrainEngineNpcClient.GameHour` sends the in-game hour with every call; the reference backend gives the three tavern NPCs their own characters. The Python tavern demo does the same and shows that, after the same events, only the healer speaks up first.

## [0.4.0] — 2026-12-09 (not published to PyPI; shipped in 0.5.0)

### Added
- `sleep(scope_id, *, reward_signal=0.0)` (sync and async) passes the reward to the engine's Hebbian sleep consolidation. Before, the SDK always sent an empty body, so the reward was 0 and no synapse weight could change. The reward must be a finite number within [-1, 1]; anything else raises `BrainValidationError` locally.
- `learning_status(scope_id)` (sync and async) reads `GET /v1/learning/{scope_id}` (engine 1.8.0+): pending outcome rewards, recent outcomes, the last automatic sleep and the learned outreach multiplier.
- README section "Self-Learning (Hebbian Sleep)".

### Changed
- `sleep()` now always sends `{"reward_signal": …}`. With the default 0.0 the engine behaves exactly as before.
- Docs and examples no longer suggest that `reward_signal` on a plain `sandbox_pulse()` does anything: the engine uses it only for `action="sleep"`. The tavern demo now pulses during the evening and ends with a rewarded sleep per NPC.

## [0.3.1] — 2026-12-08

### Fixed
- `intensity`, `reward_signal` and `stimuli` values must be finite numbers: NaN, ±Infinity and booleans now raise `BrainValidationError` locally instead of reaching the engine (older `httpx` sent `NaN`, which is not JSON) or failing with a bare `ValueError`.
- `is_trade_or_upsell_vetoed` fails closed on more malformed signals: a GABA level that is negative, infinite, boolean or a string now vetoes, and `risk_zone` / `action_conformal_zone` match `red` regardless of case and surrounding whitespace. A non-finite `gaba_threshold` raises `ValueError`.
- `NpcGateway` rejects a rate limit that cannot work (`burst` < 1 or not an integer, `rate_per_minute` not a finite number > 0) with `ValueError` at construction.

## [0.3.0] — 2026-12-07

### Breaking changes
- **Keyless clients must opt in with `public=True`.** A missing or blank API key (for example an unset `BRAINENGINE_API_KEY`) now raises `BrainConfigError` instead of silently switching to the public routes. A public client is limited to the shared `demo:sandbox` scope; calls that need a key (`ingest`, `state`, `heartbeat`, `sleep`, `usage`, `profile`) fail fast. Migrate `BrainEngine()` without a key to `BrainEngine(public=True)`.
- **`heartbeat()` evaluates only by default** (`commit_proactive_send=False`, Python sync/async and Unity). Commit with `commit_proactive_send=True` after you actually deliver the message.
- **Unity component no longer holds a BrainEngine key.** `BrainEngineNpcClient.cs` talks to your game backend with the player's session (`SetPlayerSession`), and the methods are now `SendWorldEventAsync`, `EvaluateBarkAsync` and `CommitBarkAsync`. Deploy a backend with `NpcGateway` (see `examples/unity/game_backend.py`). **Rotate any `be_live_` key that ever shipped in a game build.**
- **`jcs_sha256` digests change** for data with numbers below 1e-6 or at least 2^53 in magnitude: the old values were not RFC 8785. Integers outside ±(2^53 − 1), non-`str` member names and lone surrogates now raise.

### Added
- `NpcGateway` / `GatewayError`: server-side bridge for game clients (allow-listed NPCs, gateway-built scopes, per-player rate limit, no profile/usage/sandbox passthrough).
- `BrainConfigError` for local misconfiguration.
- `DEFAULT_GABA_VETO_THRESHOLD` and a configurable `gaba_threshold` for `is_trade_or_upsell_vetoed`.

### Fixed
- `jcs_canonicalize` conforms to RFC 8785 (ECMAScript number serialization); verified against Node.js and the `rfc8785` reference library. Matches the engine's `canonical_digest` (kristina-brain-core with RFC 8785 receipts).
- `is_trade_or_upsell_vetoed` holds for the whole crisis window (urgent gate fired or still refractory, bus `upsell_blocked` / red zone, GABA ≥ 0.55) and fails closed on payloads it cannot interpret.
- `sandbox_bus(extra=...)` can no longer retarget `scope_id`.
- `LICENSE` is the verbatim Apache License 2.0 (the previous file was a distorted text); `NOTICE` added; SPDX license metadata.
- Version comes from a single source (`brainengine._version`), including the `User-Agent`.

## [0.2.1] — 2026-12

Initial public release.
