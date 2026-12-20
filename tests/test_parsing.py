"""Parser accept/reject corpus.

Each table row becomes its own test method (generated at the bottom of
this file), so the unittest count reflects the number of hostile cases
actually exercised, and a failure names the exact input that broke.
"""

import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from exact_split.core import (  # noqa: E402
    ExactSplitError,
    format_minor,
    parse_money_to_minor,
    parse_weight,
)

# (label, value, exponent, expected minor units)
MONEY_ACCEPT = [
    ("zero", "0", 2, 0),
    ("zero_with_fraction", "0.00", 2, 0),
    ("one_cent", "0.01", 2, 1),
    ("ten_cents_short_fraction", "0.1", 2, 10),
    ("whole_units", "1", 2, 100),
    ("one_fraction_digit_padded", "1.2", 2, 120),
    ("two_fraction_digits", "1.23", 2, 123),
    ("plain_thousands", "1234.56", 2, 123456),
    ("grouped_thousands", "1,234.56", 2, 123456),
    ("grouped_millions", "1,234,567.89", 2, 123456789),
    ("grouped_no_fraction", "12,345", 2, 1234500),
    ("grouped_six_digits", "123,456", 2, 12345600),
    ("fullwidth_digits", "１２３.４５", 2, 12345),
    ("fullwidth_grouped", "１,２３４", 2, 123400),
    ("fullwidth_zero", "０.０１", 2, 1),
    ("negative_refund", "-1.23", 2, -123),
    ("negative_one_cent", "-0.01", 2, -1),
    ("negative_grouped", "-1,234.56", 2, -123456),
    ("exponent_zero", "100", 0, 100),
    ("exponent_zero_negative", "-100", 0, -100),
    ("exponent_three", "1.234", 3, 1234),
    ("exponent_three_padded", "1.2", 3, 1200),
    ("exponent_six_smallest", "0.000001", 6, 1),
    ("at_cap", "10000000000000000.00", 2, 10**18),
    ("just_under_cap", "9999999999999999.99", 2, 999999999999999999),
    ("negative_at_cap", "-10000000000000000.00", 2, -10**18),
]

# (label, value, exponent) -- every one must raise ExactSplitError
MONEY_REJECT = [
    ("empty", "", 2),
    ("single_space", " ", 2),
    ("leading_space", " 1.00", 2),
    ("trailing_space", "1.00 ", 2),
    ("internal_space", "1 000", 2),
    ("tab", "\t1.00", 2),
    ("newline", "1.00\n", 2),
    ("nan", "NaN", 2),
    ("nan_lower", "nan", 2),
    ("inf", "inf", 2),
    ("negative_inf", "-inf", 2),
    ("infinity_word", "Infinity", 2),
    ("scientific", "1e3", 2),
    ("scientific_upper", "1E3", 2),
    ("scientific_negative_exponent", "1e-3", 2),
    ("hex", "0x10", 2),
    ("hex_upper", "0XFF", 2),
    ("binary", "0b101", 2),
    ("octal", "0o17", 2),
    ("underscore_grouping", "1_000.00", 2),
    ("leading_plus", "+1.00", 2),
    ("double_plus", "++1", 2),
    ("double_minus", "--1", 2),
    ("minus_only", "-", 2),
    ("dollar_prefix", "$1.00", 2),
    ("dollar_suffix", "1.00$", 2),
    ("euro_prefix", "€1.00", 2),
    ("pound_prefix", "£1.00", 2),
    ("yuan_suffix", "1.00元", 2),
    ("ambiguous_comma_decimal", "1,23", 2),
    ("bad_grouping_two_digits", "12,34", 2),
    ("bad_grouping_four_digits", "1,2345", 2),
    ("bad_grouping_first_group_four", "1234,567", 2),
    ("leading_comma", ",123", 2),
    ("trailing_comma", "123,", 2),
    ("double_comma", "1,,234", 2),
    ("grouped_leading_zero", "0,123", 2),
    ("leading_zeros", "01.00", 2),
    ("double_zero_fraction", "00.50", 2),
    ("leading_zeros_integer", "007", 2),
    ("no_integer_part", ".50", 2),
    ("trailing_decimal_point", "100.", 2),
    ("two_decimal_points", "1.2.3", 2),
    ("double_decimal_point", "1..2", 2),
    ("comma_in_fraction", "1,234.5,6", 2),
    ("negative_zero", "-0", 2),
    ("negative_zero_fraction", "-0.00", 2),
    ("fullwidth_decimal_point", "１２３．４５", 2),
    ("fullwidth_comma", "１，２３４", 2),
    ("arabic_indic_digits", "١٢٣", 2),
    ("excess_precision_cents", "1.234", 2),
    ("excess_precision_exponent_zero", "100.0", 0),
    ("excess_precision_exponent_three", "1.2345", 3),
    ("over_cap", "10000000000000000.01", 2),
    ("way_over_cap", "99999999999999999.99", 2),
    ("absurd_length", "1" * 41, 2),
    ("absurd_length_fraction", "0." + "1" * 39, 2),
    ("fraction_slash", "1/2", 2),
    ("time_like", "1:00", 2),
    ("word", "one", 2),
    ("trailing_letter", "1a", 2),
    ("leading_letter", "a1", 2),
    ("internal_minus", "1-2", 2),
    ("internal_plus", "1+2", 2),
    ("percent", "50%", 2),
    ("parenthesised_negative", "(1.00)", 2),
    ("none", None, 2),
    ("true_bool", True, 2),
    ("false_bool", False, 2),
    ("json_integer", 100, 2),
    ("json_float", 10.5, 2),
    ("json_array", [100], 2),
    ("json_object", {"amount": 100}, 2),
]

# (label, value, expected Fraction)
WEIGHT_ACCEPT = [
    ("zero", "0", Fraction(0)),
    ("zero_fraction", "0.0", Fraction(0)),
    ("one", "1", Fraction(1)),
    ("two_point_five", "2.5", Fraction(5, 2)),
    ("tenth_exact", "0.1", Fraction(1, 10)),
    ("third_ish_decimal", "0.333", Fraction(333, 1000)),
    ("grouped", "1,000", Fraction(1000)),
    ("fullwidth", "２.５", Fraction(5, 2)),
    ("smallest_allowed", "0.000000000001", Fraction(1, 10**12)),
    ("at_cap", "1000000000000", Fraction(10**12)),
    ("mixed", "123.456", Fraction(123456, 1000)),
    ("half", "0.5", Fraction(1, 2)),
]

WEIGHT_REJECT = [
    ("empty", ""),
    ("negative", "-1"),
    ("negative_zero", "-0"),
    ("negative_fraction", "-0.5"),
    ("leading_plus", "+1"),
    ("nan", "NaN"),
    ("inf", "inf"),
    ("scientific", "1e-3"),
    ("hex", "0x1"),
    ("underscore", "1_0"),
    ("ambiguous_comma", "1,23"),
    ("no_integer_part", ".5"),
    ("trailing_point", "1."),
    ("leading_zeros", "01"),
    ("leading_space", " 1"),
    ("trailing_space", "1 "),
    ("currency", "$1"),
    ("over_cap", "1000000000000.01"),
    ("way_over_cap", "9999999999999"),
    ("excess_fraction_digits", "0.0000000000001"),
    ("absurd_length", "1" * 41),
    ("two_points", "1.2.3"),
    ("none", None),
    ("true_bool", True),
    ("json_integer", 1),
    ("json_float", 1.5),
    ("json_array", [1]),
    ("word", "heavy"),
]


class TestMoneyAccept(unittest.TestCase):
    pass


class TestMoneyReject(unittest.TestCase):
    pass


class TestWeightAccept(unittest.TestCase):
    pass


class TestWeightReject(unittest.TestCase):
    pass


def _make_money_accept(value, exponent, expected):
    def test(self):
        self.assertEqual(parse_money_to_minor(value, exponent), expected)
    return test


def _make_money_reject(value, exponent):
    def test(self):
        with self.assertRaises(ExactSplitError) as caught:
            parse_money_to_minor(value, exponent)
        self.assertTrue(caught.exception.code)
        self.assertTrue(caught.exception.message)
    return test


def _make_weight_accept(value, expected):
    def test(self):
        result = parse_weight(value)
        self.assertIsInstance(result, Fraction)
        self.assertEqual(result, expected)
    return test


def _make_weight_reject(value):
    def test(self):
        with self.assertRaises(ExactSplitError):
            parse_weight(value)
    return test


for _label, _value, _exponent, _expected in MONEY_ACCEPT:
    setattr(TestMoneyAccept, f"test_accept_{_label}",
            _make_money_accept(_value, _exponent, _expected))
for _label, _value, _exponent in MONEY_REJECT:
    setattr(TestMoneyReject, f"test_reject_{_label}",
            _make_money_reject(_value, _exponent))
for _label, _value, _expected in WEIGHT_ACCEPT:
    setattr(TestWeightAccept, f"test_accept_{_label}",
            _make_weight_accept(_value, _expected))
for _label, _value in WEIGHT_REJECT:
    setattr(TestWeightReject, f"test_reject_{_label}",
            _make_weight_reject(_value))


class TestFormatMinor(unittest.TestCase):
    def test_cents(self):
        self.assertEqual(format_minor(123456, 2), "1234.56")

    def test_negative(self):
        self.assertEqual(format_minor(-123456, 2), "-1234.56")

    def test_zero(self):
        self.assertEqual(format_minor(0, 2), "0.00")

    def test_small_negative(self):
        self.assertEqual(format_minor(-1, 2), "-0.01")

    def test_exponent_zero(self):
        self.assertEqual(format_minor(100, 0), "100")

    def test_exponent_three_padding(self):
        self.assertEqual(format_minor(1200, 3), "1.200")

    def test_no_grouping_commas(self):
        self.assertNotIn(",", format_minor(123456789, 2))

    def test_rejects_bool(self):
        with self.assertRaises(ExactSplitError):
            format_minor(True, 2)

    def test_round_trip_through_parser(self):
        for minor in (0, 1, -1, 99, 100, 123456, -987654321, 10**18):
            self.assertEqual(
                parse_money_to_minor(format_minor(minor, 2), 2), minor
            )


if __name__ == "__main__":
    unittest.main()
