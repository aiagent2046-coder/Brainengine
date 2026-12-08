"""`is_trade_or_upsell_vetoed`: crisis window, engine-aligned GABA brake, fail-closed."""

from __future__ import annotations

import unittest
from typing import Any

from brainengine import DEFAULT_GABA_VETO_THRESHOLD, is_trade_or_upsell_vetoed


def _pulse_response(
    *,
    opened: list[str],
    urgent_refractory: bool,
    gaba: float = 0.15,
) -> dict[str, Any]:
    """Shape of a real `sandbox_pulse()` response (trimmed to the fields the veto reads)."""
    return {
        "ok": True,
        "action": "pulse",
        "pulse": {"opened_motor_gates": opened, "refractory_blocked": []},
        "snapshot": {
            "neurotransmitters": {"DA": 0.36, "NE": 0.2455, "5HT": 0.47, "OX": 0.24, "GABA": gaba},
            "neurons": [
                {"neuron_id": "sensor_conflict", "kind": "sensory", "in_refractory": False},
                {
                    "neuron_id": "gate_urgent_escalation",
                    "kind": "motor_gate",
                    "in_refractory": urgent_refractory,
                    "refractory_remaining_s": 300.0 if urgent_refractory else 0.0,
                },
            ],
        },
    }


class CrisisWindowTests(unittest.TestCase):
    def test_veto_holds_for_the_whole_brawl_not_only_the_spike(self) -> None:
        spike = _pulse_response(opened=["gate_urgent_escalation"], urgent_refractory=True)
        # Next pulses of the same brawl: the gate does not fire again, it is refractory.
        ongoing = _pulse_response(opened=[], urgent_refractory=True)
        self.assertTrue(is_trade_or_upsell_vetoed(spike))
        self.assertTrue(is_trade_or_upsell_vetoed(ongoing))

    def test_calm_tavern_allows_trade(self) -> None:
        calm = _pulse_response(opened=["gate_proactive_outreach"], urgent_refractory=False)
        self.assertFalse(is_trade_or_upsell_vetoed(calm))
        self.assertFalse(is_trade_or_upsell_vetoed(calm["snapshot"]))  # live_connectome() shape

    def test_urgent_gate_vetoes_even_with_outreach_gate_open(self) -> None:
        both = _pulse_response(
            opened=["gate_urgent_escalation", "gate_proactive_outreach"], urgent_refractory=True
        )
        self.assertTrue(is_trade_or_upsell_vetoed(both))

    def test_pulse_only_payloads_keep_working(self) -> None:
        self.assertTrue(is_trade_or_upsell_vetoed({"pulse": {"opened_motor_gates": ["gate_urgent_escalation"]}}))
        self.assertFalse(is_trade_or_upsell_vetoed({"pulse": {"opened_motor_gates": ["gate_proactive_outreach"]}}))


class GabaBrakeTests(unittest.TestCase):
    def test_default_threshold_matches_engine_brake(self) -> None:
        self.assertEqual(DEFAULT_GABA_VETO_THRESHOLD, 0.55)
        below = _pulse_response(opened=[], urgent_refractory=False, gaba=0.54)
        at = _pulse_response(opened=[], urgent_refractory=False, gaba=0.55)
        self.assertFalse(is_trade_or_upsell_vetoed(below))
        self.assertTrue(is_trade_or_upsell_vetoed(at))

    def test_threshold_is_configurable(self) -> None:
        mid = _pulse_response(opened=[], urgent_refractory=False, gaba=0.6)
        self.assertFalse(is_trade_or_upsell_vetoed(mid, gaba_threshold=0.72))


class BusArbiterTests(unittest.TestCase):
    def test_bus_upsell_block_and_red_zone_veto(self) -> None:
        self.assertTrue(is_trade_or_upsell_vetoed({"bus_result": {"upsell_blocked": True, "risk_zone": "green"}}))
        self.assertTrue(is_trade_or_upsell_vetoed({"bus_result": {"upsell_blocked": False, "risk_zone": "red"}}))
        self.assertFalse(
            is_trade_or_upsell_vetoed(
                {"bus_result": {"upsell_blocked": False, "risk_zone": "green", "action_conformal_zone": "green"}}
            )
        )


class FailClosedTests(unittest.TestCase):
    def test_unrecognised_or_malformed_payloads_veto(self) -> None:
        cases: list[Any] = [
            {},
            {"status": "online"},
            {"neurotransmitters": {"GABA": "high"}},
            {"neurotransmitters": {"DA": 0.3}},
            {"neurotransmitters": {"GABA": float("nan")}},
            {"neurotransmitters": [0.1, 0.2]},
            {"pulse": {"opened_motor_gates": "gate_urgent_escalation"}},
            {"snapshot": {"neurons": "n/a"}},
            {"bus_result": {"upsell_blocked": None}},
            {"neurotransmitters": {"GABA": float("-inf")}},
            {"neurotransmitters": {"GABA": float("inf")}},
            {"neurotransmitters": {"GABA": -0.2}},
            {"neurotransmitters": {"GABA": False}},
            {"neurotransmitters": {"GABA": "0.1"}},
            None,
        ]
        for case in cases:
            with self.subTest(case=case):
                self.assertTrue(is_trade_or_upsell_vetoed(case))


    def test_red_zone_is_matched_regardless_of_case_and_padding(self) -> None:
        for zone in ("RED", "Red", " red ", "red\n"):
            with self.subTest(zone=zone):
                self.assertTrue(is_trade_or_upsell_vetoed({"risk_zone": zone}))
                self.assertTrue(is_trade_or_upsell_vetoed({"action_conformal_zone": zone}))

    def test_a_valid_low_gaba_still_permits_trade(self) -> None:
        self.assertFalse(is_trade_or_upsell_vetoed({"neurotransmitters": {"GABA": 0.0}}))
        self.assertFalse(is_trade_or_upsell_vetoed({"neurotransmitters": {"GABA": 0}}))

    def test_threshold_must_be_a_finite_number(self) -> None:
        for bad in (float("nan"), float("inf"), True):
            with self.subTest(threshold=bad), self.assertRaises(ValueError):
                is_trade_or_upsell_vetoed({"neurotransmitters": {"GABA": 0.1}}, gaba_threshold=bad)


if __name__ == "__main__":
    unittest.main()
