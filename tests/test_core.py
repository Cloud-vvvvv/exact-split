"""Allocation behaviour: exactness, tie-breaks, refunds, caps."""

import itertools
import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from exact_split.core import ExactSplitError, allocate  # noqa: E402


def allocations(receipt):
    return [r["allocation_minor"] for r in receipt["recipients"]]


def by_name(receipt):
    return {r["name"]: r["allocation_minor"] for r in receipt["recipients"]}


class TestBasicAllocation(unittest.TestCase):
    def test_equal_three_way_hundred(self):
        receipt = allocate(10000, ["Alice", "Bob", "Carol"],
                           [Fraction(1)] * 3)
        self.assertEqual(allocations(receipt), [3334, 3333, 3333])
        self.assertTrue(receipt["balanced"])
        self.assertEqual(receipt["sum_allocations_minor"], 10000)

    def test_single_recipient_gets_everything(self):
        receipt = allocate(12345, ["Solo"], [Fraction(7)])
        self.assertEqual(allocations(receipt), [12345])

    def test_single_recipient_refund(self):
        receipt = allocate(-12345, ["Solo"], [Fraction(7)])
        self.assertEqual(allocations(receipt), [-12345])

    def test_zero_total_all_zero(self):
        receipt = allocate(0, ["A", "B"], [Fraction(3), Fraction(1)])
        self.assertEqual(allocations(receipt), [0, 0])
        self.assertTrue(receipt["balanced"])
        self.assertEqual(receipt["remainder_units_distributed"], 0)

    def test_one_cent_two_people(self):
        receipt = allocate(1, ["Alice", "Bob"], [Fraction(1), Fraction(1)])
        self.assertEqual(allocations(receipt), [1, 0])

    def test_exact_quotas_no_remainder_units(self):
        receipt = allocate(100, ["A", "B"], [Fraction(1), Fraction(3)])
        self.assertEqual(allocations(receipt), [25, 75])
        self.assertEqual(receipt["remainder_units_distributed"], 0)
        self.assertFalse(any(r["received_remainder_unit"]
                             for r in receipt["recipients"]))

    def test_weighted_decimal_weights(self):
        # weights 2 : 1.5 : 0.5 over 100001 minor units
        receipt = allocate(
            100001, ["Alice", "Bob", "Carol"],
            [Fraction(2), Fraction(3, 2), Fraction(1, 2)],
        )
        self.assertEqual(allocations(receipt), [50001, 37500, 12500])
        self.assertEqual(sum(allocations(receipt)), 100001)

    def test_receipt_audit_fields(self):
        receipt = allocate(10000, ["Alice", "Bob", "Carol"],
                           [Fraction(1)] * 3)
        alice = receipt["recipients"][0]
        self.assertEqual(alice["quota_minor"], "10000/3")
        self.assertEqual(alice["floor_minor"], 3333)
        self.assertEqual(alice["remainder"], "1/3")
        self.assertEqual(alice["remainder_rank"], 1)
        self.assertTrue(alice["received_remainder_unit"])
        self.assertEqual(alice["allocation"], "33.34")
        self.assertIn("tie_break", receipt)
        self.assertIn("method", receipt)

    def test_deterministic_repeated_calls(self):
        args = (99991, ["A", "B", "C", "D"],
                [Fraction(1), Fraction(2), Fraction(3), Fraction(4)])
        self.assertEqual(allocate(*args), allocate(*args))


class TestTieBreak(unittest.TestCase):
    def test_name_breaks_equal_remainder_and_weight(self):
        # Input order is Carol, Bob, Alice; equal remainders and weights,
        # so name order decides: Alice and Bob get the two leftover cents.
        receipt = allocate(10001, ["Carol", "Bob", "Alice"],
                           [Fraction(1)] * 3)
        self.assertEqual(by_name(receipt),
                         {"Alice": 3334, "Bob": 3334, "Carol": 3333})
        ranks = {r["name"]: r["remainder_rank"] for r in receipt["recipients"]}
        self.assertEqual(ranks, {"Alice": 1, "Bob": 2, "Carol": 3})

    def test_permutation_invariance(self):
        people = [("Alice", Fraction(2)), ("Bob", Fraction(1)),
                  ("Carol", Fraction(1)), ("Dan", Fraction(3))]
        expected = None
        for perm in itertools.permutations(people):
            receipt = allocate(100003, [p[0] for p in perm],
                               [p[1] for p in perm])
            result = by_name(receipt)
            if expected is None:
                expected = result
            self.assertEqual(result, expected)

    def test_larger_weight_breaks_remainder_tie(self):
        # Quotas 0.5 and 1.5: remainders tie at 1/2, larger weight wins
        # the single leftover unit even though its name sorts later.
        receipt = allocate(2, ["Aaron", "Zoe"],
                           [Fraction(1), Fraction(3)])
        self.assertEqual(by_name(receipt), {"Aaron": 0, "Zoe": 2})

    def test_remainder_beats_weight(self):
        # Quotas 4.2 and 2.8: the smaller weight has the larger
        # remainder and must win the leftover unit.
        receipt = allocate(7, ["Heavy", "Light"],
                           [Fraction(3), Fraction(2)])
        self.assertEqual(by_name(receipt), {"Heavy": 4, "Light": 3})

    def test_name_tiebreak_is_codepoint_order(self):
        # 'B' (U+0042) sorts before 'a' (U+0061): Bob outranks alice.
        receipt = allocate(1, ["alice", "Bob"],
                           [Fraction(1), Fraction(1)])
        self.assertEqual(by_name(receipt), {"alice": 0, "Bob": 1})

    def test_original_index_is_final_tiebreak(self):
        # Duplicate names are refused at the request layer, but the core
        # still defines behaviour: identical name+weight+remainder falls
        # back to original position.
        receipt = allocate(1, ["Same", "Same"],
                           [Fraction(1), Fraction(1)])
        self.assertEqual(allocations(receipt), [1, 0])


class TestZeroWeight(unittest.TestCase):
    def test_zero_weight_gets_exactly_zero(self):
        receipt = allocate(10001, ["Alice", "Bob", "Ghost"],
                           [Fraction(1), Fraction(1), Fraction(0)])
        self.assertEqual(by_name(receipt)["Ghost"], 0)

    def test_zero_weight_never_gets_remainder_unit(self):
        # One cent, two positive weights and a zero weight whose name
        # would sort first: the cent must still go to a positive weight.
        receipt = allocate(1, ["Aaa Ghost", "Bob", "Carol"],
                           [Fraction(0), Fraction(1), Fraction(1)])
        self.assertEqual(by_name(receipt)["Aaa Ghost"], 0)
        ghost = receipt["recipients"][0]
        self.assertFalse(ghost["received_remainder_unit"])
        self.assertEqual(ghost["quota_minor"], "0")
        self.assertEqual(ghost["remainder"], "0")


class TestRefund(unittest.TestCase):
    def test_refund_negates_charge_exactly(self):
        names = ["Alice", "Bob", "Carol"]
        weights = [Fraction(2), Fraction(1), Fraction(1)]
        charge = allocate(10001, names, weights)
        refund = allocate(-10001, names, weights)
        self.assertEqual(allocations(refund),
                         [-a for a in allocations(charge)])
        self.assertEqual(sum(allocations(refund)), -10001)
        self.assertTrue(refund["balanced"])

    def test_refund_audit_fields_signed(self):
        receipt = allocate(-1000, ["Alice", "Bob", "Carol"],
                           [Fraction(1)] * 3)
        alice = receipt["recipients"][0]
        self.assertEqual(alice["quota_minor"], "-1000/3")
        self.assertEqual(alice["floor_minor"], -333)  # truncation toward 0
        self.assertEqual(alice["remainder"], "1/3")
        self.assertEqual(alice["allocation_minor"], -334)
        self.assertEqual(alice["allocation"], "-3.34")
        self.assertIn("refund", receipt["direction"])


class TestCapsAndExtremes(unittest.TestCase):
    def test_huge_total_at_cap_exact(self):
        receipt = allocate(10**18, ["A", "B", "C"], [Fraction(1)] * 3)
        self.assertEqual(sum(allocations(receipt)), 10**18)
        for entry in receipt["recipients"]:
            quota = Fraction(10**18, 3)
            self.assertLess(abs(entry["allocation_minor"] - quota), 1)

    def test_huge_weights(self):
        receipt = allocate(100, ["A", "B"],
                           [Fraction(10**12), Fraction(10**12)])
        self.assertEqual(allocations(receipt), [50, 50])

    def test_tiny_vs_huge_weight(self):
        receipt = allocate(
            10**12, ["Tiny", "Huge"],
            [Fraction(1, 10**12), Fraction(10**12)],
        )
        self.assertEqual(sum(allocations(receipt)), 10**12)
        self.assertEqual(by_name(receipt)["Tiny"], 0)

    def test_many_recipients(self):
        names = [f"Person {i:04d}" for i in range(1000)]
        receipt = allocate(999999, names, [Fraction(1)] * 1000)
        self.assertEqual(sum(allocations(receipt)), 999999)
        self.assertTrue(all(a in (999, 1000) for a in allocations(receipt)))

    def test_exponent_zero_formatting(self):
        receipt = allocate(100, ["A", "B"], [Fraction(1), Fraction(1)],
                           exponent=0)
        self.assertEqual(receipt["total"], "100")
        self.assertEqual(receipt["recipients"][0]["allocation"], "50")

    def test_exponent_three_formatting(self):
        receipt = allocate(1234, ["A"], [Fraction(1)], exponent=3)
        self.assertEqual(receipt["total"], "1.234")


class TestCoreRejects(unittest.TestCase):
    def test_bool_total_rejected(self):
        with self.assertRaises(ExactSplitError):
            allocate(True, ["A"], [Fraction(1)])

    def test_float_total_rejected(self):
        with self.assertRaises(ExactSplitError):
            allocate(10.5, ["A"], [Fraction(1)])

    def test_total_over_cap_rejected(self):
        with self.assertRaises(ExactSplitError) as caught:
            allocate(10**18 + 1, ["A"], [Fraction(1)])
        self.assertEqual(caught.exception.code, "amount_too_large")

    def test_negative_total_over_cap_rejected(self):
        with self.assertRaises(ExactSplitError):
            allocate(-(10**18 + 1), ["A"], [Fraction(1)])

    def test_empty_recipients_rejected(self):
        with self.assertRaises(ExactSplitError) as caught:
            allocate(100, [], [])
        self.assertEqual(caught.exception.code, "empty_recipients")

    def test_all_zero_weights_rejected(self):
        with self.assertRaises(ExactSplitError) as caught:
            allocate(100, ["A", "B"], [Fraction(0), Fraction(0)])
        self.assertEqual(caught.exception.code, "all_zero_weights")

    def test_negative_weight_rejected(self):
        with self.assertRaises(ExactSplitError):
            allocate(100, ["A", "B"], [Fraction(2), Fraction(-1)])

    def test_float_weight_rejected(self):
        with self.assertRaises(ExactSplitError):
            allocate(100, ["A"], [1.5])

    def test_bool_weight_rejected(self):
        with self.assertRaises(ExactSplitError):
            allocate(100, ["A"], [True])

    def test_length_mismatch_rejected(self):
        with self.assertRaises(ExactSplitError):
            allocate(100, ["A", "B"], [Fraction(1)])


class TestWithinOneUnit(unittest.TestCase):
    CASES = [
        (1, [1, 1, 1]),
        (2, [1, 1, 1]),
        (100, [1, 2, 3, 4, 5]),
        (99991, [7, 11, 13]),
        (5, [1, 100]),
        (10**15 + 1, [3, 5, 7, 11]),
        (-777, [2, 3, 5]),
    ]

    def test_each_allocation_within_one_of_quota(self):
        for total, raw_weights in self.CASES:
            with self.subTest(total=total, weights=raw_weights):
                weights = [Fraction(w) for w in raw_weights]
                names = [f"P{i}" for i in range(len(weights))]
                receipt = allocate(total, names, weights)
                total_weight = sum(weights)
                for entry, weight in zip(receipt["recipients"], weights):
                    quota = Fraction(total) * weight / total_weight
                    self.assertLess(
                        abs(Fraction(entry["allocation_minor"]) - quota), 1
                    )
                self.assertEqual(sum(allocations(receipt)), total)


if __name__ == "__main__":
    unittest.main()
