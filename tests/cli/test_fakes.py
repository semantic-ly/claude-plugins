"""Tests for the stand-in server itself, so the privacy proofs can trust its record."""

from __future__ import annotations

import http.client
import unittest
import urllib.parse

import fakes


class RecordTests(unittest.TestCase):
    def test_every_method_and_a_chunked_body_are_recorded(self):
        """Drives `FakeMount` with HEAD, PATCH, OPTIONS and a chunked POST."""

        mount = fakes.FakeMount({})
        self.addCleanup(mount.close)
        host = urllib.parse.urlsplit(mount.url).netloc

        for method in ("HEAD", "PATCH", "OPTIONS"):
            connection = http.client.HTTPConnection(host, timeout=5)
            connection.request(method, "/probe?q=zq7")
            connection.getresponse().read()
            connection.close()

        connection = http.client.HTTPConnection(host, timeout=5)
        connection.putrequest("POST", "/chunked")
        connection.putheader("Transfer-Encoding", "chunked")
        connection.endheaders()
        for piece in (b"zq7chu", b"nked-body"):
            connection.send(b"%x\r\n%s\r\n" % (len(piece), piece))
        connection.send(b"0\r\n\r\n")
        connection.getresponse().read()
        connection.close()

        self.assertEqual([r["method"] for r in mount.requests],
                         ["HEAD", "PATCH", "OPTIONS", "POST"])
        wire = mount.wire()
        self.assertEqual(wire[-1].raw, b"zq7chunked-body")
        self.assertIn(b"zq7chunked-body", wire[-1].blob())
        self.assertEqual(mount.connections, 4)


if __name__ == "__main__":
    unittest.main()
