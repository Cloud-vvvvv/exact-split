"""ExactSplit core: exact, hostile-input-first money allocation.

The one job of this module is to split an integer amount of minor units
(cents, pence, yen, ...) across weighted recipients so that:

* the allocations sum *exactly* to the total -- no cent is created or lost;
* every allocation is within one minor unit of the recipient's exact quota;
* the result is deterministic, with a documented tie-break;
* every recipient gets an audit line (exact quota, floor, remainder,
  remainder rank, final allocation) so a human can re-derive the split.

All arithmetic uses :class:`fractions.Fraction`.  No float ever touches
money or weights: inputs are decimal *strings* parsed strictly, and any
input that is ambiguous, lossy, or absurd is rejected with a structured
:class:`ExactSplitError` instead of being guessed at.

Negative totals (refunds) are handled symmetrically: the absolute value is
split exactly as a positive total would be, then every allocation is
negated.  A refund of X therefore reverses a charge of X cent-for-cent.
"""

from __future__ import annotations

import unicodedata
from fractions import Fraction

__all__ = [
    "ExactSplitError",
    "MAX_TOTAL_MINOR",
    "MAX_RECIPIENTS",
    "MAX_WEIGHT",
    "DEFAULT_EXPONENT",
    "parse_money_to_minor",
    "parse_weight",
    "format_minor",
    "allocate",
    "parse_request",
    "TIE_BREAK_DESCRIPTION",
]

# ---------------------------------------------------------------------------
# Caps.  Everything absurd is rejected with a clear error rather than being
# allowed to turn into a memory/CPU problem or a silently-wrong number.
# Values *within* the caps are handled exactly, however large.
# ---------------------------------------------------------------------------

#: Largest absolute total, in minor units (10**18 minor units is
#: 10**16 major units at exponent 2 -- far beyond any real split).
MAX_TOTAL_MINOR = 10**18

#: Largest number of recipients in one split.
MAX_RECIPIENTS = 1000

#: Largest single weight (weights are relative, so this is generous).
MAX_WEIGHT = Fraction(10**12)

#: Longest recipient name, in characters.
MAX_NAME_CHARS = 100

#: Longest money / weight string accepted (characters, before parsing).
MAX_NUMBER_CHARS = 40

#: Most fractional digits allowed in a weight string.
MAX_WEIGHT_FRACTION_DIGITS = 12

#: Currency exponent (digits after the decimal point) range.  0 = yen-like,
#: 2 = cents, 3 = fils, up to 6 for completeness.
MIN_EXPONENT = 0
MAX_EXPONENT = 6
DEFAULT_EXPONENT = 2

TIE_BREAK_DESCRIPTION = (
    "larger remainder first, then larger weight, then recipient name "
    "in code-point order, then original position in the list"
)

# Full-width digits (common when typing on CJK input methods) are accepted
# and normalised.  Full-width punctuation is *not*: a full-width comma or
# full stop is ambiguous next to grouping separators, so it is rejected.
_FULLWIDTH_DIGITS = {ord("０") + i: ord("0") + i for i in range(10)}

_DIGITS = frozenset("0123456789")


class ExactSplitError(ValueError):
    """A structured, user-facing rejection of bad input.

    Carries a stable machine-readable ``code``, a human-readable
    ``message`` and a ``path`` pointing at the offending field
    (e.g. ``recipients[2].weight``).  The CLI serialises this as
    ``{"error": {"code": ..., "message": ..., "path": ...}}`` and exits
    nonzero; it never prints a traceback for bad input.
    """

    def __init__(self, code: str, message: str, path: str = "$") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.path = path

    def to_dict(self) -> dict:
        return {"error": {"code": self.code, "message": self.message, "path": self.path}}


def _type_name(value: object) -> str:
    # bool is a subclass of int in Python; call it out explicitly because
    # "true is not the number 1" is exactly the kind of hostile input this
    # project exists to reject.
    if isinstance(value, bool):
        return "boolean"
    if value is None:
        return "null"
    if isinstance(value, float):
        return "floating-point number"
    if isinstance(value, int):
        return "integer"
    if isinstance(value, str):
        return "string"
    if isinstance(value, list):
        return "array"
    if isinstance(value, dict):
        return "object"
    return type(value).__name__


# ---------------------------------------------------------------------------
# Strict decimal-string parsing (shared by money and weights)
# ---------------------------------------------------------------------------

def _parse_decimal_string(
    value: object,
    *,
    path: str,
    kind: str,
    allow_negative: bool,
    max_fraction_digits: int,
) -> tuple[int, str, str]:
    """Validate a strict decimal string.

    Returns ``(sign, integer_digits, fraction_digits)`` where ``sign`` is
    +1 or -1 and the digit strings contain ASCII digits only (grouping
    commas removed).  Raises :class:`ExactSplitError` on anything else.

    Accepted: ``123``, ``123.45``, ``1,234.56``, full-width digits
    (``１２３.４５``), and -- only where ``allow_negative`` -- a single
    leading ``-``.

    Rejected: empty strings, whitespace anywhere, a leading ``+``,
    scientific notation, hex, underscores, ``NaN``/``inf``, currency
    symbols or any other letters/symbols, multiple decimal points,
    a trailing or leading decimal point (``100.`` / ``.50``), bad
    thousands grouping (``1,23`` -- which is also how a comma-as-decimal
    separator would look, so it is ambiguous and refused), leading zeros
    (``001.00``), and strings longer than :data:`MAX_NUMBER_CHARS`.
    """
    code = f"invalid_{kind}"
    if not isinstance(value, str):
        raise ExactSplitError(
            "invalid_type",
            f"{kind} must be a decimal string such as \"123.45\", "
            f"not a {_type_name(value)}; numbers in JSON are refused so "
            f"that no value is ever routed through binary floating point",
            path,
        )
    if value == "":
        raise ExactSplitError(code, f"{kind} must not be empty", path)
    if len(value) > MAX_NUMBER_CHARS:
        raise ExactSplitError(
            f"{kind}_too_large",
            f"{kind} string is {len(value)} characters; the limit is "
            f"{MAX_NUMBER_CHARS}. Absurdly long numbers are refused rather "
            f"than parsed",
            path,
        )
    if any(ch.isspace() for ch in value):
        raise ExactSplitError(
            code, f"{kind} must not contain whitespace: {value!r}", path
        )
    if value.startswith("+"):
        raise ExactSplitError(
            code,
            f"{kind} must not have a leading '+': {value!r}. "
            f"Write the plain number instead",
            path,
        )

    sign = 1
    text = value
    if text.startswith("-"):
        if not allow_negative:
            raise ExactSplitError(
                code,
                f"{kind} must not be negative: {value!r}",
                path,
            )
        sign = -1
        text = text[1:]
        if text == "":
            raise ExactSplitError(code, f"{kind} is just a minus sign", path)
    if "-" in text or "+" in text:
        raise ExactSplitError(
            code, f"{kind} has a sign in the wrong place: {value!r}", path
        )

    # Normalise full-width digits, then insist on a tiny alphabet.
    text = text.translate(_FULLWIDTH_DIGITS)
    for ch in text:
        if ch not in _DIGITS and ch not in ",.":
            raise ExactSplitError(
                code,
                f"{kind} contains the invalid character {ch!r}: {value!r}. "
                f"Only digits, one decimal point and correctly-grouped "
                f"thousands commas are allowed (no currency symbols, "
                f"exponents, hex, underscores, NaN or infinity)",
                path,
            )

    if text.count(".") > 1:
        raise ExactSplitError(
            code, f"{kind} has more than one decimal point: {value!r}", path
        )
    if "." in text:
        integer_part, fraction_part = text.split(".")
        if fraction_part == "":
            raise ExactSplitError(
                code,
                f"{kind} ends with a decimal point: {value!r}. "
                f"Write the fraction digits or drop the point",
                path,
            )
        if not all(ch in _DIGITS for ch in fraction_part):
            raise ExactSplitError(
                code,
                f"{kind} has a comma after the decimal point: {value!r}",
                path,
            )
        if len(fraction_part) > max_fraction_digits:
            raise ExactSplitError(
                "excess_precision",
                f"{kind} has {len(fraction_part)} fractional digits; at "
                f"most {max_fraction_digits} are allowed here. Extra "
                f"precision is refused rather than rounded away silently",
                path,
            )
    else:
        integer_part, fraction_part = text, ""

    if integer_part == "":
        raise ExactSplitError(
            code,
            f"{kind} has no digits before the decimal point: {value!r}. "
            f"Write \"0.50\", not \".50\"",
            path,
        )

    if "," in integer_part:
        groups = integer_part.split(",")
        first, rest = groups[0], groups[1:]
        if (
            not (1 <= len(first) <= 3)
            or not all(ch in _DIGITS for ch in first)
            or first.startswith("0")
            or any(len(group) != 3 or not all(ch in _DIGITS for ch in group)
                   for group in rest)
        ):
            raise ExactSplitError(
                code,
                f"{kind} has invalid thousands grouping: {value!r}. Groups "
                f"after the first must be exactly three digits (\"1,234\"). "
                f"A value like \"1,23\" is refused because it is ambiguous "
                f"with a comma used as the decimal separator",
                path,
            )
        integer_digits = "".join(groups)
    else:
        integer_digits = integer_part
        if len(integer_digits) > 1 and integer_digits.startswith("0"):
            raise ExactSplitError(
                code,
                f"{kind} has leading zeros: {value!r}. Write the plain "
                f"number (\"0.50\" is fine, \"00.50\" is not)",
                path,
            )

    return sign, integer_digits, fraction_part


def parse_money_to_minor(
    value: object, exponent: int = DEFAULT_EXPONENT, path: str = "total"
) -> int:
    """Parse a money string into an exact integer count of minor units.

    ``parse_money_to_minor("1,234.5", 2) == 123450``.  A fraction with
    fewer digits than the exponent is padded (``"100.5"`` is 10050 minor
    units at exponent 2); a fraction with *more* digits is refused
    (``"100.555"`` at exponent 2 would require rounding a tenth of a
    cent, which this tool will not do silently).  A leading ``-`` denotes
    a refund and is allowed here (and only here); ``-0.00`` is refused as
    ambiguous.
    """
    sign, integer_digits, fraction_digits = _parse_decimal_string(
        value,
        path=path,
        kind="money",
        allow_negative=True,
        max_fraction_digits=exponent,
    )
    scale = 10**exponent
    minor = int(integer_digits) * scale
    if fraction_digits:
        minor += int(fraction_digits.ljust(exponent, "0"))
    if sign < 0 and minor == 0:
        raise ExactSplitError(
            "invalid_money",
            "negative zero is ambiguous; write \"0\" for a zero total",
            path,
        )
    minor *= sign
    if abs(minor) > MAX_TOTAL_MINOR:
        raise ExactSplitError(
            "amount_too_large",
            f"total is {minor} minor units; the limit is "
            f"{MAX_TOTAL_MINOR} minor units in either direction",
            path,
        )
    return minor


def parse_weight(value: object, path: str = "weight") -> Fraction:
    """Parse a weight string into an exact :class:`Fraction`.

    Weights are relative and must be zero or positive; ``"0"`` is allowed
    (that recipient gets exactly nothing) but a negative weight, a leading
    ``+``, or more than :data:`MAX_WEIGHT_FRACTION_DIGITS` fractional
    digits are refused.  The value is capped at :data:`MAX_WEIGHT`.
    """
    _sign, integer_digits, fraction_digits = _parse_decimal_string(
        value,
        path=path,
        kind="weight",
        allow_negative=False,
        max_fraction_digits=MAX_WEIGHT_FRACTION_DIGITS,
    )
    numerator = int(integer_digits + fraction_digits)
    denominator = 10 ** len(fraction_digits)
    weight = Fraction(numerator, denominator)
    if weight > MAX_WEIGHT:
        raise ExactSplitError(
            "weight_too_large",
            f"weight exceeds the limit of {MAX_WEIGHT}; weights are "
            f"relative, so scale them down instead",
            path,
        )
    return weight


def format_minor(minor: int, exponent: int = DEFAULT_EXPONENT) -> str:
    """Format minor units as a plain decimal string (no grouping commas).

    ``format_minor(-123456, 2) == "-1234.56"``; exponent 0 gives a plain
    integer string.
    """
    if isinstance(minor, bool) or not isinstance(minor, int):
        raise ExactSplitError(
            "invalid_type", f"minor units must be an integer, not a {_type_name(minor)}"
        )
    sign = "-" if minor < 0 else ""
    magnitude = abs(minor)
    if exponent == 0:
        return f"{sign}{magnitude}"
    scale = 10**exponent
    whole, fraction = divmod(magnitude, scale)
    return f"{sign}{whole}.{fraction:0{exponent}d}"


# ---------------------------------------------------------------------------
# Allocation: largest remainder (Hamilton) with exact arithmetic
# ---------------------------------------------------------------------------

def allocate(
    total_minor: int,
    names: list[str],
    weights: list[Fraction],
    exponent: int = DEFAULT_EXPONENT,
    weight_display: list[str] | None = None,
) -> dict:
    """Split ``total_minor`` across recipients; return the audit receipt.

    Each recipient's exact quota is ``total * weight / sum(weights)`` as a
    Fraction.  Everyone first receives the floor of their quota; the
    leftover minor units (always fewer than the number of recipients)
    go one each to the recipients ranked highest by the tie-break:
    larger remainder, then larger weight, then name in code-point order,
    then original position.  Because names are unique, the result is in
    fact invariant under reordering the input list.

    Invariants of the result: allocations sum exactly to ``total_minor``;
    each allocation differs from its exact quota by less than one minor
    unit; a zero-weight recipient receives exactly zero.  A negative
    total is split by magnitude and negated, so a refund exactly reverses
    the corresponding charge.
    """
    if isinstance(total_minor, bool) or not isinstance(total_minor, int):
        raise ExactSplitError(
            "invalid_type",
            f"total_minor must be an integer, not a {_type_name(total_minor)}",
            "total_minor",
        )
    if abs(total_minor) > MAX_TOTAL_MINOR:
        raise ExactSplitError(
            "amount_too_large",
            f"total is {total_minor} minor units; the limit is "
            f"{MAX_TOTAL_MINOR} minor units in either direction",
            "total_minor",
        )
    if len(names) != len(weights):
        raise ExactSplitError(
            "invalid_type", "names and weights must have the same length", "recipients"
        )
    if not names:
        raise ExactSplitError(
            "empty_recipients", "at least one recipient is required", "recipients"
        )
    for i, weight in enumerate(weights):
        if isinstance(weight, bool) or not isinstance(weight, (int, Fraction)):
            raise ExactSplitError(
                "invalid_type",
                f"weight must be an exact Fraction, not a {_type_name(weight)}",
                f"recipients[{i}].weight",
            )
        if weight < 0:
            raise ExactSplitError(
                "invalid_weight", "weight must not be negative",
                f"recipients[{i}].weight",
            )
    total_weight = sum((Fraction(w) for w in weights), Fraction(0))
    if total_weight == 0:
        raise ExactSplitError(
            "all_zero_weights",
            "every weight is zero, so there is no basis for splitting; "
            "give at least one recipient a positive weight",
            "recipients",
        )
    if weight_display is None:
        weight_display = [str(Fraction(w)) for w in weights]

    sign = -1 if total_minor < 0 else 1
    magnitude = abs(total_minor)

    quotas = [Fraction(magnitude) * Fraction(w) / total_weight for w in weights]
    floors = [q.numerator // q.denominator for q in quotas]
    remainders = [q - f for q, f in zip(quotas, floors)]
    leftover = magnitude - sum(floors)
    # leftover == sum(remainders), an integer with 0 <= leftover < n.
    # In particular, when leftover > 0 there are always more than
    # `leftover` positive remainders, so a zero-remainder (hence
    # zero-weight) recipient can never receive a remainder unit.
    assert 0 <= leftover < len(names)

    order = sorted(
        range(len(names)),
        key=lambda i: (-remainders[i], -Fraction(weights[i]), names[i], i),
    )
    rank = [0] * len(names)
    for position, index in enumerate(order):
        rank[index] = position + 1

    recipients = []
    for i, name in enumerate(names):
        received = rank[i] <= leftover
        allocation = sign * (floors[i] + (1 if received else 0))
        recipients.append(
            {
                "name": name,
                "weight": weight_display[i],
                "weight_fraction": str(Fraction(weights[i])),
                # Exact quota in minor units, signed: "20000/3", or a
                # plain integer string when the quota is whole.
                "quota_minor": str(sign * quotas[i]),
                # Floor of the quota's magnitude, with the total's sign
                # applied (truncation toward zero for refunds).
                "floor_minor": sign * floors[i],
                # Fractional part of the magnitude quota, in [0, 1).
                "remainder": str(remainders[i]),
                # 1-based position in remainder-distribution order.
                "remainder_rank": rank[i],
                "received_remainder_unit": received,
                "allocation_minor": allocation,
                "allocation": format_minor(allocation, exponent),
            }
        )

    total_allocated = sum(r["allocation_minor"] for r in recipients)
    assert total_allocated == total_minor  # the whole point of the tool

    return {
        "method": "largest-remainder (Hamilton) with exact Fraction arithmetic",
        "tie_break": TIE_BREAK_DESCRIPTION,
        "direction": "refund (negative total, split by magnitude then negated)"
        if total_minor < 0
        else "charge (non-negative total)",
        "currency_exponent": exponent,
        "total_minor": total_minor,
        "total": format_minor(total_minor, exponent),
        "remainder_units_distributed": leftover,
        "recipients": recipients,
        "sum_allocations_minor": total_allocated,
        "balanced": total_allocated == total_minor,
    }


# ---------------------------------------------------------------------------
# Request validation: turn an untrusted decoded-JSON value into a receipt
# ---------------------------------------------------------------------------

def _validate_name(value: object, path: str) -> str:
    if not isinstance(value, str):
        raise ExactSplitError(
            "invalid_type",
            f"recipient name must be a string, not a {_type_name(value)}",
            path,
        )
    if value == "" or value.strip() == "":
        raise ExactSplitError("invalid_name", "recipient name must not be empty", path)
    if value != value.strip():
        raise ExactSplitError(
            "invalid_name",
            f"recipient name has leading or trailing whitespace: {value!r}. "
            f"Padded names are refused so that \"Alice\" and \" Alice \" "
            f"cannot be two different people",
            path,
        )
    if len(value) > MAX_NAME_CHARS:
        raise ExactSplitError(
            "invalid_name",
            f"recipient name is {len(value)} characters; the limit is "
            f"{MAX_NAME_CHARS}",
            path,
        )
    for ch in value:
        category = unicodedata.category(ch)
        if category in ("Cc", "Cs"):
            raise ExactSplitError(
                "invalid_name",
                f"recipient name contains a control or unpaired-surrogate "
                f"character (U+{ord(ch):04X}); names must be printable text",
                path,
            )
    return value


def _check_keys(obj: dict, allowed: set[str], required: set[str], path: str) -> None:
    for key in obj:
        if key not in allowed:
            raise ExactSplitError(
                "unknown_field",
                f"unknown field {key!r}; allowed fields are "
                f"{', '.join(sorted(allowed))}",
                path,
            )
    for key in sorted(required):
        if key not in obj:
            raise ExactSplitError(
                "missing_field", f"required field {key!r} is missing", path
            )


def parse_request(data: object) -> dict:
    """Validate a decoded JSON request and return the audit receipt.

    Expected shape::

        {
          "total": "100.00",              // money string, OR
          "total_minor": 10000,           // integer minor units
          "currency_exponent": 2,         // optional, default 2, 0..6
          "recipients": [
            {"name": "Alice", "weight": "2"},
            {"name": "Bob",   "weight": "1"}
          ]
        }

    Exactly one of ``total`` / ``total_minor`` must be present.  Unknown
    fields, duplicate names (including names that differ only in Unicode
    normalisation), an empty recipient list, and all-zero weights are all
    refused with structured errors.
    """
    if not isinstance(data, dict):
        raise ExactSplitError(
            "invalid_type",
            f"request must be a JSON object, not a {_type_name(data)}",
            "$",
        )
    _check_keys(
        data,
        allowed={"total", "total_minor", "currency_exponent", "recipients"},
        required={"recipients"},
        path="$",
    )
    has_total = "total" in data
    has_total_minor = "total_minor" in data
    if has_total and has_total_minor:
        raise ExactSplitError(
            "conflicting_fields",
            "give exactly one of \"total\" (money string) and "
            "\"total_minor\" (integer minor units), not both",
            "$",
        )
    if not has_total and not has_total_minor:
        raise ExactSplitError(
            "missing_field",
            "one of \"total\" (money string) or \"total_minor\" "
            "(integer minor units) is required",
            "$",
        )

    exponent = data.get("currency_exponent", DEFAULT_EXPONENT)
    if isinstance(exponent, bool) or not isinstance(exponent, int):
        raise ExactSplitError(
            "invalid_type",
            f"currency_exponent must be an integer, not a "
            f"{_type_name(exponent)}",
            "currency_exponent",
        )
    if not (MIN_EXPONENT <= exponent <= MAX_EXPONENT):
        raise ExactSplitError(
            "invalid_exponent",
            f"currency_exponent must be between {MIN_EXPONENT} and "
            f"{MAX_EXPONENT}, not {exponent}",
            "currency_exponent",
        )

    if has_total:
        total_minor = parse_money_to_minor(data["total"], exponent, path="total")
    else:
        raw = data["total_minor"]
        if isinstance(raw, bool) or not isinstance(raw, int):
            raise ExactSplitError(
                "invalid_type",
                f"total_minor must be an integer count of minor units, "
                f"not a {_type_name(raw)}. For a decimal amount use "
                f"\"total\" as a string, e.g. \"100.00\"; floating-point "
                f"money is refused because values like 0.1 have no exact "
                f"binary representation",
                "total_minor",
            )
        if abs(raw) > MAX_TOTAL_MINOR:
            raise ExactSplitError(
                "amount_too_large",
                f"total is {raw} minor units; the limit is "
                f"{MAX_TOTAL_MINOR} minor units in either direction",
                "total_minor",
            )
        total_minor = raw

    raw_recipients = data["recipients"]
    if not isinstance(raw_recipients, list):
        raise ExactSplitError(
            "invalid_type",
            f"recipients must be an array, not a {_type_name(raw_recipients)}",
            "recipients",
        )
    if len(raw_recipients) == 0:
        raise ExactSplitError(
            "empty_recipients",
            "recipients is empty; there is nobody to split between",
            "recipients",
        )
    if len(raw_recipients) > MAX_RECIPIENTS:
        raise ExactSplitError(
            "too_many_recipients",
            f"{len(raw_recipients)} recipients given; the limit is "
            f"{MAX_RECIPIENTS}",
            "recipients",
        )

    names: list[str] = []
    weights: list[Fraction] = []
    weight_display: list[str] = []
    seen_exact: dict[str, int] = {}
    seen_normalised: dict[str, int] = {}
    for i, entry in enumerate(raw_recipients):
        entry_path = f"recipients[{i}]"
        if not isinstance(entry, dict):
            raise ExactSplitError(
                "invalid_type",
                f"each recipient must be an object with \"name\" and "
                f"\"weight\", not a {_type_name(entry)}",
                entry_path,
            )
        _check_keys(entry, allowed={"name", "weight"},
                    required={"name", "weight"}, path=entry_path)
        name = _validate_name(entry["name"], f"{entry_path}.name")
        if name in seen_exact:
            raise ExactSplitError(
                "duplicate_recipient",
                f"recipient name {name!r} appears more than once "
                f"(first at recipients[{seen_exact[name]}]); merge the "
                f"entries and add their weights instead",
                f"{entry_path}.name",
            )
        normalised = unicodedata.normalize("NFC", name)
        if normalised in seen_normalised:
            raise ExactSplitError(
                "duplicate_recipient",
                f"recipient name {name!r} differs from "
                f"recipients[{seen_normalised[normalised]}] only in "
                f"Unicode normalisation; they are the same name",
                f"{entry_path}.name",
            )
        seen_exact[name] = i
        seen_normalised[normalised] = i
        names.append(name)
        weights.append(parse_weight(entry["weight"], path=f"{entry_path}.weight"))
        weight_display.append(entry["weight"])

    return allocate(total_minor, names, weights, exponent, weight_display)
