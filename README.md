# ExactSplit — split money to the cent, prove no cent is lost

**Code Olympics Winter 2026 · Discipline: Precision**

Splitting a bill sounds trivial until the cents don't add up: 100.00 split
three ways is 33.33 + 33.33 + 33.33 = 99.99, and somebody quietly eats a
cent. ExactSplit splits an integer amount of minor units (cents, pence,
yen, fils) across weighted recipients so that the allocations sum
**exactly** to the total, every allocation is within one minor unit of
that recipient's exact quota, and every recipient gets an audit line —
exact quota, floor, remainder, remainder rank, final amount — so a human
can re-derive the whole split by hand.

It is built hostile-input-first: amounts and weights are decimal
*strings* parsed strictly with exact `Fraction` arithmetic (no float ever
touches money), and anything ambiguous, lossy, or absurd is rejected with
a structured error instead of being guessed at.

Python 3.10+ standard library only. No dependencies, nothing to install.

## Run the tests (one command)

From the repository root:

```bash
python3 -m unittest discover -s tests -v
```

306 tests, all passing at submission time. The suite includes a
table-driven parser accept/reject corpus, allocation and tie-break unit
tests, request-validation tests, seeded property tests checked against an
independent `Fraction` oracle (600 random cases per run: exact sum,
within-one-unit, zero-weight, permutation invariance, refund symmetry),
and CLI subprocess tests feeding the program binary garbage, invalid
UTF-8, a BOM, deeply nested JSON, duplicate keys, `NaN`/`Infinity`,
floats, and oversized input.

## Run it

```bash
python3 -m exact_split --input examples/weighted-rent.json --format text
```

Real output:

```text
ExactSplit receipt
Total: 1000.01 (100001 minor units, currency exponent 2)
Direction: charge (non-negative total)
Method: largest-remainder (Hamilton) with exact Fraction arithmetic
Tie-break: larger remainder first, then larger weight, then recipient name in code-point order, then original position in the list

Alice: 500.01 (50001 minor)  weight 2, exact quota 100001/2 minor, floor 50000, remainder 1/2, remainder rank 1 (+1 remainder unit)
Bob: 375.00 (37500 minor)  weight 1.5, exact quota 300003/8 minor, floor 37500, remainder 3/8, remainder rank 2
Carol: 125.00 (12500 minor)  weight 0.5, exact quota 100001/8 minor, floor 12500, remainder 1/8, remainder rank 3
Dan (moved out): 0.00 (0 minor)  weight 0, exact quota 0 minor, floor 0, remainder 0, remainder rank 4

Sum of allocations: 100001 minor units; balanced: yes
```

Without `--format text` the receipt is JSON (the default), suitable for
piping into other tools. Input can also come from stdin:

```bash
echo '{"total": "100.00", "recipients": [
        {"name": "Alice", "weight": "1"},
        {"name": "Bob",   "weight": "1"},
        {"name": "Carol", "weight": "1"}]}' | python3 -m exact_split
```

Alice gets 33.34, Bob and Carol 33.33 each — the leftover cent goes to
Alice by the documented tie-break below, and the receipt shows why.

More samples are in [`examples/`](examples/): an equal split, a weighted
split with a zero-weight recipient, and a refund.

## Input format

```json
{
  "total": "1,000.01",
  "currency_exponent": 2,
  "recipients": [
    {"name": "Alice", "weight": "2"},
    {"name": "Bob",   "weight": "1.5"}
  ]
}
```

- Exactly one of `total` (money string) or `total_minor` (integer count
  of minor units). Giving both, or neither, is an error.
- `currency_exponent` is optional (default 2, range 0–6): 0 for yen-like
  currencies, 2 for cents, 3 for fils. It controls how many fractional
  digits a money string may have and how amounts are formatted back.
- `recipients` is a non-empty array (max 1000) of objects with exactly
  `name` and `weight`. Names must be unique (see below); weights are
  decimal strings, zero allowed, negative refused.
- Unknown fields anywhere are refused, so a typo like `"totals"` fails
  loudly instead of being ignored.

## Main design decisions

1. **Largest remainder (Hamilton) allocation, exact arithmetic.**
   Each quota is `total × weight / Σweights` as a `Fraction`. Everyone
   gets the floor of their quota; the leftover minor units (always fewer
   than the number of recipients) go one each to the highest-ranked
   remainders. Guarantees: allocations sum exactly to the total; each is
   within one minor unit of its exact quota; zero weight ⇒ exactly zero.
2. **Deterministic, documented tie-break.** Remainder units are awarded
   by: larger remainder, then larger weight, then recipient name in
   code-point order, then original position. Since names are unique, the
   result is in fact invariant under reordering the input list (tested
   over all permutations and in the property suite).
3. **Strings in, never floats.** Money and weights must be decimal
   strings. JSON numbers for them — including innocent-looking `100.00`
   or `1.5`, and booleans (`true` is not the number 1) — are refused with
   an explanation, so no value ever passes through binary floating
   point. `NaN`, `Infinity`, and scientific notation in JSON are refused
   too, as are duplicate JSON keys.
4. **Refuse ambiguity instead of guessing.** Correctly grouped thousands
   separators (`1,234.56`) and full-width digits (`１２３.４５`, common from
   CJK input methods) are accepted. Rejected: bad grouping (`1,23` —
   indistinguishable from a comma decimal separator), leading `+`,
   leading zeros, `.50`, `100.`, multiple decimal points, currency
   symbols, hex, underscores, whitespace anywhere in a number, and excess
   precision (`100.555` at exponent 2 is refused rather than rounded).
5. **Refunds are symmetric.** A negative total (the one place a leading
   `-` is allowed; `-0.00` is refused as ambiguous) is split by magnitude
   and negated, so a refund reverses the corresponding charge
   cent-for-cent. In the receipt, quotas are signed, `floor_minor` is
   truncation toward zero, and `remainder` is the fractional part of the
   magnitude quota in [0, 1).
6. **Caps with clear errors.** Absurd input is refused before it can
   become a resource problem; anything within the caps is handled
   exactly, however large.

   | Limit | Value |
   |---|---|
   | Input size | 1,000,000 bytes |
   | Recipients | 1,000 |
   | Absolute total | 10¹⁸ minor units |
   | Single weight | 10¹², at most 12 fractional digits |
   | Money/weight string length | 40 characters |
   | Name length | 100 characters, no control characters |
   | Currency exponent | 0–6 |
   | JSON integer literal | 30 digits |

7. **Structured errors, never tracebacks.** Any bad input — binary
   garbage, invalid UTF-8, BOM, malformed or absurdly nested JSON,
   missing file, bad flags — prints one JSON object to stderr and exits
   with code 2:

   ```json
   {"error": {"code": "invalid_money", "message": "money has invalid thousands grouping: '1,23'. Groups after the first must be exactly three digits (\"1,234\"). A value like \"1,23\" is refused because it is ambiguous with a comma used as the decimal separator", "path": "total"}}
   ```

   Error codes are stable and machine-readable (`invalid_money`,
   `invalid_weight`, `invalid_type`, `duplicate_recipient`,
   `all_zero_weights`, `amount_too_large`, `input_too_large`,
   `invalid_json`, `invalid_encoding`, `duplicate_key`, …) and `path`
   points at the offending field, e.g. `recipients[1].weight`.

## Edge cases: covered and not handled

Covered, each with tests:

| Case | Behaviour |
|---|---|
| Empty / whitespace-only / binary / invalid-UTF-8 / BOM input | Structured error, exit 2 |
| Malformed JSON, trailing comma, truncated input | Structured error with line/column |
| Duplicate JSON keys (any level) | Refused as ambiguous |
| `NaN`, `Infinity`, `-Infinity`, JSON floats, `1e4` | Refused; use decimal strings |
| Deeply nested JSON (10,000 levels), 5,000-digit integers | Refused, no crash |
| Input over 1 MB | Refused before parsing |
| Money: `1,234.56`, full-width digits, `-10.00` refund | Accepted, exact |
| Money: `1,23`, `+1.00`, `01.00`, `.50`, `100.`, `$1.00`, `1e3`, `0x10`, `1_000`, `-0.00`, `100.555` (exponent 2) | Refused with reason |
| Weights: `0`, `0.000000000001`, `1,000`, full-width | Accepted, exact |
| Weights: negative, `+1`, >10¹², >12 fractional digits, JSON number/bool/null | Refused |
| Duplicate names, incl. differing only in Unicode normalisation (`Café` composed vs decomposed) | Refused; merge entries instead |
| Names: empty, padded with spaces, >100 chars, control chars, lone surrogates | Refused |
| Empty recipient list, >1000 recipients, all-zero weights | Refused |
| Zero-weight recipient among positive weights | Gets exactly 0, never a remainder unit |
| Huge totals/weights within caps (10¹⁸ minor units) | Exact, sum preserved |
| Exponent 0 / 3 / 6 currencies | Parsed and formatted accordingly |
| Input order shuffled | Same allocation per person (tie-break) |
| Unknown/misspelled fields, both `total` and `total_minor` | Refused |

Explicitly **not** handled (refused or out of scope, by design):

- **Locale formats**: comma-as-decimal (`1,23`), currency symbols,
  accounting parentheses `(1.00)`, full-width punctuation — refused as
  ambiguous rather than interpreted.
- **Rounding**: amounts with more precision than the currency exponent
  are refused, never rounded. There is no rounding-mode option.
- **Beyond the caps** in the table above: refused with a clear error
  instead of being processed.
- **Currency conversion, tax, fees, percentages of percentages**: out of
  scope; split one amount in one currency.
- **Merging duplicate names automatically**: refused; the caller decides.
- **Fairness beyond largest-remainder**: the method guarantees the
  within-one-unit quota property, but like all quota methods it can
  exhibit the Alabama paradox (raising the total by one minor unit can
  occasionally move a unit between recipients). That is inherent to the
  method and is documented here rather than hidden.
- **Persistence, accounts, UI**: none. JSON in, receipt out.

## Project layout

```text
exact_split/
  core.py    strict parsing, exact allocation, request validation
  cli.py     argument/input handling, JSON + text receipts, error shell
  __main__.py
tests/
  test_parsing.py     parser accept/reject corpus (one test per case)
  test_core.py        allocation, tie-breaks, refunds, caps
  test_request.py     hostile request structure/type/name validation
  test_properties.py  seeded property tests vs an independent oracle
  test_cli.py         subprocess tests with hostile bytes/arguments
examples/             equal split, weighted split, refund
```

## How AI tools were used

This project was built with AI assistance during the Code Olympics
Winter 2026 build window: an AI agent drafted the code, the test suite,
and this README, and ran the tests. The design choices, caps, and
edge-case policy above are stated so they can be reviewed on their
merits; the final review and the decision to submit are the entrant's.
The test suite is the evidence — run it from a clean checkout with the
one command above.

## Licence

MIT — see [LICENSE](LICENSE).
