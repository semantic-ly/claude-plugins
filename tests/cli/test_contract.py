"""Pins the server's two fixture copies under `tests/testdata/`.

The server's repository is private, so these bytes cannot be compared with
the server's own from here. The hashes are those of the files at `046ddd5`.
Contract §17 says the plugin changes neither file, so a reformat, a
re-encoding or a third file fails here.
"""

from __future__ import annotations

import hashlib
import unittest
from pathlib import Path

import contract
import fakes
from test_semanticly import cli

TESTDATA = Path(__file__).resolve().parents[1] / "testdata"

SHA256 = {
    "ingest_slice.json": "63463a62a318912d585547feddcddfba81641df949130b77a8e2a5eedc885034",
    "relative_time.json": "7d382ed2ab9e4102baed7d041a86701505ca33311a25426955a2987c9759e665",
}


class Fixtures(unittest.TestCase):
    def test_the_testdata_directory_holds_the_two_server_copies_unchanged(self):
        self.assertEqual(sorted(path.name for path in TESTDATA.iterdir()), sorted(SHA256))
        for name, expected in SHA256.items():
            with self.subTest(file=name):
                digest = hashlib.sha256((TESTDATA / name).read_bytes()).hexdigest()
                self.assertEqual(digest, expected)


class FirstCallLine(unittest.TestCase):
    def lines(self):
        """Every phrase of every basis, as the six lines of contract §3.1 and §3.2."""

        for basis, phrases in contract.PHRASES.items():
            for phrase in phrases:
                yield basis, phrase, contract.FIRST_CALL_SHAPE.format(
                    org="acme", slug="support", basis=basis, phrase=phrase)

    def test_the_first_call_line_rule_is_the_contracts(self):
        self.assertEqual(cli.FIRST_CALL_LINE.pattern, contract.FIRST_CALL_LINE)

    def test_the_rule_matches_every_basis_with_each_of_its_phrases(self):
        lines = list(self.lines())
        self.assertEqual(len(lines), 6)
        for basis, phrase, line in lines:
            with self.subTest(basis=basis, phrase=phrase):
                match = cli.FIRST_CALL_LINE.fullmatch(line)
                self.assertIsNotNone(match)
                self.assertEqual(match.groups(), ("acme/support", basis))

    def test_the_rule_refuses_a_sixth_basis_and_every_near_miss(self):
        line = contract.FIRST_CALL_SHAPE.format(
            org="acme", slug="support", basis="named", phrase=contract.PHRASES["named"][0])
        near = {
            "a sixth basis": line.replace("basis named", "basis sixth"),
            "no phrase": "[semanticly · repository acme/support · basis named]",
            "a bracket in the phrase": line.replace("this call", "this [call]"),
            "text before": "note " + line,
            "text after": line + " note",
            "a trailing space": line + " ",
            "a trailing newline": line + "\n",
            "a trailing carriage return": line + "\r",
            "no slash in the repository": line.replace("acme/support", "acmesupport"),
        }
        for name, text in near.items():
            with self.subTest(near_miss=name):
                self.assertIsNone(cli.FIRST_CALL_LINE.fullmatch(text))


class ContractLists(unittest.TestCase):
    def test_the_default_bases_are_the_two_the_contract_names(self):
        self.assertEqual(tuple(cli.DEFAULT_BASES), ("member_default", "org_default"))
        self.assertLessEqual(set(cli.DEFAULT_BASES), set(contract.BASES))

    def test_the_resendable_list_is_the_contracts(self):
        self.assertEqual(tuple(cli.RESENDABLE_CODES), contract.RESENDABLE)


class CaptureMintStrings(unittest.TestCase):
    """C-195. The five strings of plan Task 15.187 and fix round 1, in the code byte for byte."""

    NAMES = ("MINT_NOT_STORED", "MINT_NOT_STORED_REMEMBER", "MINT_LATE", "MINT_LATE_REMEMBER",
             "TOKEN_EXPIRED_LINE")

    def test_the_capture_mint_strings_are_the_plans(self):
        for name in self.NAMES:
            with self.subTest(constant=name):
                self.assertEqual(getattr(cli, name, None), getattr(contract, name))
                self.assertIn("{repo}", getattr(contract, name))


class TokenPins(unittest.TestCase):
    """C-273. The literals of the token changes, each held beside its source."""

    def test_the_token_literals_are_pinned(self):
        pins = {
            "TOKEN_EXPIRED": "token_expired",
            "TOKEN_EXPIRED_STATUS": 401,
            "RATE_LIMITED": "rate_limited",
            "RATE_LIMITED_STATUS": 429,
            "RETRY_AFTER_HEADER": "Retry-After",
            "RETRY_AFTER_KEY": "retry_after_seconds",
        }
        for name, value in pins.items():
            with self.subTest(pin=name):
                self.assertEqual(getattr(contract, name, None), value)
        self.assertEqual(sorted(contract.TOKEN_SOURCES), sorted(pins))
        for name, source in contract.TOKEN_SOURCES.items():
            with self.subTest(source=name):
                self.assertTrue(source.strip())

    def test_a_fake_mint_answer_carries_the_wait_in_the_header_and_the_body(self):
        entry = fakes.mint_rate_limited(42)
        self.assertEqual(entry["status"], contract.RATE_LIMITED_STATUS)
        self.assertEqual(entry["headers"], {contract.RETRY_AFTER_HEADER: "42"})
        self.assertEqual(entry["body"]["error"]["code"], contract.RATE_LIMITED)
        self.assertEqual(entry["body"][contract.RETRY_AFTER_KEY], 42)
        self.assertNotIn(contract.RETRY_AFTER_KEY, entry["body"]["error"])

    def test_a_fake_mint_answer_can_carry_one_form_of_the_wait_alone(self):
        header_only = fakes.mint_rate_limited(7, body=False)
        self.assertEqual(header_only["headers"], {contract.RETRY_AFTER_HEADER: "7"})
        self.assertNotIn(contract.RETRY_AFTER_KEY, header_only["body"])
        body_only = fakes.mint_rate_limited(7, header=False)
        self.assertEqual(body_only["headers"], {})
        self.assertEqual(body_only["body"][contract.RETRY_AFTER_KEY], 7)


if __name__ == "__main__":
    unittest.main()
