import hashlib
import os
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path

from retrolink import bbs


class BbsTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name) / "store"
        for name, data in {"roms/c64/Game One.prg": bytes(range(256)) * 40, "readme.txt": b"Hello\nWorld\n", ".hidden": b"x",
                           "bbs/welcome.txt": b"Have fun!", "uploads/old.txt": b"old"}.items():
            (self.root / name).parent.mkdir(parents=True, exist_ok=True)
            (self.root / name).write_bytes(data)
        (Path(temp.name) / "secret.txt").write_text("secret")
        (self.root / "out").symlink_to(Path(temp.name))
        self.server = bbs.Server(("127.0.0.1", 0), self.root, "retro", True)
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)

    def call(self, key=b"\x08", width=b"80\r"):
        line = socket.create_connection(self.server.server_address, timeout=8)
        self.addCleanup(line.close)
        self.assertIn(b"RETRO BBS", self.until(line, b"DELETE: "))
        line.sendall(key)
        if key != b"\x14":
            line.sendall(width)
        return line

    def until(self, line, wanted):
        heard = b""
        while wanted not in heard:
            data = line.recv(1)
            self.assertTrue(data, heard)
            heard += data
        return heard

    def test_browse_view_and_leave(self):
        line = self.call()
        self.assertIn(b"Have fun!", self.until(line, b"choice: "))
        line.sendall(b"f\r")
        page = self.until(line, b"> ")
        for shown in (b"   1 bbs", b"   2 roms", b"DIR", b"readme.txt"):
            self.assertIn(shown, page)
        self.assertNotIn(b"hidden", page)
        self.assertNotIn(b" out", page)
        line.sendall(b"4\r")
        self.assertIn(b"12 bytes", self.until(line, b"Return: "))
        line.sendall(b"v\r")
        self.assertIn(b"Hello\r\nWorld\r\n", self.until(line, b"Return "))
        line.sendall(b"\r")
        self.until(line, b"> ")
        line.sendall(b"99\rq\r")
        self.until(line, b"choice: ")
        line.sendall(b"s\r")
        self.until(line, b"name: ")
        line.sendall(b"game\r")
        self.assertIn(b"Game One.prg", self.until(line, b"> "))
        line.sendall(b"q\rg\r")
        self.until(line, b"Goodbye, and thanks")
        self.until(line, b"\n")
        self.assertEqual(line.recv(10), b"")

    def test_commodore(self):
        line = self.call(b"\x14")
        page = self.until(line, b"CHOICE: ".replace(b"C", b"C"))
        self.assertIn(b"\xc6ILES\r", page)      # 'Files' as a C64 writes it
        self.assertNotIn(b"\n", page.split(b"\x93")[1])
        line.sendall(b"\x46\r")
        self.assertIn(b"README.TXT", self.until(line, b"> "))

    def test_nothing_outside_and_uploads_never_replace(self):
        caller = bbs.Caller.__new__(bbs.Caller)
        caller.server = self.server
        for parts in (["out", "secret.txt"], ["..", "secret.txt"], ["/etc/passwd"]):
            self.assertIsNone(caller.real(parts))
        (self.root / "old.txt").write_bytes(b"new")
        self.assertEqual(bbs.keep(self.root / "old.txt", self.root / "uploads"), "old-2.txt")
        self.assertEqual((self.root / "uploads/old.txt").read_bytes(), b"old")

    @unittest.skipUnless(shutil.which("sz") and shutil.which("rz"), "needs lrzsz")
    def test_real_transfers(self):
        wanted = hashlib.sha256((self.root / "roms/c64/Game One.prg").read_bytes()).digest()
        for letter, command in ((b"z", ["rz", "-b"]), (b"y", ["rb", "-b"]), (b"x", ["rx", "-b", "Game One.prg"]),
                                (b"k", ["rx", "-b", "Game One.prg"])):
            with tempfile.TemporaryDirectory() as folder:
                line = self.call()
                line.sendall(b"s\rgame\r1\r" + letter + b"\r")
                self.until(line, b"download now.\r\n")
                os.set_blocking(line.fileno(), True)
                line.settimeout(None)
                subprocess.run(command, cwd=folder, stdin=line, stdout=line, stderr=subprocess.DEVNULL, timeout=40, check=True)
                got = (Path(folder) / "Game One.prg").read_bytes()
                self.assertEqual(hashlib.sha256(got[:10240]).digest(), wanted, command)
                line.settimeout(8)
                self.assertIn(b"complete", self.until(line, b"Press Return"))
        for letter, command in ((b"z", ["sz", "-b"]), (b"y", ["sb", "-b"])):
            line = self.call()
            line.sendall(b"u\r" + letter + b"\r")
            self.until(line, b"upload now.\r\n")
            line.settimeout(None)
            subprocess.run([*command, str(self.root / "roms/c64/Game One.prg")], stdin=line, stdout=line, stderr=subprocess.DEVNULL,
                           timeout=40, check=True)
            line.settimeout(8)
            self.until(line, b"Press Return")
            line.sendall(b"\r")
            self.assertIn(b"Game One", self.until(line, b".prg\r\n"))
        self.assertEqual(sorted(os.listdir(self.root / "uploads")), ["Game One-2.prg", "Game One.prg", "old.txt"])


if __name__ == "__main__":
    unittest.main()
