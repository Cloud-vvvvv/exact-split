"""CLI subprocess tests: hostile bytes in, structured errors out.

Every error case asserts three things: exit code 2, a single structured
JSON error on stderr (stdout empty), and no traceback anywhere.
"""

import json
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT))

VALID = (b'{"total": "100.00", "recipients": '
         b'[{"name": "Alice", "weight": "2"}, {"name": "Bob", "weight": "1"}]}')


def run_cli(args=(), stdin=b""):
    return subprocess.run(
        [sys.executable, "-m", "exact_split", *args],
        input=stdin,
        capture_output=True,
        cwd=ROOT,
        timeout=30,
    )


class CliTestCase(unittest.TestCase):
    def assertStructuredError(self, result, code=None):
        self.assertEqual(result.returncode, 2, result.stderr)
        self.assertEqual(result.stdout, b"")
        self.assertNotIn(b"Traceback", result.stderr)
        payload = json.loads(result.stderr.decode("utf-8"))
        self.assertIn("error", payload)
        self.assertTrue(payload["error"]["code"])
        self.assertTrue(payload["error"]["message"])
        self.assertTrue(payload["error"]["path"])
        if code is not None:
            self.assertEqual(payload["error"]["code"], code)
        return payload["error"]


class TestCliSuccess(CliTestCase):
    def test_valid_stdin_json(self):
        result = run_cli(stdin=VALID)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(result.stderr, b"")
        receipt = json.loads(result.stdout.decode("utf-8"))
        self.assertTrue(receipt["balanced"])
        self.assertEqual(receipt["total_minor"], 10000)

    def test_valid_text_format(self):
        result = run_cli(["--format", "text"], stdin=VALID)
        self.assertEqual(result.returncode, 0, result.stderr)
        text = result.stdout.decode("utf-8")
        self.assertIn("ExactSplit receipt", text)
        self.assertIn("Alice: 66.67", text)
        self.assertIn("balanced: yes", text)

    def test_format_equals_form(self):
        result = run_cli(["--format=text"], stdin=VALID)
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_help(self):
        result = run_cli(["--help"])
        self.assertEqual(result.returncode, 0)
        self.assertIn(b"Usage:", result.stdout)

    def test_input_file(self):
        with tempfile.NamedTemporaryFile(
                "wb", suffix=".json", delete=False) as handle:
            handle.write(VALID)
            path = handle.name
        try:
            result = run_cli(["--input", path])
            self.assertEqual(result.returncode, 0, result.stderr)
        finally:
            Path(path).unlink()

    def test_input_equals_form(self):
        example = ROOT / "examples" / "equal-split.json"
        result = run_cli([f"--input={example}"])
        self.assertEqual(result.returncode, 0, result.stderr)

    def test_example_equal_split(self):
        result = run_cli(["--input", "examples/equal-split.json"])
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout.decode("utf-8"))
        self.assertEqual(
            [r["allocation"] for r in receipt["recipients"]],
            ["33.34", "33.33", "33.33"],
        )

    def test_example_weighted_rent(self):
        result = run_cli(["--input", "examples/weighted-rent.json"])
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout.decode("utf-8"))
        self.assertTrue(receipt["balanced"])
        self.assertEqual(receipt["recipients"][-1]["allocation_minor"], 0)

    def test_example_refund(self):
        result = run_cli(["--input", "examples/refund.json"])
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout.decode("utf-8"))
        self.assertEqual(receipt["sum_allocations_minor"], -1000)

    def test_fullwidth_digits_over_stdin(self):
        payload = ('{"total": "１２.３４", "recipients": '
                   '[{"name": "A", "weight": "１"}]}').encode("utf-8")
        result = run_cli(stdin=payload)
        self.assertEqual(result.returncode, 0, result.stderr)
        receipt = json.loads(result.stdout.decode("utf-8"))
        self.assertEqual(receipt["total_minor"], 1234)

    def test_surrounding_whitespace_in_json_ok(self):
        result = run_cli(stdin=b"  \n" + VALID + b"\n  ")
        self.assertEqual(result.returncode, 0, result.stderr)


class TestCliHostileInput(CliTestCase):
    def test_empty_stdin(self):
        self.assertStructuredError(run_cli(stdin=b""), "empty_input")

    def test_whitespace_only_stdin(self):
        self.assertStructuredError(run_cli(stdin=b"  \n\t "), "empty_input")

    def test_binary_garbage(self):
        self.assertStructuredError(
            run_cli(stdin=bytes(range(256)) * 4), "invalid_encoding")

    def test_invalid_utf8(self):
        self.assertStructuredError(
            run_cli(stdin=b'{"total": "\xff\xfe"}'), "invalid_encoding")

    def test_utf8_bom_rejected(self):
        self.assertStructuredError(
            run_cli(stdin=b"\xef\xbb\xbf" + VALID), "invalid_encoding")

    def test_nul_bytes(self):
        self.assertStructuredError(run_cli(stdin=b"\x00\x00\x00"))

    def test_malformed_json(self):
        self.assertStructuredError(run_cli(stdin=b"{not json"), "invalid_json")

    def test_trailing_comma(self):
        self.assertStructuredError(
            run_cli(stdin=b'{"total": "1.00",}'), "invalid_json")

    def test_truncated_json(self):
        self.assertStructuredError(run_cli(stdin=VALID[:20]), "invalid_json")

    def test_top_level_array(self):
        self.assertStructuredError(run_cli(stdin=b"[1, 2, 3]"),
                                   "invalid_type")

    def test_duplicate_top_level_keys(self):
        payload = (b'{"total": "1.00", "total": "2.00", "recipients": '
                   b'[{"name": "A", "weight": "1"}]}')
        self.assertStructuredError(run_cli(stdin=payload), "duplicate_key")

    def test_duplicate_nested_keys(self):
        payload = (b'{"total": "1.00", "recipients": '
                   b'[{"name": "A", "name": "B", "weight": "1"}]}')
        self.assertStructuredError(run_cli(stdin=payload), "duplicate_key")

    def test_nan_constant_rejected(self):
        payload = (b'{"total": NaN, "recipients": '
                   b'[{"name": "A", "weight": "1"}]}')
        self.assertStructuredError(run_cli(stdin=payload), "invalid_json")

    def test_infinity_constant_rejected(self):
        payload = (b'{"total": Infinity, "recipients": '
                   b'[{"name": "A", "weight": "1"}]}')
        self.assertStructuredError(run_cli(stdin=payload), "invalid_json")

    def test_negative_infinity_constant_rejected(self):
        payload = (b'{"total": -Infinity, "recipients": '
                   b'[{"name": "A", "weight": "1"}]}')
        self.assertStructuredError(run_cli(stdin=payload), "invalid_json")

    def test_float_total_rejected(self):
        payload = (b'{"total": 100.00, "recipients": '
                   b'[{"name": "A", "weight": "1"}]}')
        self.assertStructuredError(run_cli(stdin=payload), "invalid_type")

    def test_float_weight_rejected(self):
        payload = (b'{"total": "1.00", "recipients": '
                   b'[{"name": "A", "weight": 1.5}]}')
        self.assertStructuredError(run_cli(stdin=payload), "invalid_type")

    def test_float_exponent_rejected(self):
        payload = (b'{"total": "1.00", "currency_exponent": 2.0, '
                   b'"recipients": [{"name": "A", "weight": "1"}]}')
        self.assertStructuredError(run_cli(stdin=payload), "invalid_type")

    def test_scientific_notation_number_rejected(self):
        payload = (b'{"total_minor": 1e4, "recipients": '
                   b'[{"name": "A", "weight": "1"}]}')
        self.assertStructuredError(run_cli(stdin=payload), "invalid_type")

    def test_huge_input_rejected(self):
        self.assertStructuredError(
            run_cli(stdin=b" " * 1_000_001), "input_too_large")

    def test_huge_valid_shaped_input_rejected(self):
        payload = VALID + b" " * 1_000_001
        self.assertStructuredError(run_cli(stdin=payload), "input_too_large")

    def test_deeply_nested_json(self):
        payload = b"[" * 10000 + b"]" * 10000
        self.assertStructuredError(run_cli(stdin=payload), "invalid_json")

    def test_deeply_nested_objects(self):
        payload = b'{"a":' * 5000 + b"1" + b"}" * 5000
        self.assertStructuredError(run_cli(stdin=payload))

    def test_huge_integer_literal(self):
        payload = (b'{"total_minor": ' + b"9" * 5000 +
                   b', "recipients": [{"name": "A", "weight": "1"}]}')
        self.assertStructuredError(run_cli(stdin=payload),
                                   "amount_too_large")

    def test_lone_surrogate_name(self):
        payload = (b'{"total": "1.00", "recipients": '
                   b'[{"name": "\\ud800", "weight": "1"}]}')
        self.assertStructuredError(run_cli(stdin=payload), "invalid_name")

    def test_lone_surrogate_unknown_key(self):
        payload = (b'{"total": "1.00", "\\ud800": 1, "recipients": '
                   b'[{"name": "A", "weight": "1"}]}')
        self.assertStructuredError(run_cli(stdin=payload), "unknown_field")

    def test_bool_weight_over_wire(self):
        payload = (b'{"total": "1.00", "recipients": '
                   b'[{"name": "A", "weight": true}]}')
        self.assertStructuredError(run_cli(stdin=payload), "invalid_type")

    def test_ambiguous_money_over_wire(self):
        payload = (b'{"total": "1,23", "recipients": '
                   b'[{"name": "A", "weight": "1"}]}')
        error = self.assertStructuredError(run_cli(stdin=payload),
                                           "invalid_money")
        self.assertEqual(error["path"], "total")


class TestCliArguments(CliTestCase):
    def test_unknown_flag(self):
        self.assertStructuredError(
            run_cli(["--bogus"], stdin=VALID), "invalid_arguments")

    def test_positional_argument(self):
        self.assertStructuredError(
            run_cli(["request.json"], stdin=VALID), "invalid_arguments")

    def test_format_bogus_value(self):
        self.assertStructuredError(
            run_cli(["--format", "yaml"], stdin=VALID), "invalid_arguments")

    def test_format_missing_value(self):
        self.assertStructuredError(
            run_cli(["--format"], stdin=VALID), "invalid_arguments")

    def test_input_missing_value(self):
        self.assertStructuredError(
            run_cli(["--input"]), "invalid_arguments")

    def test_duplicate_format_flag(self):
        self.assertStructuredError(
            run_cli(["--format", "json", "--format", "text"], stdin=VALID),
            "invalid_arguments")

    def test_help_mixed_with_other_args(self):
        self.assertStructuredError(
            run_cli(["--help", "--format", "text"], stdin=VALID),
            "invalid_arguments")

    def test_missing_input_file(self):
        self.assertStructuredError(
            run_cli(["--input", "does-not-exist-12345.json"]), "io_error")

    def test_input_is_directory(self):
        self.assertStructuredError(
            run_cli(["--input", "examples"]), "io_error")


if __name__ == "__main__":
    unittest.main()
