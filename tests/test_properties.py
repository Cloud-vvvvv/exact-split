"""Seeded property tests against an independent Fraction oracle.

The oracle below re-derives the expected allocation from the spec
(quota, floor, leftover, documented tie-break) without calling the
production allocation code, so a bug in ``allocate`` cannot rubber-stamp
itself.  All randomness is seeded: failures reproduce exactly.
"""

import random
import sys
import unittest
from fractions import Fraction
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from exact_split.core import (  # noqa: E402
    ExactSplitError,
    allocate,
    format_minor,
    parse_money_to_minor,
    parse_request,
)

SEED = 20261221
CASES = 600


def oracle(total_minor, names, weights):
    """Expected {name: allocation} straight from the specification."""
    sign = -1 if total_minor < 0 else 1
    magnitude = abs(total_minor)
    total_weight = sum(weights)
    quotas = [Fraction(magnitude) * w / total_weight for w in weights]
    floors = [q.numerator // q.denominator for q in quotas]
    remainders = [q - f for q, f in zip(quotas, floors)]
    leftover = magnitude - sum(floors)
    ranked = sorted(
        range(len(names)),
        key=lambda i: (-remainders[i], -weights[i], names[i], i),
    )
    extra = set(ranked[:leftover])
    return {
        names[i]: sign * (floors[i] + (1 if i in extra else 0))
        for i in range(len(names))
    }


def random_case(rng):
    n = rng.randint(1, 12)
    names = [f"Person-{i}-{rng.choice('abcdefghxyz')}" for i in range(n)]
    # Unique names guaranteed by the index; suffix adds tie-break variety.
    weights = []
    for _ in range(n):
        choice = rng.random()
        if choice < 0.15:
            weights.append(Fraction(0))
        elif choice < 0.55:
            weights.append(Fraction(rng.randint(1, 20)))
        else:
            weights.append(Fraction(rng.randint(1, 999), rng.randint(1, 99)))
    if sum(weights) == 0:
        weights[0] = Fraction(1)
    scale = rng.choice([10, 1000, 100000, 10**12, 10**18])
    total = rng.randint(-scale, scale)
    return total, names, weights


class TestProperties(unittest.TestCase):
    def setUp(self):
        self.rng = random.Random(SEED)
        self.cases = [random_case(self.rng) for _ in range(CASES)]

    def test_matches_independent_oracle(self):
        for total, names, weights in self.cases:
            receipt = allocate(total, names, weights)
            got = {r["name"]: r["allocation_minor"]
                   for r in receipt["recipients"]}
            self.assertEqual(got, oracle(total, names, weights))

    def test_sum_is_exactly_total(self):
        for total, names, weights in self.cases:
            receipt = allocate(total, names, weights)
            self.assertEqual(
                sum(r["allocation_minor"] for r in receipt["recipients"]),
                total,
            )
            self.assertTrue(receipt["balanced"])

    def test_each_within_one_minor_unit_of_quota(self):
        for total, names, weights in self.cases:
            receipt = allocate(total, names, weights)
            total_weight = sum(weights)
            for entry, weight in zip(receipt["recipients"], weights):
                quota = Fraction(total) * weight / total_weight
                self.assertLess(
                    abs(Fraction(entry["allocation_minor"]) - quota), 1
                )

    def test_zero_weight_always_zero(self):
        seen_zero = 0
        for total, names, weights in self.cases:
            receipt = allocate(total, names, weights)
            for entry, weight in zip(receipt["recipients"], weights):
                if weight == 0:
                    seen_zero += 1
                    self.assertEqual(entry["allocation_minor"], 0)
                    self.assertFalse(entry["received_remainder_unit"])
        self.assertGreater(seen_zero, 100)  # the case really was exercised

    def test_permutation_invariance(self):
        rng = random.Random(SEED + 1)
        for total, names, weights in self.cases[:150]:
            pairs = list(zip(names, weights))
            rng.shuffle(pairs)
            shuffled = allocate(total, [p[0] for p in pairs],
                                [p[1] for p in pairs])
            original = allocate(total, names, weights)
            self.assertEqual(
                {r["name"]: r["allocation_minor"]
                 for r in shuffled["recipients"]},
                {r["name"]: r["allocation_minor"]
                 for r in original["recipients"]},
            )

    def test_refund_symmetry(self):
        for total, names, weights in self.cases[:200]:
            charge = allocate(abs(total), names, weights)
            refund = allocate(-abs(total), names, weights)
            self.assertEqual(
                [r["allocation_minor"] for r in refund["recipients"]],
                [-r["allocation_minor"] for r in charge["recipients"]],
            )

    def test_remainder_units_fewer_than_recipients(self):
        for total, names, weights in self.cases:
            receipt = allocate(total, names, weights)
            self.assertGreaterEqual(receipt["remainder_units_distributed"], 0)
            self.assertLess(receipt["remainder_units_distributed"], len(names))
            received = sum(1 for r in receipt["recipients"]
                           if r["received_remainder_unit"])
            self.assertEqual(received,
                             receipt["remainder_units_distributed"])

    def test_money_format_parse_round_trip(self):
        rng = random.Random(SEED + 2)
        for exponent in (0, 2, 3, 6):
            for _ in range(200):
                minor = rng.randint(-(10**18), 10**18)
                text = format_minor(minor, exponent)
                self.assertEqual(parse_money_to_minor(text, exponent), minor)

    def test_random_hostile_mutations_never_crash(self):
        """Mutating a valid request with junk must yield a receipt or a
        structured ExactSplitError -- never any other exception."""
        rng = random.Random(SEED + 3)
        junk = [None, True, False, 0, -1, 1.5, float("nan"), "", "x",
                "1e9", [], {}, ["A"], {"name": "A"}, "9" * 100, "\x00",
                "１２３", "-0.00", "1,23"]
        for _ in range(400):
            request = {
                "total": "100.00",
                "recipients": [{"name": "Alice", "weight": "2"},
                               {"name": "Bob", "weight": "1"}],
            }
            target = rng.choice(["total", "recipients", "exponent",
                                 "name", "weight", "extra"])
            value = rng.choice(junk)
            if target == "total":
                request["total"] = value
            elif target == "recipients":
                request["recipients"] = value
            elif target == "exponent":
                request["currency_exponent"] = value
            elif target == "name":
                request["recipients"][0]["name"] = value
            elif target == "weight":
                request["recipients"][0]["weight"] = value
            else:
                request["surprise"] = value
            try:
                receipt = parse_request(request)
            except ExactSplitError:
                continue
            # If it was accepted, it must still balance exactly.
            self.assertTrue(receipt["balanced"])


if __name__ == "__main__":
    unittest.main()
