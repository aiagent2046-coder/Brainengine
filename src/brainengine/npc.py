"""Utilities for Autonomous Game NPCs & Domain Vocabulary Adaptation (Apache-2.0)."""

from __future__ import annotations

import math
import re
from collections.abc import Mapping
from typing import Any

_CJK_CONTAMINATION_RE = re.compile(r"[\u3400-\u4dbf\u4e00-\u9fff\uf900-\ufaff]+")
_LATIN_WORD_RE = re.compile(r"\b[A-Za-z]{2,}\b")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")

ENTERPRISE_SLOW_MODE_ALIASES: dict[str, str] = {
    "abandonment_wound": "retention_churn_sensitivity",
    "aesthetic_drive": "craft_quality_drive",
    "agency_exec": "autonomous_initiative",
    "core_741": "identity_anchor_stability",
    "creativity_357": "divergent_problem_solving",
    "crisis_957": "incident_escalation_readiness",
    "empathy_963": "counterparty_rapport_attunement",
    "invisibility_wound": "unacknowledged_signal_drift",
    "self_critique": "policy_self_audit",
    "social_overload": "interaction_fatigue_load",
    "validation_need": "feedback_confirmation_drive",
    "withdrawal_147": "protective_cooldown_standby",
}

_FANTASY_RPG_TERM_SUBS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"\bскор(?:ая|ую|ой)\s+помощ[ьиью]\b", re.IGNORECASE), "лекаря"),
    (re.compile(r"\bслужб[ауые]\s+безопасности\b", re.IGNORECASE), "стражу"),
    (re.compile(r"\bадминистратор(?:а|у|ом)?\b", re.IGNORECASE), "трактирщика"),
    (re.compile(r"\bотел[ьяюе]\b", re.IGNORECASE), "таверны"),
    (re.compile(r"\bгост(?:ь|я|ю|ем|и|ей)\b", re.IGNORECASE), "путник"),
)


def adapt_domain_terms(text: str, *, domain: str = "fantasy_rpg") -> str:
    """Rewrites residual hospitality terms into target vertical lexicon (e.g. `fantasy_rpg`)."""
    out = text or ""
    if domain == "fantasy_rpg":
        for pat, repl in _FANTASY_RPG_TERM_SUBS:
            out = pat.sub(repl, out)
    return out


def sanitize_npc_line(
    text: str,
    *,
    strict_cyrillic: bool = False,
    domain: str | None = None,
) -> str:
    """Strips stray CJK tokens (e.g. Qwen Hanzi leaks), optional Latin leaks, and domain drift."""
    cleaned = _CJK_CONTAMINATION_RE.sub("", text or "")
    if strict_cyrillic:
        cleaned = _LATIN_WORD_RE.sub("", cleaned)
    if domain:
        cleaned = adapt_domain_terms(cleaned, domain=domain)
    cleaned = re.sub(r"\s+([,.;:!?])", r"\1", cleaned)
    cleaned = _MULTI_SPACE_RE.sub(" ", cleaned).strip()
    return cleaned


URGENT_GATE = "gate_urgent_escalation"
# Same brake level the engine's own Drydock arbiter uses for upsell/sales codes.
DEFAULT_GABA_VETO_THRESHOLD = 0.55


def _sections(payload: Mapping[str, Any]) -> list[Mapping[str, Any]]:
    """The payload itself plus the nested blocks BrainEngine responses carry."""
    found: list[Mapping[str, Any]] = [payload]
    for key in ("snapshot", "pulse", "bus_result"):
        nested = payload.get(key)
        if isinstance(nested, Mapping):
            found.append(nested)
    return found


def is_trade_or_upsell_vetoed(
    snapshot_or_pulse: Mapping[str, Any],
    *,
    gaba_threshold: float = DEFAULT_GABA_VETO_THRESHOLD,
) -> bool:
    """Returns True while shop/upsell prompts must stay blocked (combat, medical crisis, overload).

    Accepts a `sandbox_pulse()` / `live_connectome()` / `sandbox_bus()` response. The veto
    holds for the whole crisis window, not only on the pulse where the urgent gate fired:

    - the bus arbiter set ``upsell_blocked`` or put the action in the ``red`` zone;
    - ``gate_urgent_escalation`` fired in this pulse, or is still in its refractory window
      (the engine keeps it there for minutes after a crisis spike);
    - GABA is at or above ``gaba_threshold`` (default: the engine's own 0.55 brake).

    Fail-closed: a payload with no recognisable signal, or with malformed values
    (a GABA level that is not a finite non-negative number), is treated as vetoed
    rather than as permission to sell.

    Raises:
        ValueError: if ``gaba_threshold`` is not a finite number.
    """
    if (
        isinstance(gaba_threshold, bool)
        or not isinstance(gaba_threshold, (int, float))
        or not math.isfinite(gaba_threshold)
    ):
        raise ValueError(f"gaba_threshold must be a finite number, got {gaba_threshold!r}.")
    if not isinstance(snapshot_or_pulse, Mapping):
        return True
    recognised = False
    try:
        for section in _sections(snapshot_or_pulse):
            if "upsell_blocked" in section:
                recognised = True
                if section["upsell_blocked"] is not False:
                    return True
            for zone_key in ("risk_zone", "action_conformal_zone"):
                if zone_key in section:
                    recognised = True
                    if str(section[zone_key]).strip().lower() == "red":
                        return True
            if "opened_motor_gates" in section:
                recognised = True
                gates = section["opened_motor_gates"] or []
                if not isinstance(gates, (list, tuple)) or URGENT_GATE in gates:
                    return True
            neurons = section.get("neurons")
            if neurons is not None:
                if not isinstance(neurons, (list, tuple)):
                    return True
                for neuron in neurons:
                    if isinstance(neuron, Mapping) and neuron.get("neuron_id") == URGENT_GATE:
                        recognised = True
                        if neuron.get("in_refractory") is not False:
                            return True
            nt = section.get("neurotransmitters")
            if nt is not None:
                if not isinstance(nt, Mapping) or "GABA" not in nt:
                    return True
                recognised = True
                gaba = nt["GABA"]
                if isinstance(gaba, bool) or not isinstance(gaba, (int, float)):
                    return True
                if not 0.0 <= gaba < gaba_threshold:  # NaN and ±inf fail this too
                    return True
    except (TypeError, ValueError):
        return True
    return not recognised
