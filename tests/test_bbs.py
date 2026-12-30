import hashlib
import os
import re
import shutil
import socket
import subprocess
import tempfile
import threading
import unittest
from pathlib import Path
from unittest import mock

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

    def call(self, key=b"\x08", width=b"2\r", name=b"Ace\r"):
        line = socket.create_connection(self.server.server_address, timeout=8)
        self.addCleanup(line.close)
        self.assertIn(b"RETRO BBS", self.until(line, b"DELETE: "))
        line.sendall(key)
        if key != b"\x14":
            line.sendall(width)
        line.sendall(name)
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
        self.until(line, b"thanks for calling!\r\n\r\nNO CARRIER")
        self.until(line, b"\n")
        self.assertEqual(line.recv(10), b"")

    def test_commodore(self):
        line = self.call(b"\x14")
        page = self.until(line, b"CHOICE:")
        self.assertIn(b"\xc6ILES ", page)      # 'Files' as a C64 writes it
        self.assertNotIn(b"\n", page.split(b"\x93")[1])
        self.assertIn(b"\x12 \x92", page)       # the logo's solid blocks
        self.assertNotIn(b"\x01", page)
        line.sendall(b"\x46\r")
        self.assertIn(b"README.TXT", self.until(line, b">"))

    def test_login_and_screens(self):
        for width, columns, colour in ((b"\r", 80, True), (b"2\r", 80, False), (b"40\r", 40, False)):
            page = self.until(self.call(width=width), b"choice:")
            self.assertEqual(b"\x1b[" in page, colour)
            self.assertNotIn(b"\x01", page)
            text = re.sub(rb"\x1b\[[0-9;]*[A-Za-z]", b"", page).decode()
            self.assertIn("MAIN MENU", text)
            self.assertLess(max(map(len, text.split("Your screen")[1].splitlines())), columns)
            frames = [line for line in text.splitlines() if line.strip()[:1] in ("+", "|") and line.rstrip()[-1:] in ("+", "|") and "___" not in line]
            self.assertEqual(len({len(line) for line in frames}), 1, text)

    def test_knows_the_terminal(self):
        for column, charset in ((b"2", "utf-8"), (b"4", "cp437")):
            line = self.call(width=b"1\r", name=b"")
            self.until(line, b"\x1b[6n")
            line.sendall(b"\x1b[9;" + column + b"RAce\r")
            page = self.until(line, b"choice:")
            self.assertIn("╔══".encode(charset), page)
            self.assertIn("██████╗".encode(charset), page)
            self.assertIn(b", Ace!", page)

    def test_callers_are_remembered(self):
        folder = str(self.root.parent)
        with mock.patch.object(self.server, "callers", bbs.Callers(folder)):
            self.assertIn(b"first call", self.until(self.call(), b"choice:"))
            again = self.until(self.call(name=b"\r\x01a^c e;\r"), b"choice:")
            self.assertIn(b"Welcome aboard, ac e!", again)
            self.assertIn(b"last caller was Ace", again)
            line = self.call()
            self.assertIn(b"This is call 2.", self.until(line, b"choice:"))
            line.sendall(b"w\r")
            self.assertIn(b"Node 3   Ace", self.until(line, b"MAIN MENU"))
        kept = bbs.Callers(folder)
        self.assertEqual((kept.total, [name for name, _ in kept.latest(5)][-1:] != []), (3, True))
        (self.root.parent / "callers.json").write_text('{"total": "x", "known": 5}')
        self.assertEqual(bbs.Callers(folder).total, 0)

    def test_all_lines_busy(self):
        self.server.nodes.update(dict.fromkeys(range(1, 17), "x"))
        with socket.create_connection(self.server.server_address, timeout=8) as line:
            self.assertIn(b"busy", self.until(line, b"later."))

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
