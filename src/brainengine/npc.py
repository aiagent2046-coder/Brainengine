"""Utilities for Autonomous Game NPCs & Domain Vocabulary Adaptation (Apache-2.0)."""

from __future__ import annotations

import re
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


def is_trade_or_upsell_vetoed(snapshot_or_pulse: dict[str, Any]) -> bool:
    """Returns True during combat/medical crises when GABA inhibition blocks merchant/shop prompts."""
    pulse = snapshot_or_pulse.get("pulse")
    if isinstance(pulse, dict):
        gates = pulse.get("opened_motor_gates") or []
        if "gate_urgent_escalation" in gates and "gate_proactive_outreach" not in gates:
            return True
    nt = (
        snapshot_or_pulse.get("neurotransmitters")
        or (snapshot_or_pulse.get("snapshot") or {}).get("neurotransmitters")
        or {}
    )
    if isinstance(nt, dict) and float(nt.get("GABA", 0.0)) >= 0.72:
        return True
    return False
