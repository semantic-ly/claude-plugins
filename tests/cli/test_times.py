"""The times the CLI reads from the server, on every Python it supports, 3.9 included.

The routes write a UTC time with a `Z` suffix. `datetime.fromisoformat` reads
that suffix only from Python 3.11, so the CLI must not hand it a `Z` as is.
This module uses nothing newer than 3.9, so it runs on the floor itself.
"""

from __future__ import annotations

import unittest
from datetime import datetime, timedelta, timezone

from test_semanticly import cli

NOW = datetime(2026, 12, 16, 12, 0, 0, tzinfo=timezone.utc)


class LastWritePhraseTests(unittest.TestCase):
    """`last_write_phrase` reads the branch route's `last_write_at`."""

    def test_a_time_ending_in_z_reads_on_every_supported_python(self):
        """A `Z` time is the route's own form; on 3.9 it printed nothing before the fix."""

        when = (NOW - timedelta(hours=3)).strftime("%Y-%m-%dT%H:%M:%SZ")
        self.assertEqual(cli.last_write_phrase(when, NOW), "last write 3h ago")

    def test_a_time_with_an_offset_still_reads(self):
        when = (NOW - timedelta(minutes=5)).isoformat()
        self.assertEqual(cli.last_write_phrase(when, NOW), "last write 5m ago")

    def test_a_time_with_no_zone_and_a_value_that_does_not_parse_print_nothing(self):
        self.assertEqual(cli.last_write_phrase("2026-12-16T09:00:00", NOW), "")
        self.assertEqual(cli.last_write_phrase("yesterday", NOW), "")
        self.assertEqual(cli.last_write_phrase("Z", NOW), "")

    def test_a_null_says_no_writes_yet(self):
        self.assertEqual(cli.last_write_phrase(None, NOW), "no writes yet")


if __name__ == "__main__":
    unittest.main()
