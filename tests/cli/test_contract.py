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


if __name__ == "__main__":
    unittest.main()
