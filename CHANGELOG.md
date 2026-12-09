# Changelog

All notable changes to `brainengine-sdk`. This project follows [Semantic Versioning](https://semver.org/); before 1.0, breaking changes bump the minor version.

## [0.4.0] — 2026-12-09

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
