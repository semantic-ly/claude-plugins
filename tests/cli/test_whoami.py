"""Tests for what `semanticly whoami` prints about the repository.

Each run drives `main` against `fakes.FakeMount`, which answers `GET /v1/whoami`,
the branch list and `list_repos` on one origin. The tokens sit in the keychain
stand-in, so the unscoped token and the repository's token are told apart by
the bearer each request carries.
"""

from __future__ import annotations

import json
import os

import contract
import fakes
from test_init import GUIDANCE, TERMINAL_SENTENCE
from test_ingest import ENV_TOKEN_REFUSED
from test_mcp_client import REPO_SECRET, UNSCOPED_SECRET
from test_resolve import MEMBER_DEFAULT, ORG_DEFAULT, REPO, DefaultTestCase
from test_semanticly import cli

WHOAMI = {"agent": None, "org": "acme", "scopes": ["read"], "token": "dana-cli"}
BRANCHES_PATH = "/v1/repos/acme/support/branches"
BRANCHES = [
    {"name": "agents/team/shared", "bound_connections": 3, "last_write_at": None, "bound": False},
    {"name": "agents/dana", "bound_connections": 1, "last_write_at": None, "bound": True},
]
# The plan's own line (§5.622, question D62), which `contract.py` does not hold.
UNCONFIRMED_BASIS = (
    "basis  a default not yet confirmed on this machine; run `semanticly login` in a terminal"
)
NOT_WRITER = {
    "error": {
        "code": "insufficient_level",
        "message": "This token's holder does not hold the level this operation needs.",
    }
}


class WhoamiTestCase(DefaultTestCase):
    def serve_whoami(
        self,
        *,
        resolved: object = ORG_DEFAULT,
        branches=None,
        repo_token: bool = True,
        announced: bool = True,
    ) -> fakes.FakeMount:
        """A mount for `whoami`, with the default announced as `login` leaves it."""

        answer = fakes.http_answer(200, {"branches": BRANCHES if branches is None else branches})
        mount = self.start_mount(
            {
                "GET /v1/whoami": fakes.http_answer(200, WHOAMI),
                f"GET {BRANCHES_PATH}": answer,
            },
            resolved=resolved,
            repo_token=repo_token,
        )
        if announced:
            self.announce(mount)
        return mount

    @staticmethod
    def requests_to(mount: fakes.FakeMount, path: str) -> list[dict]:
        return [r for r in mount.requests if r["path"] == path]

    def snapshot(self) -> dict:
        return {
            str(p): p.read_bytes()
            for root in (self.home, self.project)
            for p in root.rglob("*")
            if p.is_file()
        }

    def stores(self) -> int:
        """How many times the keychain stand-in was asked to store a secret."""

        return len([c for c in self.shim.calls() if c["argv"][:1] in (["-i"], ["store"])])

    def lines(self, *flags: str) -> list[str]:
        code, out, err = self.run_cli(["whoami", *flags])
        self.assertEqual(code, 0, err)
        return out.splitlines()


class WhoamiRepositoryTests(WhoamiTestCase):
    def test_whoami_prints_the_repository_the_basis_and_the_bound_branch(self):
        """Drives `cmd_whoami` through the §5.1 order, then the branch list."""

        member = contract.CLIENT_PHRASES["member_default"].format(org="acme")
        cases = (
            ("a file", ORG_DEFAULT, True, ".semanticly"),
            ("an organization default", ORG_DEFAULT, False, contract.CLIENT_PHRASES["org_default"]),
            ("a member default", MEMBER_DEFAULT, False, member),
        )
        for name, resolved, with_file, phrase in cases:
            with self.subTest(source=name):
                mount = self.serve_whoami(resolved=resolved)
                marker = self.project / ".semanticly"
                marker.unlink(missing_ok=True)
                if with_file:
                    marker.write_text(f"{REPO}\n", encoding="utf-8")
                self.assertEqual(
                    self.lines(),
                    [
                        "org    acme",
                        "token  dana-cli",
                        "agent  —",
                        "scopes read",
                        f"repo   {REPO}",
                        f"basis  {phrase}",
                        "branch agents/dana",
                    ],
                )
                (branches,) = self.requests_to(mount, BRANCHES_PATH)
                self.assertEqual(branches["headers"]["authorization"], f"Bearer {REPO_SECRET}")
                (who,) = self.requests_to(mount, "/v1/whoami")
                self.assertEqual(who["headers"]["authorization"], f"Bearer {UNSCOPED_SECRET}")

        with self.subTest(source="neither"):
            mount = self.serve_whoami(resolved=None)
            (self.project / ".semanticly").unlink(missing_ok=True)
            self.assertEqual(
                self.lines(),
                [
                    "org    acme",
                    "token  dana-cli",
                    "agent  —",
                    "scopes read",
                    "repo   —",
                    "basis  —",
                    "branch —",
                ],
            )
            self.assertEqual(self.requests_to(mount, BRANCHES_PATH), [])

    def test_whoami_prints_a_dash_for_a_reader_with_no_token_and_with_no_bound_row(self):
        """Drives the branch line's three ways to know nothing."""

        (self.project / ".semanticly").write_text(f"{REPO}\n", encoding="utf-8")

        with self.subTest(case="a reader"):
            mount = self.serve_whoami()
            mount.script[f"GET {BRANCHES_PATH}"] = fakes.http_answer(403, NOT_WRITER)
            lines = self.lines()
            self.assertEqual(lines[-3:], [f"repo   {REPO}", "basis  .semanticly", "branch —"])
            self.assertEqual(len(self.requests_to(mount, BRANCHES_PATH)), 1)

        with self.subTest(case="no repository token"):
            mount = self.serve_whoami(repo_token=False)
            self.assertEqual(self.lines()[-1], "branch —")
            self.assertEqual(self.requests_to(mount, BRANCHES_PATH), [])

        with self.subTest(case="no bound row"):
            self.serve_whoami(branches=[{**row, "bound": False} for row in BRANCHES])
            self.assertEqual(self.lines()[-1], "branch —")

    def test_whoami_never_provisions_and_writes_nothing(self):
        """Drives `cmd_whoami` under a default, with every file and keychain store counted."""

        mount = self.serve_whoami()
        before = self.snapshot()
        stores = self.stores()
        self.lines()
        self.assertEqual([r for r in mount.requests if r["path"].endswith("/provision")], [])
        self.assertEqual(self.snapshot(), before, "a file changed")
        self.assertEqual(self.stores(), stores, "the keychain was written")

    def test_whoami_json_adds_one_resolution_key_to_the_servers_body(self):
        """Drives `cmd_whoami --json`, which keeps the server's body and adds `resolution`."""

        self.serve_whoami()
        code, out, err = self.run_cli(["whoami", "--json"])
        self.assertEqual(code, 0, err)
        shown = json.loads(out)
        self.assertEqual(set(shown) - set(WHOAMI), {"resolution"})
        for key, value in WHOAMI.items():
            self.assertEqual(shown[key], value)
        self.assertEqual(
            shown["resolution"],
            {"basis": "org_default", "branch": "agents/dana", "level": "write", "repo": REPO},
        )


class RefusedTokenTests(WhoamiTestCase):
    def test_a_whoami_refused_under_semanticly_token_ends_on_its_sentence_for_both_codes(self):
        """G-n. Drives `GET /v1/whoami` under the variable's token, refused with each code.

        `login` stores a token the variable hides, so the line ends with the
        sentence for the variable. Nothing is deleted or minted.
        """

        secret = "slt_env_99887766554433221100ffeeddcc"
        for code in ("token_expired", "invalid_token"):
            with self.subTest(code=code):
                mount = self.start_mount(
                    {
                        "GET /v1/whoami": fakes.http_answer(
                            401, {"error": {"code": code, "message": "The token has expired."}}
                        )
                    }
                )
                os.environ["SEMANTICLY_TOKEN"] = secret
                self.addCleanup(os.environ.pop, "SEMANTICLY_TOKEN", None)

                status, out, err = self.run_cli(["whoami"])

                self.assertEqual((status, out), (cli.EXIT_API, ""), err)
                [line] = [line for line in err.splitlines() if line.startswith("semanticly")]
                self.assertEqual(
                    line,
                    f"semanticly: 401 {code} \N{EM DASH} The token has "
                    f"expired. {ENV_TOKEN_REFUSED}",
                )
                self.assertNotIn(secret, err)
                self.assertEqual(self.shim.deletes(), [])
                self.assertEqual([r for r in mount.requests if r["path"] == "/mcp/cli-token"], [])


class UnannouncedDefaultTests(WhoamiTestCase):
    def test_whoami_and_the_read_only_init_read_no_branches_of_an_unannounced_default(self):
        """C-137: drives `cmd_whoami` and `init_read_only` under a default with no announced entry."""

        for basis, resolved in (("org_default", ORG_DEFAULT), ("member_default", MEMBER_DEFAULT)):
            with self.subTest(command="whoami", basis=basis):
                mount = self.serve_whoami(resolved=resolved, announced=False)
                self.assertEqual(
                    self.lines(),
                    [
                        "org    acme",
                        "token  dana-cli",
                        "agent  —",
                        "scopes read",
                        "repo   —",
                        UNCONFIRMED_BASIS,
                        "branch —",
                    ],
                )
                self.assertEqual(self.requests_to(mount, BRANCHES_PATH), [])
                self.assertEqual(
                    self.tool_names(mount),
                    ["list_repos"],
                    "the one request after `GET /v1/whoami` is the lookup",
                )
                self.assertEqual(
                    [r["path"] for r in mount.requests if r["path"] != "/mcp"], ["/v1/whoami"]
                )

        with self.subTest(command="whoami --json"):
            self.serve_whoami(announced=False)
            code, out, err = self.run_cli(["whoami", "--json"])
            self.assertEqual(code, 0, err)
            resolution = json.loads(out)["resolution"]
            self.assertEqual(
                (resolution["repo"], resolution["branch"], resolution["basis"]),
                (None, None, "unannounced"),
            )

        for name, argv in (
            ("no --repo", ["init"]),
            ("--repo naming the default", ["init", "--repo", REPO]),
        ):
            with self.subTest(command="init", flag=name):
                mount = self.serve_whoami(announced=False)
                code, out, err = self.run_cli(argv)
                self.assertEqual(code, 0, err)
                self.assertEqual(self.requests_to(mount, BRANCHES_PATH), [])
                self.assertIn(TERMINAL_SENTENCE, out, "the sentence stands in for the branch list")
                self.assertNotIn(GUIDANCE, out)
                self.assertEqual(
                    [r for r in mount.requests if r["method"] != "POST" and r["path"] != "/mcp"], []
                )

        with self.subTest(command="init", flag="a .semanticly file naming the default"):
            mount = self.serve_whoami(announced=False)
            (self.project / ".semanticly").write_text(f"{REPO}\n", encoding="utf-8")
            code, out, err = self.run_cli(["init"])
            self.assertEqual(code, 0, err)
            self.assertEqual(
                len(self.requests_to(mount, BRANCHES_PATH)),
                1,
                "a file is the person's own statement, so the rule leaves it alone",
            )
            (self.project / ".semanticly").unlink()

        with self.subTest(entry="planted"):
            mount = self.serve_whoami(announced=False)
            self.announce(mount)
            self.assertEqual(
                self.lines()[-3:],
                [
                    f"repo   {REPO}",
                    f"basis  {contract.CLIENT_PHRASES['org_default']}",
                    "branch agents/dana",
                ],
            )
            self.assertEqual(len(self.requests_to(mount, BRANCHES_PATH)), 1)
            mount.requests.clear()
            code, out, err = self.run_cli(["init", "--repo", REPO])
            self.assertEqual(code, 0, err)
            [branches] = self.requests_to(mount, BRANCHES_PATH)
            self.assertEqual(branches["headers"]["authorization"], f"Bearer {REPO_SECRET}")
            lines = out.splitlines()
            self.assertEqual(
                lines[lines.index(GUIDANCE) + 1],
                "  1. agents/team/shared",
                "the numbering starts at the route's first row, as C-74 reads it",
            )
            self.assertNotIn(contract.OWN_BRANCH_ROW, out)
            self.assertEqual(
                [
                    r
                    for r in mount.requests
                    if r["method"] == "PUT" or r["path"].endswith("/provision")
                ],
                [],
            )
            mount.requests.clear()
            code, out, err = self.run_cli(["init"])
            self.assertEqual(code, 0, err)
            self.assertEqual(
                self.requests_to(mount, BRANCHES_PATH),
                [],
                "no flag and no file reads no branch list, announced or not",
            )
            self.assertNotIn(TERMINAL_SENTENCE, out, "the sentence is for an unannounced default")
            self.assertIn(f"  1. {REPO} · write", out)
