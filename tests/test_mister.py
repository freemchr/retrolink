import json
import os
import socketserver
import tempfile
import threading
import time
import unittest
from pathlib import Path
from unittest import mock

from retrolink import misterbackup
from retrolink.system import RetroLinkError
from tests.test_retrolink import Case


class PretendMister(socketserver.StreamRequestHandler):
    """Just enough FTP. Notes every command, to prove that nothing is written."""

    def handle(self):
        def say(text):
            self.wfile.write(f"{text}\r\n".encode())
        server, passive = self.server, None
        say("220 hello")
        while line := self.rfile.readline().decode().strip():
            word, _, rest = line.partition(" ")
            server.said.append(word)
            path = Path(f"{server.card}{rest.removeprefix('/media/fat')}")
            if word == "PASS":
                say("230 in" if rest == "1" else "530 no")
            elif word == "USER":
                say("331 password")
            elif word in ("EPSV", "PASV"):
                passive = socketserver.TCPServer(("127.0.0.1", 0), None)
                port = passive.server_address[1]
                say(f"227 ok (127,0,0,1,{port >> 8},{port & 255})" if word == "PASV" else f"229 ok (|||{port}|)")
            elif word in ("MLSD", "RETR"):
                if not path.exists():
                    say("550 no such file")
                    continue
                say("150 coming")
                data, _ = passive.get_request()
                if word == "RETR":
                    data.sendall(path.read_bytes())
                else:
                    rows = ["type=cdir; .", "type=dir; ..", "type=file;size=1;modify=20260101000000; ../evil"]
                    for item in path.iterdir():
                        info = item.stat()
                        stamp = time.strftime("%Y%m%d%H%M%S", time.gmtime(info.st_mtime))
                        rows.append(f"type={'dir' if item.is_dir() else 'file'};size={info.st_size};modify={stamp}; {item.name}")
                    data.sendall("".join(f"{row}\r\n" for row in rows).encode())
                data.close()
                passive.server_close()
                say("226 done")
            elif word == "SIZE":
                say(f"213 {path.stat().st_size}")
            elif word == "QUIT":
                say("221 bye")
                return
            else:
                say("200 ok")


class BackupTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.card, self.folder = Path(temp.name) / "card", Path(temp.name) / "backups"
        for path, text in {"saves/SNES/Zelda é.sav": "one", "savestates/NES/a.ss": "two", "config/SNES.CFG": "three",
                           "MiSTer.ini": "four", "MiSTer_alt_1.ini": "five", "linux/wpa_supplicant.conf": "wifi",
                           "Scripts/cifs_mount.ini": "password", "games/SNES/game.sfc": "game"}.items():
            (self.card / path).parent.mkdir(parents=True, exist_ok=True)
            (self.card / path).write_text(text)
            os.utime(self.card / path, (1_700_000_000, 1_700_000_000))
        self.server = socketserver.ThreadingTCPServer(("127.0.0.1", 0), PretendMister)
        self.server.daemon_threads, self.server.card, self.server.said = True, self.card, []
        threading.Thread(target=self.server.serve_forever, daemon=True).start()
        self.addCleanup(self.server.server_close)
        self.addCleanup(self.server.shutdown)
        self.stamps = iter(f"2026-01-{day:02}_000000" for day in range(1, 32))
        real = time.strftime
        patcher = mock.patch.object(misterbackup.time, "strftime", lambda f, *a: real(f, *a) if a else next(self.stamps))
        patcher.start()
        self.addCleanup(patcher.stop)

    def go(self, password="1"):
        return misterbackup.backup(str(self.folder), "127.0.0.1", "root", password, self.server.server_address[1])

    def files(self, folder):
        return sorted(str(p.relative_to(self.folder / folder)) for p in (self.folder / folder).rglob("*") if p.is_file())

    def test_copies_only_saves_and_settings(self):
        result = self.go()
        self.assertEqual((result["new"], result["files"]), (True, 5))
        self.assertEqual(self.files(result["folder"]), ["MiSTer.ini", "MiSTer_alt_1.ini", "config/SNES.CFG",
                                                        "saves/SNES/Zelda é.sav", "savestates/NES/a.ss"])
        self.assertLessEqual(set(self.server.said),
                             {"USER", "PASS", "TYPE", "OPTS", "MLSD", "RETR", "EPSV", "PASV", "SIZE", "QUIT"})

    def test_later_backups_keep_old_versions(self):
        first = self.go()["folder"]
        self.assertFalse(self.go()["new"])
        self.assertEqual(os.listdir(self.folder), [first])
        (self.card / "saves/SNES/Zelda é.sav").write_text("further")
        second = self.go()
        self.assertEqual((second["copied"], second["files"]), (1, 5))
        self.assertEqual((self.folder / first / "saves/SNES/Zelda é.sav").read_text(), "one")
        self.assertEqual((self.folder / second["folder"] / "saves/SNES/Zelda é.sav").read_text(), "further")
        self.assertTrue(os.path.samefile(self.folder / first / "MiSTer.ini", self.folder / second["folder"] / "MiSTer.ini"))
        (self.card / "savestates/NES/a.ss").unlink()
        third = self.go()
        self.assertEqual((third["new"], third["files"]), (True, 4))
        self.assertTrue((self.folder / first / "savestates/NES/a.ss").exists())

    def test_keeps_thirty_and_nothing_else_is_deleted(self):
        (self.folder / "mine").mkdir(parents=True)
        with mock.patch.object(misterbackup, "KEPT", 2):
            for text in ("a", "bb", "ccc"):
                (self.card / "MiSTer.ini").write_text(text)
                self.go()
        self.assertEqual(sorted(os.listdir(self.folder)), ["2026-01-02_000000", "2026-01-03_000000", "mine"])

    def test_problems_leave_the_old_backups(self):
        first = self.go()["folder"]
        with self.assertRaisesRegex(misterbackup.Problem, "didn't accept"):
            self.go("wrong")
        self.server.card = self.card / "games"
        with self.assertRaisesRegex(misterbackup.Problem, "really a MiSTer"):
            self.go()
        self.assertEqual(os.listdir(self.folder), [first])


class EngineTests(Case):
    def setUp(self):
        super().setUp()
        self.answer = {"new": True, "files": 5, "copied": 5, "folder": "2026-01-01_000000"}
        patcher = mock.patch.object(self.engine, "mister_copy", side_effect=lambda *a: dict(self.answer))
        self.copy = patcher.start()
        self.addCleanup(patcher.stop)

    def test_whole_life(self):
        self.engine.mister_add("arcade", "192.0.2.7")
        secret = self.root / "etc/retrolink/mister-arcade"
        self.assertEqual((json.loads(secret.read_text())["password"], secret.stat().st_mode & 0o777), ("1", 0o600))
        self.assertTrue((self.root / "etc/systemd/system/retrolink-mister.timer").exists())
        self.assertNotIn("password", json.dumps(self.engine.overview()["misters"]))
        self.copy.reset_mock()
        self.engine.mister_backup(due=True)
        self.copy.assert_not_called()       # already done today
        self.engine.mister_backup("arcade")
        self.copy.assert_called_once()
        self.engine.mister_remove("arcade")
        self.assertFalse(secret.exists() or (self.root / "etc/systemd/system/retrolink-mister.timer").exists())

    def test_switched_off_is_not_an_error_for_the_timer(self):
        self.engine.mister_add("arcade", "192.0.2.7")
        self.copy.side_effect = RetroLinkError("didn't answer")
        with mock.patch("retrolink.engine.time.time", return_value=time.time() + 90000):
            self.engine.mister_backup(due=True)
        with self.assertRaisesRegex(RetroLinkError, "arcade: didn't answer"):
            self.engine.mister_backup("arcade")

    def test_bad_answers(self):
        for name, host in (("../x", "192.0.2.7"), ("Arcade", "192.0.2.7"), ("a", "x y"), ("a", "-x"), ("a", "")):
            with self.assertRaises(RetroLinkError):
                self.engine.mister_add(name, host)
        self.copy.assert_not_called()


if __name__ == "__main__":
    unittest.main()
