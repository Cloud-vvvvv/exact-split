"""Hostile request validation: structure, types, duplicates, names."""

import copy
import sys
import unittest
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from exact_split.core import ExactSplitError, parse_request  # noqa: E402

VALID = {
    "total": "100.00",
    "recipients": [
        {"name": "Alice", "weight": "2"},
        {"name": "Bob", "weight": "1"},
    ],
}


def mutated(mutator):
    request = copy.deepcopy(VALID)
    mutator(request)
    return request


class RequestTestCase(unittest.TestCase):
    def assertRejected(self, request, code=None):
        with self.assertRaises(ExactSplitError) as caught:
            parse_request(request)
        if code is not None:
            self.assertEqual(caught.exception.code, code)
        # Every rejection is structured: code, message, path all present.
        self.assertTrue(caught.exception.code)
        self.assertTrue(caught.exception.message)
        self.assertTrue(caught.exception.path)
        return caught.exception


class TestValidRequests(RequestTestCase):
    def test_minimal_valid(self):
        receipt = parse_request(copy.deepcopy(VALID))
        self.assertTrue(receipt["balanced"])
        self.assertEqual(receipt["total_minor"], 10000)

    def test_total_minor_integer(self):
        receipt = parse_request(mutated(
            lambda r: (r.pop("total"), r.update(total_minor=9999))))
        self.assertEqual(receipt["total_minor"], 9999)
        self.assertEqual(receipt["total"], "99.99")

    def test_total_minor_negative_refund(self):
        receipt = parse_request(mutated(
            lambda r: (r.pop("total"), r.update(total_minor=-9999))))
        self.assertEqual(receipt["sum_allocations_minor"], -9999)

    def test_exponent_zero(self):
        receipt = parse_request({
            "total": "100", "currency_exponent": 0,
            "recipients": [{"name": "A", "weight": "1"},
                           {"name": "B", "weight": "1"}],
        })
        self.assertEqual(receipt["total_minor"], 100)

    def test_exponent_three(self):
        receipt = parse_request({
            "total": "1.234", "currency_exponent": 3,
            "recipients": [{"name": "A", "weight": "1"}],
        })
        self.assertEqual(receipt["total_minor"], 1234)
        self.assertEqual(receipt["recipients"][0]["allocation"], "1.234")

    def test_unicode_names(self):
        receipt = parse_request({
            "total": "10.00",
            "recipients": [{"name": "小明", "weight": "1"},
                           {"name": "Zoë 🎉", "weight": "1"}],
        })
        self.assertTrue(receipt["balanced"])

    def test_zero_weight_recipient_allowed(self):
        receipt = parse_request(mutated(
            lambda r: r["recipients"].append(
                {"name": "Ghost", "weight": "0"})))
        ghost = receipt["recipients"][-1]
        self.assertEqual(ghost["allocation_minor"], 0)

    def test_thousand_recipients_allowed(self):
        receipt = parse_request({
            "total": "10.00",
            "recipients": [{"name": f"P{i}", "weight": "1"}
                           for i in range(1000)],
        })
        self.assertTrue(receipt["balanced"])


class TestTopLevelShape(RequestTestCase):
    def test_top_level_array_rejected(self):
        self.assertRejected([1, 2, 3], "invalid_type")

    def test_top_level_string_rejected(self):
        self.assertRejected("split this", "invalid_type")

    def test_top_level_null_rejected(self):
        self.assertRejected(None, "invalid_type")

    def test_top_level_number_rejected(self):
        self.assertRejected(42, "invalid_type")

    def test_top_level_bool_rejected(self):
        self.assertRejected(True, "invalid_type")

    def test_empty_object_rejected(self):
        self.assertRejected({}, "missing_field")

    def test_unknown_field_rejected(self):
        self.assertRejected(mutated(lambda r: r.update(tip="5.00")),
                            "unknown_field")

    def test_misspelled_field_rejected(self):
        self.assertRejected(mutated(lambda r: r.update(totals="5.00")),
                            "unknown_field")

    def test_missing_recipients_rejected(self):
        self.assertRejected({"total": "1.00"}, "missing_field")

    def test_missing_total_rejected(self):
        self.assertRejected(
            {"recipients": [{"name": "A", "weight": "1"}]}, "missing_field")

    def test_both_totals_rejected(self):
        self.assertRejected(mutated(lambda r: r.update(total_minor=10000)),
                            "conflicting_fields")


class TestTotalTypes(RequestTestCase):
    def test_total_float_rejected(self):
        self.assertRejected(mutated(lambda r: r.update(total=100.0)),
                            "invalid_type")

    def test_total_int_rejected_as_money_string(self):
        # An integer total is ambiguous (major or minor units?) -- the
        # caller must say total_minor if they mean minor units.
        self.assertRejected(mutated(lambda r: r.update(total=100)),
                            "invalid_type")

    def test_total_bool_rejected(self):
        self.assertRejected(mutated(lambda r: r.update(total=True)),
                            "invalid_type")

    def test_total_null_rejected(self):
        self.assertRejected(mutated(lambda r: r.update(total=None)),
                            "invalid_type")

    def test_total_minor_float_rejected(self):
        self.assertRejected(mutated(
            lambda r: (r.pop("total"), r.update(total_minor=100.0))),
            "invalid_type")

    def test_total_minor_bool_rejected(self):
        self.assertRejected(mutated(
            lambda r: (r.pop("total"), r.update(total_minor=True))),
            "invalid_type")

    def test_total_minor_string_rejected(self):
        self.assertRejected(mutated(
            lambda r: (r.pop("total"), r.update(total_minor="10000"))),
            "invalid_type")

    def test_total_minor_over_cap_rejected(self):
        self.assertRejected(mutated(
            lambda r: (r.pop("total"), r.update(total_minor=10**18 + 1))),
            "amount_too_large")


class TestExponent(RequestTestCase):
    def test_exponent_bool_rejected(self):
        self.assertRejected(
            mutated(lambda r: r.update(currency_exponent=True)),
            "invalid_type")

    def test_exponent_float_rejected(self):
        self.assertRejected(
            mutated(lambda r: r.update(currency_exponent=2.0)),
            "invalid_type")

    def test_exponent_string_rejected(self):
        self.assertRejected(
            mutated(lambda r: r.update(currency_exponent="2")),
            "invalid_type")

    def test_exponent_negative_rejected(self):
        self.assertRejected(
            mutated(lambda r: r.update(currency_exponent=-1)),
            "invalid_exponent")

    def test_exponent_too_large_rejected(self):
        self.assertRejected(
            mutated(lambda r: r.update(currency_exponent=7)),
            "invalid_exponent")

    def test_exponent_six_accepted(self):
        receipt = parse_request({
            "total": "0.000001", "currency_exponent": 6,
            "recipients": [{"name": "A", "weight": "1"}],
        })
        self.assertEqual(receipt["total_minor"], 1)


class TestRecipientsShape(RequestTestCase):
    def test_recipients_not_array(self):
        self.assertRejected(mutated(lambda r: r.update(recipients="Alice")),
                            "invalid_type")

    def test_recipients_object_not_array(self):
        self.assertRejected(mutated(
            lambda r: r.update(recipients={"Alice": "1"})), "invalid_type")

    def test_recipients_empty(self):
        self.assertRejected(mutated(lambda r: r.update(recipients=[])),
                            "empty_recipients")

    def test_recipients_too_many(self):
        self.assertRejected({
            "total": "1.00",
            "recipients": [{"name": f"P{i}", "weight": "1"}
                           for i in range(1001)],
        }, "too_many_recipients")

    def test_recipient_not_object(self):
        self.assertRejected(mutated(
            lambda r: r.update(recipients=["Alice"])), "invalid_type")

    def test_recipient_null(self):
        self.assertRejected(mutated(
            lambda r: r.update(recipients=[None])), "invalid_type")

    def test_recipient_missing_name(self):
        self.assertRejected(mutated(
            lambda r: r["recipients"][0].pop("name")), "missing_field")

    def test_recipient_missing_weight(self):
        self.assertRejected(mutated(
            lambda r: r["recipients"][0].pop("weight")), "missing_field")

    def test_recipient_unknown_field(self):
        self.assertRejected(mutated(
            lambda r: r["recipients"][0].update(share="50%")),
            "unknown_field")

    def test_all_zero_weights(self):
        self.assertRejected(mutated(
            lambda r: [x.update(weight="0") for x in r["recipients"]]),
            "all_zero_weights")

    def test_negative_weight(self):
        self.assertRejected(mutated(
            lambda r: r["recipients"][0].update(weight="-1")),
            "invalid_weight")

    def test_weight_bool(self):
        self.assertRejected(mutated(
            lambda r: r["recipients"][0].update(weight=True)),
            "invalid_type")

    def test_weight_int(self):
        self.assertRejected(mutated(
            lambda r: r["recipients"][0].update(weight=2)), "invalid_type")

    def test_weight_float(self):
        self.assertRejected(mutated(
            lambda r: r["recipients"][0].update(weight=1.5)),
            "invalid_type")

    def test_weight_null(self):
        self.assertRejected(mutated(
            lambda r: r["recipients"][0].update(weight=None)),
            "invalid_type")

    def test_error_path_points_at_field(self):
        error = self.assertRejected(mutated(
            lambda r: r["recipients"][1].update(weight="heavy")))
        self.assertEqual(error.path, "recipients[1].weight")


class TestNames(RequestTestCase):
    def with_name(self, name):
        return mutated(lambda r: r["recipients"][0].update(name=name))

    def test_duplicate_names_rejected(self):
        self.assertRejected(mutated(
            lambda r: r["recipients"][1].update(name="Alice")),
            "duplicate_recipient")

    def test_duplicate_after_unicode_normalisation_rejected(self):
        # "Café" composed vs decomposed: same name, different code points.
        request = {
            "total": "1.00",
            "recipients": [
                {"name": "Caf\u00e9", "weight": "1"},
                {"name": "Cafe\u0301", "weight": "1"},
            ],
        }
        self.assertRejected(request, "duplicate_recipient")

    def test_case_different_names_are_distinct(self):
        receipt = parse_request(mutated(
            lambda r: r["recipients"][1].update(name="alice")))
        self.assertTrue(receipt["balanced"])

    def test_empty_name_rejected(self):
        self.assertRejected(self.with_name(""), "invalid_name")

    def test_whitespace_name_rejected(self):
        self.assertRejected(self.with_name("   "), "invalid_name")

    def test_padded_name_rejected(self):
        self.assertRejected(self.with_name(" Alice"), "invalid_name")

    def test_trailing_padded_name_rejected(self):
        self.assertRejected(self.with_name("Alice "), "invalid_name")

    def test_name_too_long_rejected(self):
        self.assertRejected(self.with_name("A" * 101), "invalid_name")

    def test_name_at_limit_accepted(self):
        receipt = parse_request(self.with_name("A" * 100))
        self.assertTrue(receipt["balanced"])

    def test_name_with_newline_rejected(self):
        self.assertRejected(self.with_name("Alice\nBob"), "invalid_name")

    def test_name_with_escape_rejected(self):
        self.assertRejected(self.with_name("Alice\x1b[31m"), "invalid_name")

    def test_name_with_nul_rejected(self):
        self.assertRejected(self.with_name("Alice\x00"), "invalid_name")

    def test_name_with_lone_surrogate_rejected(self):
        self.assertRejected(self.with_name("Alice\ud800"), "invalid_name")

    def test_name_not_string_rejected(self):
        self.assertRejected(self.with_name(42), "invalid_type")

    def test_name_bool_rejected(self):
        self.assertRejected(self.with_name(True), "invalid_type")

    def test_name_null_rejected(self):
        self.assertRejected(self.with_name(None), "invalid_type")


if __name__ == "__main__":
    unittest.main()
