"""RFC 8785 conformance tests for `brainengine.jcs`."""

from __future__ import annotations

import hashlib
import importlib.util
import math
import random
import struct
import unittest

from brainengine import jcs_canonicalize, jcs_sha256

# RFC 8785 Appendix B: IEEE-754 bit patterns and their mandated JSON serialization.
APPENDIX_B_NUMBERS: tuple[tuple[str, str], ...] = (
    ("0000000000000000", "0"),
    ("8000000000000000", "0"),
    ("0000000000000001", "5e-324"),
    ("8000000000000001", "-5e-324"),
    ("7fefffffffffffff", "1.7976931348623157e+308"),
    ("ffefffffffffffff", "-1.7976931348623157e+308"),
    ("4340000000000000", "9007199254740992"),
    ("c340000000000000", "-9007199254740992"),
    ("4430000000000000", "295147905179352830000"),
    ("44b52d02c7e14af5", "9.999999999999997e+22"),
    ("44b52d02c7e14af6", "1e+23"),
    ("44b52d02c7e14af7", "1.0000000000000001e+23"),
    ("444b1ae4d6e2ef4e", "999999999999999700000"),
    ("444b1ae4d6e2ef4f", "999999999999999900000"),
    ("444b1ae4d6e2ef50", "1e+21"),
    ("3eb0c6f7a0b5ed8c", "9.999999999999997e-7"),
    ("3eb0c6f7a0b5ed8d", "0.000001"),
    ("41b3de4355555553", "333333333.3333332"),
    ("41b3de4355555554", "333333333.33333325"),
    ("41b3de4355555555", "333333333.3333333"),
    ("41b3de4355555556", "333333333.3333334"),
    ("41b3de4355555557", "333333333.33333343"),
    ("becbf647612f3696", "-0.0000033333333333333333"),
    ("43143ff3c1cb0959", "1424953923781206.2"),
)


def _double(hex_bits: str) -> float:
    value: float = struct.unpack(">d", bytes.fromhex(hex_bits))[0]
    return value


class JcsNumberTests(unittest.TestCase):
    def test_rfc8785_appendix_b_vectors(self) -> None:
        for hex_bits, expected in APPENDIX_B_NUMBERS:
            with self.subTest(hex_bits=hex_bits):
                self.assertEqual(jcs_canonicalize(_double(hex_bits)), expected)

    def test_small_and_large_magnitudes_use_ecmascript_layout(self) -> None:
        cases = {
            5e-05: "0.00005",
            2.5e-05: "0.000025",
            3.2e-07: "3.2e-7",
            1e-09: "1e-9",
            1e-10: "1e-10",
            1e16: "10000000000000000",
            1e20: "100000000000000000000",
            10.0: "10",
            -1.5: "-1.5",
            0.1: "0.1",
        }
        for value, expected in cases.items():
            with self.subTest(value=value):
                self.assertEqual(jcs_canonicalize(value), expected)

    def test_integers_and_integral_floats_agree(self) -> None:
        self.assertEqual(jcs_sha256({"x": 10.0}), jcs_sha256({"x": 10}))
        self.assertEqual(jcs_canonicalize(2**53 - 1), "9007199254740991")
        self.assertEqual(jcs_canonicalize(-(2**53 - 1)), "-9007199254740991")

    def test_integers_outside_ijson_range_are_rejected(self) -> None:
        for value in (2**53, -(2**53), 2**60):
            with self.subTest(value=value), self.assertRaises(ValueError):
                jcs_canonicalize(value)

    def test_non_finite_numbers_are_rejected(self) -> None:
        for value in (float("nan"), float("inf"), float("-inf")):
            with self.subTest(value=value), self.assertRaises(ValueError):
                jcs_canonicalize(value)


class JcsStructureTests(unittest.TestCase):
    def test_rfc8785_member_sorting_by_utf16_code_units(self) -> None:
        # RFC 8785 §3.2.3 sorting example.
        obj = {
            "€": "Euro Sign",
            "\r": "Carriage Return",
            "דּ": "Hebrew Letter Dalet With Dagesh",
            "1": "One",
            "\U0001f600": "Emoji: Grinning Face",
            "\u0080": "Control",
            "ö": "Latin Small Letter O With Diaeresis",
        }
        expected = (
            '{"\\r":"Carriage Return","1":"One","\u0080":"Control",'
            '"ö":"Latin Small Letter O With Diaeresis","€":"Euro Sign",'
            '"\U0001f600":"Emoji: Grinning Face","דּ":"Hebrew Letter Dalet With Dagesh"}'
        )
        self.assertEqual(jcs_canonicalize(obj), expected)

    def test_strings_are_literal_utf8_with_minimal_escapes(self) -> None:
        self.assertEqual(
            jcs_canonicalize({"s": "\u041e\u0442\u0435\u043b\u044c\u0001\n\t\"\\/\u2028\u007f"}),
            '{"s":"\u041e\u0442\u0435\u043b\u044c\\u0001\\n\\t\\"\\\\/\u2028\u007f"}',
        )

    def test_rfc8785_section_3_2_2_example(self) -> None:
        obj = {
            "numbers": [333333333.33333329, 1e30, 4.50, 2e-3, 0.000000000000000000000000001],
            "string": "\u20ac$\u000f\u000aA'\u0042\u0022\u005c\\\"/",
            "literals": [None, True, False],
        }
        expected = (
            '{"literals":[null,true,false],'
            '"numbers":[333333333.3333333,1e+30,4.5,0.002,1e-27],'
            '"string":"\u20ac$\\u000f\\nA\'B\\"\\\\\\\\\\"/"}'
        )
        self.assertEqual(jcs_canonicalize(obj), expected)
        self.assertEqual(jcs_sha256(obj), hashlib.sha256(expected.encode("utf-8")).hexdigest())

    def test_invalid_inputs_are_rejected(self) -> None:
        with self.assertRaises(TypeError):
            jcs_canonicalize({1: "non-string member name"})
        with self.assertRaises(ValueError):
            jcs_canonicalize("lone surrogate \ud800")
        with self.assertRaises(TypeError):
            jcs_canonicalize({"x": object()})


@unittest.skipUnless(importlib.util.find_spec("rfc8785"), "optional reference implementation not installed")
class JcsDifferentialTests(unittest.TestCase):
    def test_matches_reference_implementation_on_random_doubles(self) -> None:
        import rfc8785

        rng = random.Random(8785)
        checked = 0
        while checked < 20_000:
            value = _double(rng.getrandbits(64).to_bytes(8, "big").hex())
            if not math.isfinite(value):
                continue
            self.assertEqual(jcs_canonicalize(value), rfc8785.dumps(value).decode(), msg=repr(value))
            checked += 1


if __name__ == "__main__":
    unittest.main()
