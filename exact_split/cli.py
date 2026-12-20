"""Command-line interface: JSON in, audit receipt out, never a traceback.

Usage::

    python3 -m exact_split [--input FILE] [--format json|text]

Input is read from ``--input`` or stdin, capped at
:data:`MAX_INPUT_BYTES`.  On success the receipt is written to stdout and
the exit code is 0.  On *any* bad input -- binary garbage, invalid UTF-8,
a byte-order mark, malformed or absurdly nested JSON, duplicate JSON
keys, JSON floats / NaN / Infinity, oversized input, a missing file, bad
command-line arguments -- a single structured JSON error object
``{"error": {"code", "message", "path"}}`` is written to stderr and the
exit code is 2.  No traceback is ever shown for bad input.
"""

from __future__ import annotations

import json
import sys

from .core import ExactSplitError, parse_request

#: Hard cap on input size (1 MiB).  A legitimate split request is tiny;
#: anything bigger is refused before it is decoded or parsed.
MAX_INPUT_BYTES = 1_000_000

#: Longest integer literal accepted in JSON (digits).  Legitimate totals
#: need at most 19; this stops thousand-digit integers before conversion.
MAX_JSON_INT_DIGITS = 30

USAGE = """\
ExactSplit -- split money to the cent, prove no cent is lost.

Usage:
  python3 -m exact_split [--input FILE] [--format json|text]

Reads a JSON request from FILE (or stdin), e.g.:
  {"total": "100.00",
   "recipients": [{"name": "Alice", "weight": "2"},
                  {"name": "Bob", "weight": "1"}]}

Writes an audit receipt (JSON by default, or a human-readable table with
--format text) to stdout.  Bad input produces a structured JSON error on
stderr and exit code 2 -- never a traceback.

Options:
  --input FILE     read the request from FILE instead of stdin
  --format FORMAT  "json" (default) or "text"
  -h, --help       show this help and exit
"""


def _fail(code: str, message: str, path: str = "$") -> ExactSplitError:
    return ExactSplitError(code, message, path)


def _parse_args(argv: list[str]) -> tuple[str | None, str]:
    """Return (input_path_or_None, format).  Raise ExactSplitError on misuse."""
    input_path: str | None = None
    output_format = "json"
    seen: set[str] = set()
    i = 0
    while i < len(argv):
        arg = argv[i]
        if arg in ("-h", "--help"):
            # Handled by caller before this function when it is the only
            # argument; mixed with other arguments it is a mistake.
            raise _fail(
                "invalid_arguments",
                "--help must be used on its own",
                "argv",
            )
        name, equals, inline_value = arg.partition("=")
        if name in ("--input", "--format"):
            if name in seen:
                raise _fail(
                    "invalid_arguments", f"{name} given more than once", "argv"
                )
            seen.add(name)
            if equals:
                value = inline_value
            elif i + 1 < len(argv):
                i += 1
                value = argv[i]
            else:
                raise _fail(
                    "invalid_arguments", f"{name} needs a value", "argv"
                )
            if name == "--input":
                if value == "":
                    raise _fail(
                        "invalid_arguments", "--input needs a file path", "argv"
                    )
                input_path = value
            else:
                if value not in ("json", "text"):
                    raise _fail(
                        "invalid_arguments",
                        f"--format must be \"json\" or \"text\", not {value!r}",
                        "argv",
                    )
                output_format = value
        else:
            raise _fail(
                "invalid_arguments",
                f"unrecognised argument {arg!r}; run with --help for usage",
                "argv",
            )
        i += 1
    return input_path, output_format


def _read_input(input_path: str | None) -> bytes:
    try:
        if input_path is None:
            raw = sys.stdin.buffer.read(MAX_INPUT_BYTES + 1)
        else:
            with open(input_path, "rb") as handle:
                raw = handle.read(MAX_INPUT_BYTES + 1)
    except OSError as exc:
        where = f"file {input_path!r}" if input_path else "stdin"
        raise _fail(
            "io_error", f"could not read {where}: {exc.strerror or exc}", "input"
        ) from None
    if len(raw) > MAX_INPUT_BYTES:
        raise _fail(
            "input_too_large",
            f"input exceeds the {MAX_INPUT_BYTES}-byte limit; a split "
            f"request should be a few hundred bytes",
            "input",
        )
    return raw


def _reject_float(text: str) -> object:
    raise _fail(
        "invalid_type",
        f"floating-point numbers are not accepted anywhere in the "
        f"request (saw {text!r}); write money and weights as decimal "
        f"strings, e.g. \"100.00\" and \"1.5\", so no value passes "
        f"through binary floating point",
        "$",
    )


def _reject_constant(text: str) -> object:
    raise _fail(
        "invalid_json",
        f"{text} is not valid JSON and is not accepted; amounts must be "
        f"finite decimal strings",
        "$",
    )


def _parse_int(text: str) -> int:
    if len(text.lstrip("-")) > MAX_JSON_INT_DIGITS:
        raise _fail(
            "amount_too_large",
            f"integer literal has more than {MAX_JSON_INT_DIGITS} digits; "
            f"absurdly large numbers are refused rather than parsed",
            "$",
        )
    return int(text)


def _object_no_duplicates(pairs: list[tuple[str, object]]) -> dict:
    obj: dict = {}
    for key, value in pairs:
        if key in obj:
            raise _fail(
                "duplicate_key",
                f"JSON object has the key {key!r} more than once; which "
                f"value was meant is ambiguous, so the request is refused",
                "$",
            )
        obj[key] = value
    return obj


def _decode_request(raw: bytes) -> object:
    if raw == b"":
        raise _fail("empty_input", "input is empty; expected a JSON request", "input")
    if raw.startswith(b"\xef\xbb\xbf"):
        raise _fail(
            "invalid_encoding",
            "input starts with a UTF-8 byte-order mark; save the file as "
            "plain UTF-8 without a BOM",
            "input",
        )
    try:
        text = raw.decode("utf-8", errors="strict")
    except UnicodeDecodeError as exc:
        raise _fail(
            "invalid_encoding",
            f"input is not valid UTF-8 (byte {exc.start}: {exc.reason}); "
            f"binary data is not a split request",
            "input",
        ) from None
    if text.strip() == "":
        raise _fail(
            "empty_input", "input contains only whitespace; expected a JSON request",
            "input",
        )
    try:
        return json.loads(
            text,
            object_pairs_hook=_object_no_duplicates,
            parse_float=_reject_float,
            parse_constant=_reject_constant,
            parse_int=_parse_int,
        )
    except ExactSplitError:
        raise
    except json.JSONDecodeError as exc:
        raise _fail(
            "invalid_json",
            f"malformed JSON at line {exc.lineno}, column {exc.colno}: {exc.msg}",
            "input",
        ) from None
    except RecursionError:
        raise _fail(
            "invalid_json",
            "JSON is nested absurdly deeply; a split request is a flat "
            "object with one array of recipients",
            "input",
        ) from None
    except (ValueError, MemoryError):
        # e.g. Python's own integer-string conversion limit.
        raise _fail(
            "invalid_json", "input could not be parsed as a JSON request", "input"
        ) from None


def render_text(receipt: dict) -> str:
    """Render the receipt as a human-readable audit table."""
    lines = [
        "ExactSplit receipt",
        f"Total: {receipt['total']} "
        f"({receipt['total_minor']} minor units, "
        f"currency exponent {receipt['currency_exponent']})",
        f"Direction: {receipt['direction']}",
        f"Method: {receipt['method']}",
        f"Tie-break: {receipt['tie_break']}",
        "",
    ]
    for entry in receipt["recipients"]:
        marker = " (+1 remainder unit)" if entry["received_remainder_unit"] else ""
        lines.append(
            f"{entry['name']}: {entry['allocation']} "
            f"({entry['allocation_minor']} minor)  "
            f"weight {entry['weight']}, exact quota {entry['quota_minor']} minor, "
            f"floor {entry['floor_minor']}, remainder {entry['remainder']}, "
            f"remainder rank {entry['remainder_rank']}{marker}"
        )
    lines.append("")
    lines.append(
        f"Sum of allocations: {receipt['sum_allocations_minor']} minor units; "
        f"balanced: {'yes' if receipt['balanced'] else 'NO'}"
    )
    return "\n".join(lines) + "\n"


def _write(stream, text: str) -> None:
    stream.buffer.write(text.encode("utf-8", errors="backslashreplace"))
    stream.buffer.flush()


def main(argv: list[str] | None = None) -> int:
    if argv is None:
        argv = sys.argv[1:]
    if argv in (["-h"], ["--help"]):
        _write(sys.stdout, USAGE)
        return 0
    try:
        input_path, output_format = _parse_args(argv)
        raw = _read_input(input_path)
        data = _decode_request(raw)
        receipt = parse_request(data)
    except ExactSplitError as exc:
        # ensure_ascii so even a hostile key containing an unpaired
        # surrogate is escaped safely instead of crashing the error path.
        _write(sys.stderr, json.dumps(exc.to_dict(), ensure_ascii=True) + "\n")
        return 2
    except Exception:  # last-resort guard: bad input must never traceback
        error = ExactSplitError(
            "internal_error",
            "unexpected internal error; the input was not processed",
            "$",
        )
        _write(sys.stderr, json.dumps(error.to_dict(), ensure_ascii=True) + "\n")
        return 3

    if output_format == "text":
        _write(sys.stdout, render_text(receipt))
    else:
        _write(sys.stdout, json.dumps(receipt, ensure_ascii=False, indent=2) + "\n")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
