import http.client
import io
import os
import socket
import struct
import tempfile
import threading
import unittest
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from unittest import mock

from retrolink import clock, gopher, oldweb
from retrolink.system import RetroLinkError

from tests.test_retrolink import Case


class Site(BaseHTTPRequestHandler):
    """A modern website."""
    seen = []

    def do_GET(self):
        self.seen.append((self.command, self.path, dict(self.headers)))
        if self.path == "/away":
            self.send_response(302)
            self.send_header("Location", "/caf%C3%A9?q=1")
            self.end_headers()
            return
        body, kind = b"plain", "application/zip"
        if self.path.startswith("/caf"):
            kind = "text/html; charset=utf-8"
            body = ('<!doctype html><script>if (a<b) bad()</script><style>x{}</style><nav><a href="https://x.org/a">'
                    'Caf\u00e9 \u201cnew\u201d \u4e2d</a></nav><img src="/p.webp"><a href="javascript:x()">j</a>').encode()
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Set-Cookie", "a=b; Secure; HttpOnly; Path=/")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_POST(self):
        self.seen.append(self.rfile.read(int(self.headers["Content-Length"])))
        self.do_GET()

    def log_message(self, *_):
        pass


def serve(test, server):
    threading.Thread(target=server.serve_forever, daemon=True).start()
    test.addCleanup(server.server_close)
    test.addCleanup(server.shutdown)
    return server.server_address[1]


class OldWebTests(unittest.TestCase):
    def setUp(self):
        oldweb.PLAIN.clear()
        self.site = serve(self, ThreadingHTTPServer(("127.0.0.1", 0), Site))
        self.proxy = serve(self, oldweb.Server(("127.0.0.1", 0)))

    def get(self, url, method="GET", body=None):
        link = http.client.HTTPConnection("127.0.0.1", self.proxy, timeout=10)
        self.addCleanup(link.close)
        link.request(method, url, body)
        answer = link.getresponse()
        return answer, answer.read()

    def test_modern_page_becomes_plain(self):
        with mock.patch.object(oldweb, "on_internet", return_value=True):
            answer, page = self.get(f"http://127.0.0.1:{self.site}/away")
            self.assertEqual((answer.status, answer.getheader("Content-Type")), (200, "text/html"))
            for gone in (b"bad()", b"x{}", b"https:", b"javascript", b"nav"):
                self.assertNotIn(gone, page)
            self.assertIn(b'<a href="http://x.org/a">Caf\xe9 "new" ?</a>', page)
            self.assertIn(b'/p.webp">', page)
            self.assertEqual(answer.getheader("Set-Cookie"), "a=b; Path=/")
            self.assertEqual(self.get(f"http://127.0.0.1:{self.site}/f.zip")[1], b"plain")
            self.get(f"http://127.0.0.1:{self.site}/form", "POST", b"q=1")
            self.assertIn(b"q=1", Site.seen)

    def test_home_network_is_out_of_reach(self):
        Site.seen.clear()
        for host in (f"127.0.0.1:{self.site}", f"localhost:{self.site}", "192.168.1.1", "[::1]", "0.0.0.0", "10.0.0.1"):
            answer, page = self.get(f"http://{host}/")
            self.assertEqual(answer.status, 502, host)
        self.assertEqual(Site.seen, [])
        for bad in ("::ffff:192.168.1.1", "169.254.169.254", "fe80::1", "224.0.0.1", "100.64.0.1"):
            self.assertFalse(oldweb.on_internet(bad), bad)
        self.assertTrue(oldweb.on_internet("8.8.8.8"))
        self.assertEqual(self.get("ftp://example.com/")[0].status, 502)
        self.assertEqual(self.get("http://bad:port/")[0].status, 502)

    def test_redirect_to_home_network_is_refused(self):
        real = oldweb.on_internet
        asked = []

        def first_only(address):
            asked.append(address)
            return len(asked) == 1 or real(address)
        with mock.patch.object(oldweb, "on_internet", side_effect=first_only):
            self.assertEqual(self.get(f"http://127.0.0.1:{self.site}/away")[0].status, 502)

    def test_welcome_and_archive(self):
        self.assertIn(b"It works", self.get("/")[1])
        self.assertEqual(oldweb.unlock(b'<A HREF="https://a.b/">https://x</A>'), b'<A HREF="http://a.b/">https://x</A>')

    @unittest.skipIf(oldweb.Image is None, "Pillow is not installed")
    def test_pictures(self):
        out = io.BytesIO()
        oldweb.Image.new("RGBA", (1200, 800), (255, 0, 0, 90)).save(out, "WEBP")
        data, kind = oldweb.picture(out.getvalue(), "image/webp")
        self.assertEqual(kind, "image/jpeg")
        self.assertEqual(oldweb.Image.open(io.BytesIO(data)).size, (600, 400))
        self.assertIsNone(oldweb.picture(b"<svg/>", "image/svg+xml"))


class ClockTests(unittest.TestCase):
    def test_sntp(self):
        ask = bytes([0x1B]) + bytes(39) + b"ORIGINAL"
        answer = clock.sntp(ask, 1000000000.5, now=lambda: 1000000000.75)
        self.assertEqual((len(answer), answer[0], answer[1]), (48, 0x1C, 3))
        self.assertEqual(answer[24:32], b"ORIGINAL")
        self.assertEqual(struct.unpack(">II", answer[40:]), (1000000000 + 2208988800, 3 << 30))
        self.assertEqual(clock.sntp(ask, 1, synced=False)[1], 10)
        for bad in (b"", ask[:47], bytes([0x1C]) + ask[1:], bytes([0x1E]) + ask[1:]):
            self.assertIsNone(clock.sntp(bad, 0))
        self.assertEqual(len(clock.stamp(2 ** 32 - 1)), 8)


class GopherTests(unittest.TestCase):
    def ask(self, port, text):
        with socket.create_connection(("127.0.0.1", port), 5) as link:
            link.sendall(text + b"\r\n")
            return b"".join(iter(lambda: link.recv(4096), b""))

    def test_gopher(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        root = Path(box.name, "files")
        (root / "Games").mkdir(parents=True)
        (root / "Games/a b.zip").write_bytes(b"\x00zip")
        (root / "read.txt").write_text("one\n.two\n")
        (root / ".hidden").write_text("no")
        Path(box.name, "secret").write_text("no")
        os.symlink("../secret", root / "leak")
        port = serve(self, gopher.Server(("127.0.0.1", 0), root))
        top = self.ask(port, b"")
        self.assertIn(b"1Games\t/Games\t127.0.0.1\t", top)
        self.assertNotIn(b"hidden", top)
        self.assertIn(b"9a b.zip\t/Games/a b.zip\t", self.ask(port, b"/Games"))
        self.assertEqual(self.ask(port, b"/Games/a b.zip"), b"\x00zip")
        self.assertEqual(self.ask(port, b"read.txt"), b"one\r\n..two\r\n.\r\n")
        for bad in (b"/../secret", b"/leak", b"/.hidden", b"/none"):
            self.assertTrue(self.ask(port, bad).startswith(b"3"), bad)


class ExtraServiceTests(Case):
    def test_nfs(self):
        self.engine.install("nfs", {"networks": "192.168.1.0/24"})
        text = (self.root / "etc/exports.d/retrolink.exports").read_text()
        self.assertIn("/srv/retrolink 192.168.1.0/24(ro,", text)
        self.assertIn("all_squash", text)
        with self.assertRaises(RetroLinkError):
            self.engine.install("nfs", {"networks": ""})

    def test_unpack_and_chd(self):
        (self.storage / "a.zip").write_bytes(b"x")
        (self.storage / "b.cue").write_text("x")
        (self.storage / "b.chd").write_text("x")
        self.engine.unpack("a.zip")
        self.assertTrue(any(c[0][0] == "timeout" and "unar" in c[0] for c in self.system.commands))
        for call, path in ((self.engine.unpack, "a.exe"), (self.engine.unpack, "../a.zip"), (self.engine.unpack, None),
                           (self.engine.squeeze, "b.cue"), (self.engine.squeeze, "a.zip")):
            with self.assertRaises(RetroLinkError, msg=path):
                call(path)
