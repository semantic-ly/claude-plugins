"""Pins the server's three fixture copies under `tests/testdata/`.

The server's repository is private, so these bytes cannot be compared with
the server's own from here. The hashes of the first two are those of the files
at `046ddd5`, and the third is the file at `9e9f4d34`. Contract §17 says the
plugin changes none of them, so a reformat, a re-encoding or a fourth file
fails here.
"""

from __future__ import annotations

import hashlib
import json
import unittest
import urllib.error
import urllib.request
from pathlib import Path

import contract
import fakes
from test_semanticly import cli

TESTDATA = Path(__file__).resolve().parents[1] / "testdata"

SHA256 = {
    "ingest_slice.json": "63463a62a318912d585547feddcddfba81641df949130b77a8e2a5eedc885034",
    "relative_time.json": "7d382ed2ab9e4102baed7d041a86701505ca33311a25426955a2987c9759e665",
    "capture_verdicts.json": contract.CAPTURE_VERDICTS["sha256"],
}


class Fixtures(unittest.TestCase):
    def test_the_testdata_directory_holds_the_three_server_copies_unchanged(self):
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
                yield (
                    basis,
                    phrase,
                    contract.FIRST_CALL_SHAPE.format(
                        org="acme", slug="support", basis=basis, phrase=phrase
                    ),
                )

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
            org="acme", slug="support", basis="named", phrase=contract.PHRASES["named"][0]
        )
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

    NAMES = (
        "MINT_NOT_STORED",
        "MINT_NOT_STORED_REMEMBER",
        "MINT_LATE",
        "MINT_LATE_REMEMBER",
        "TOKEN_EXPIRED_LINE",
    )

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


class CapturePins(unittest.TestCase):
    """Task 0.2. The keys of the capture round, each held beside its capture contract section."""

    def test_the_capture_verdicts_pin_names_the_server_commit_and_its_branch(self):
        pin = contract.CAPTURE_VERDICTS
        self.assertEqual(pin["commit"], "9e9f4d344dc2399734b2657c83818d5cf01c23d8")
        self.assertEqual(pin["branch"], "main")
        self.assertEqual(pin["sha256"], SHA256["capture_verdicts.json"])
        self.assertTrue((TESTDATA / "capture_verdicts.json").is_file())

    def test_the_keys_of_connection_capture_and_the_provision_202_are_pinned(self):
        self.assertEqual(contract.CONNECTION_KEYS, ("scopes", "branch"))
        self.assertEqual(contract.BRANCH_KEYS, ("state", "name", "reason"))
        self.assertEqual(contract.BRANCH_STATES, ("bound", "assigned", "pending", "failed", "none"))
        self.assertEqual(contract.CAPTURE_KEYS, ("as_of", "failed", "more", "last_done_at"))
        self.assertEqual(
            contract.CAPTURE_FAILED_KEYS, ("id", "session_ref", "reason", "decided_at")
        )
        self.assertEqual(
            contract.PROVISION_PENDING_KEYS, ("status", "repo", "retry_after_seconds", "notice")
        )

    def test_every_capture_pin_has_a_source(self):
        pinned = {
            name for name in vars(contract) if name.isupper() and name in contract.CAPTURE_SOURCES
        }
        self.assertIn("CONNECTION_KEYS", pinned)
        for name, source in contract.CAPTURE_SOURCES.items():
            with self.subTest(source=name):
                self.assertTrue(hasattr(contract, name))
                self.assertTrue(source.strip())
        for name in (
            "CAPTURE_VERDICTS",
            "CONNECTION_KEYS",
            "CAPTURE_KEYS",
            "PROVISION_PENDING_KEYS",
        ):
            with self.subTest(section=name):
                self.assertIn("contract", contract.CAPTURE_SOURCES[name])


class CaptureFakes(unittest.TestCase):
    """Task 0.2. The script entries a test hands a `FakeMount` for the capture round."""

    def test_a_fake_context_answer_leaves_connection_and_capture_out_until_given(self):
        old = fakes.context_answer()["body"]
        self.assertNotIn("connection", old)
        self.assertNotIn("capture", old)
        for key in contract.CONTEXT_NOT_ANSWERED:
            self.assertNotIn(key, old)
        new = fakes.context_answer(
            connection=fakes.connection_object(), capture=fakes.capture_object()
        )
        self.assertEqual(tuple(new["body"]["connection"]), contract.CONNECTION_KEYS)
        self.assertEqual(tuple(new["body"]["connection"]["branch"]), contract.BRANCH_KEYS)
        self.assertEqual(tuple(new["body"]["capture"]), contract.CAPTURE_KEYS)
        self.assertEqual(new["status"], 200)
        self.assertLessEqual(set(new["body"]), set(contract.CONTEXT_ANSWER_KEYS))

    def test_a_fake_context_refuses_no_branch_without_connection_or_capture(self):
        entry = fakes.context_no_branch("acme", "support", "https://console.test")
        self.assertEqual(entry["status"], 422)
        self.assertEqual(entry["body"]["error"]["code"], "no_branch")
        self.assertEqual(
            entry["body"]["error"]["message"],
            contract.REFUSALS["no_branch"]["texts"]["cli"].format(
                org="acme", slug="support", url="https://console.test"
            ),
        )
        self.assertEqual(set(entry["body"]), {"error"})

    def test_a_fake_context_refuses_bad_surface_with_a_422(self):
        entry = fakes.context_bad_surface()
        self.assertEqual(entry["status"], contract.BAD_SURFACE_STATUS)
        self.assertEqual(entry["body"]["error"]["code"], contract.BAD_SURFACE)

    def test_a_fake_mcp_call_is_refused_no_such_repo_in_the_mounts_words(self):
        result = fakes.mcp_no_such_repo("acme/support")["result"]
        self.assertTrue(result["isError"])
        error = result["structuredContent"]["error"]
        self.assertEqual(error["code"], "no_such_repo")
        self.assertEqual(
            error["message"],
            contract.REFUSALS["no_such_repo"]["texts"]["mount"].format(ref="acme/support"),
        )

    def test_a_fake_provision_202_carries_a_notice_only_when_given(self):
        plain = fakes.provision_accepted(2)
        self.assertEqual(plain["status"], contract.PROVISION_PENDING_STATUS)
        self.assertEqual(set(plain["body"]), {"status", "repo", "retry_after_seconds"})
        noted = fakes.provision_accepted(2, notice="You hold write.")
        self.assertEqual(tuple(noted["body"]), contract.PROVISION_PENDING_KEYS)

    def test_a_fake_client_binding_answers_bound_bad_json_and_already_bound(self):
        self.assertEqual(fakes.client_binding_bound("agents/x")["status"], 200)
        self.assertEqual(fakes.client_binding_bound("agents/x")["body"]["branch"], "agents/x")
        bad = fakes.client_binding_bad_json()
        self.assertEqual((bad["status"], bad["body"]["error"]["code"]), (400, "bad_json"))
        bound = fakes.client_binding_already_bound("agents/other")
        self.assertEqual((bound["status"], bound["body"]["error"]["code"]), (409, "already_bound"))
        self.assertEqual(bound["body"]["branch"], "agents/other")
        self.assertNotIn("branch", bound["body"]["error"])
        self.assertEqual(
            bound["body"]["error"]["message"],
            "This connection already writes on agents/other in acme/support, so "
            'nothing changed. Send `"replace": true` to move it.',
        )

    def test_a_mount_serves_the_rest_route_and_the_binding_put_from_a_script(self):
        context = "POST " + contract.CONTEXT_PATH.format(org="acme", repo="support")
        binding = "PUT " + contract.CLIENT_BINDING_PATH.format(org="acme", repo="support")
        mount = fakes.FakeMount(
            {
                context: [fakes.context_no_branch(), fakes.context_answer()],
                binding: [fakes.client_binding_bad_json(), fakes.client_binding_bound()],
            }
        )
        self.addCleanup(mount.close)

        def call(method, key, body):
            path = key.split(" ", 1)[1]
            request = urllib.request.Request(
                mount.url + path, json.dumps(body).encode(), method=method
            )
            try:
                with urllib.request.urlopen(request) as answer:
                    return answer.status
            except urllib.error.HTTPError as refused:
                return refused.code

        self.assertEqual([call("POST", context, {}), call("POST", context, {})], [422, 200])
        self.assertEqual(
            [call("PUT", binding, {"replace": True}), call("PUT", binding, {"replace": True})],
            [400, 200],
        )
        self.assertEqual([r["method"] for r in mount.requests], ["POST", "POST", "PUT", "PUT"])


if __name__ == "__main__":
    unittest.main()
