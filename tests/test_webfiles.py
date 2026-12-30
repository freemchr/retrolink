import http.client
import os
import tempfile
import threading
import unittest
from pathlib import Path

from retrolink import webfiles


class WebFilesTests(unittest.TestCase):
    def setUp(self):
        box = tempfile.TemporaryDirectory()
        self.addCleanup(box.cleanup)
        self.root = Path(box.name, "files")
        (self.root / "roms/a & b").mkdir(parents=True)
        (self.root / "roms/a & b/Spiel ü.bin").write_bytes(b"12345")
        (self.root / "roms/page.html").write_text("<script>")
        (self.root / ".hidden").write_text("secret")
        Path(box.name, "outside.txt").write_text("secret")
        os.symlink(Path(box.name, "outside.txt"), self.root / "escape.txt")
        os.symlink(self.root / "roms", self.root / "games")
        webfiles.Handler.log_message = lambda *args: None
        self.server = webfiles.Server(("127.0.0.1", 0), self.root)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def get(self, path, method="GET"):
        link = http.client.HTTPConnection("127.0.0.1", self.server.server_port, timeout=5)
        link.request(method, path)
        answer = link.getresponse()
        data = answer.read()
        link.close()
        return answer.status, answer.getheader("Content-Type"), data

    def test_listing_and_download(self):
        status, kind, page = self.get("/")
        self.assertEqual((status, kind), (200, "text/html"))
        self.assertIn(b'<a href="/roms/">roms</a>', page)
        self.assertNotIn(b"hidden", page)
        page = self.get("/games/a%20%26%20b/")[2]
        self.assertIn(b"Spiel &#252;.bin", page)
        self.assertIn(b'<a href="/games/">Back</a>', page)
        self.assertEqual(self.get("/roms/a%20%26%20b/Spiel%20%C3%BC.bin")[2], b"12345")
        self.assertEqual(self.get("/roms/a%20%26%20b/Spiel%20%C3%BC.bin", "HEAD")[2], b"")
        self.assertEqual(self.get("/roms/page.html")[1], "application/octet-stream")

    def test_stays_inside(self):
        for path in ("/../outside.txt", "/%2e%2e/outside.txt", "/escape.txt", "/.hidden", "/%00", "/roms/..%2f..%2foutside.txt", "/none"):
            self.assertEqual(self.get(path)[0], 404, path)
        self.assertEqual(self.get("/", "POST")[0], 501)
