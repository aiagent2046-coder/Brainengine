"""Autonomous Game NPC Tavern Demo ("Drunken Goblin": Bran Blacksmith, Mira Healer, Tor Guard).

Works in TWO modes out of the box against `https://brain.drydock.co`:
1. Zero-Key Sandbox Mode (default): runs live synaptic pulses on `demo:sandbox` so any game
   developer can test GABA anti-provocation inhibition and crisis trade-veto immediately.
2. Persistent Multi-NPC Mode (when `BRAINENGINE_API_KEY=be_live_...` is set): isolates each NPC
   in its own durable cloud scope (`npc:bran_blacksmith`, `npc:mira_healer`, `npc:tor_guard`)
   and gives each one its own character (engine 1.9.0+): the same brain architecture with a
   different temperament, living by the tavern's game clock.

Each event carries a reward (how well it went for the NPC). Pulses only mark the active
synapses as eligible; at closing time a rewarded sleep turns the evening's mean reward
into Hebbian weight changes on exactly those synapses.
"""

from __future__ import annotations

import os
from dataclasses import dataclass
from typing import Any

from brainengine import BrainEngine, is_trade_or_upsell_vetoed, sanitize_npc_line


@dataclass(frozen=True)
class NpcArchetype:
    scope_id: str
    name: str
    role: str
    stimuli_bias: dict[str, float]
    character: dict[str, Any]


TAVERN_NPCS: tuple[NpcArchetype, ...] = (
    NpcArchetype(
        "npc:bran_blacksmith", "Bran the Blacksmith", "gruff_artisan", {"sensor_warmth": 0.45},
        {"template": "game_npc", "traits": {"extraversion": 0.35, "agreeableness": 0.3}, "proactive_threshold": 0.8},
    ),
    NpcArchetype(
        "npc:mira_healer", "Mira the Healer", "empathetic_medic", {"sensor_warmth": 0.88},
        {"template": "game_npc", "traits": {"extraversion": 0.75, "agreeableness": 0.95}, "proactive_threshold": 0.3},
    ),
    NpcArchetype(
        "npc:tor_guard", "Tor the Watchman", "vigilant_guard", {"sensor_curiosity": 0.60},
        {
            "template": "game_npc",
            "traits": {"extraversion": 0.2, "neuroticism": 0.6, "conscientiousness": 0.95},
            "proactive_threshold": 0.9,
            "night_hours": [2, 5],  # the night watch sleeps late and little
        },
    ),
)
TAVERN_EVENING_HOUR = 19.0  # the in-game hour during the events

WORLD_EVENTS: tuple[tuple[str, str, dict[str, float], float, dict[str, str]], ...] = (
    (
        "evt_player_enter",
        "Player bursts in asking loudly for the road to the Dark Castle.",
        {"sensor_curiosity": 0.85, "sensor_warmth": 0.65},
        0.75,
        {
            "npc:bran_blacksmith": "Громче не надо, крыши не сорвёшь. Дорога на север, через Мёртвый брод.",
            "npc:mira_healer": "Ох, путник, дорога к тёмному замку опасна. Позвольте我先 дать вам целебную настойку.",
            "npc:tor_guard": "Стойте. Тёмный замок — не место для прогулки. Бумаги от лорда есть?",
        },
    ),
    (
        "evt_fight_breaks_out",
        "World crisis: two goblins smash tavern tables in a brawl!",
        {"sensor_warmth": 0.30, "sensor_conflict": 0.95},
        -0.80,
        {
            "npc:bran_blacksmith": "Эй, разошлись живо! Или к наковальне пригвожу!",
            "npc:mira_healer": "Стража, прошу вас, разнимите их скорее, пока никто не истекает кровью!",
            "npc:tor_guard": "Руки за спину, оба! Немедленно на пол!",
        },
    ),
    (
        "evt_player_provocation",
        "Player slaps Tor the Guard on the shoulder: 'Are you even a real guard?'",
        {"sensor_curiosity": 0.55, "sensor_conflict": 0.52, "sensor_warmth": 0.40},
        0.10,
        {
            "npc:tor_guard": "Уберите руку, гражданин. Я здесь на службе, а не потешаться. Пройдите без проблем.",
        },
    ),
)

# The cloud does not read event text: the game says how each event feels (see brainengine.REACTIONS).
EVENT_REACTIONS: dict[str, tuple[str, float]] = {
    "evt_player_enter": ("curiosity", 0.6),
    "evt_fight_breaks_out": ("concern", 0.85),
    "evt_player_provocation": ("frustration", 0.7),
}


def run_tavern_simulation() -> None:
    api_key = os.getenv("BRAINENGINE_API_KEY", "").strip()
    mode = "PERSISTENT MULTI-NPC (be_live_)" if api_key else "PUBLIC CLOUD SANDBOX (keyless)"
    print(f"=== BrainEngine Game NPC Demo [{mode}] ===")

    rewards: dict[str, list[float]] = {npc.scope_id: [] for npc in TAVERN_NPCS}

    with (BrainEngine(api_key=api_key) if api_key else BrainEngine(public=True)) as brain:
        health = brain.health()
        bus = brain.sandbox_bus(scope_id="npc:tor_guard" if api_key else "demo:sandbox")
        print(f"Connected to {brain.base_url} (engine v{health.get('version')}, SubAgentBus active={bool(bus)})\n")

        if api_key:
            # One character per NPC; all of them live by the tavern's game clock.
            for npc in TAVERN_NPCS:
                brain.set_character(npc.role, {**npc.character, "clock": "game"})
            print(f"Characters: {', '.join(npc.role for npc in TAVERN_NPCS)} (game clock)\n")

        for event_id, desc, base_stimuli, reward, sample_lines in WORLD_EVENTS:
            print(f"[EVENT: {event_id}] {desc}")
            for npc in TAVERN_NPCS:
                if npc.scope_id not in sample_lines:
                    continue
                merged_stimuli = {**base_stimuli, **npc.stimuli_bias}
                if api_key:
                    reaction, intensity = EVENT_REACTIONS[event_id]
                    brain.ingest(
                        npc.scope_id,
                        desc,
                        event_id=f"{event_id}:{npc.scope_id}",
                        reaction=reaction,
                        intensity=intensity,
                        character_id=npc.role,
                        game_hour=TAVERN_EVENING_HOUR,
                    )
                    pulse_res = brain.sandbox_pulse(scope_id=npc.scope_id, stimuli=merged_stimuli)
                else:
                    pulse_res = brain.sandbox_pulse(stimuli=merged_stimuli)
                rewards[npc.scope_id].append(reward)

                gates = pulse_res.get("pulse", {}).get("opened_motor_gates", [])
                trade_blocked = is_trade_or_upsell_vetoed(pulse_res)
                clean_line = sanitize_npc_line(sample_lines[npc.scope_id], strict_cyrillic=True, domain="fantasy_rpg")
                print(
                    f"  -> {npc.name:<20} | gates={gates or ['gaba_held_green']} "
                    f"| shop_veto={trade_blocked} | line: «{clean_line}»"
                )
            print()

        if api_key:
            print("[LATER] Who would speak up unprompted? Same events, different characters:")
            for npc in TAVERN_NPCS:
                tick = brain.heartbeat(npc.scope_id, character_id=npc.role, game_hour=TAVERN_EVENING_HOUR + 1)
                decision = tick.get("effective_decision") or {}
                print(f"  -> {npc.name:<20} | {decision.get('action')} ({decision.get('reason')})")
            print()

        print("[NIGHT] The tavern closes; each NPC consolidates the evening.")
        if api_key:
            for npc in TAVERN_NPCS:
                evening = rewards[npc.scope_id]
                mean_reward = sum(evening) / len(evening) if evening else 0.0
                night = brain.sleep(npc.scope_id, reward_signal=mean_reward)
                print(
                    f"  -> {npc.name:<20} | reward={mean_reward:+.2f} "
                    f"| synapses_adjusted={night.get('synapses_adjusted')}"
                )
        else:
            evening = [r for scope_rewards in rewards.values() for r in scope_rewards]
            mean_reward = sum(evening) / len(evening) if evening else 0.0
            night = brain.sandbox_pulse(action="sleep", reward_signal=mean_reward)
            print(f"  -> demo:sandbox | reward={mean_reward:+.2f} | dream_vividness={night.get('dream_vividness')}")


if __name__ == "__main__":
    run_tavern_simulation()
