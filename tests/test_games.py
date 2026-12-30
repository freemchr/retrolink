import hashlib
import json
import subprocess
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path

from retrolink import dosdisk, webfiles

ROOT = Path(__file__).parent.parent


class GamesTests(unittest.TestCase):
    def setUp(self):
        temp = tempfile.TemporaryDirectory()
        self.addCleanup(temp.cleanup)
        self.root = Path(temp.name)
        self.storage, self.lists = self.root / "storage", self.root / "lists"
        for folder in ("import/sub", "roms/nintendo/snes", "roms/sega/megadrive"):
            (self.storage / folder).mkdir(parents=True)
        self.lists.mkdir()

        def line(content, path):
            return f"{hashlib.sha256(content).hexdigest()}\t{path}\t-\t-\t-\n"
        (self.lists / "Snes.txt").write_text(line(b"mario", "S/1 US/Mario (USA).sfc") + line(b"mario", "S/9 Best/Other.sfc")
                                             + line(b"zelda", "S/1 US/Zelda (USA).sfc") + line(b"", "S/@Place Here"))
        (self.lists / "Mega.txt").write_text(line(b"sonic", "M/1 US/Sonic (USA).md") + line(b"evil", "M/../..\\x.md"))
        (self.lists / "index.json").write_text(json.dumps({"lists": [
            {"name": "Snes", "folders": ["nintendo/snes"]}, {"name": "Mega", "folders": ["sega/megadrive", "sega/genesis"]}]}))

    def run_it(self, *arguments):
        done = subprocess.run([sys.executable, "-m", "retrolink.romcheck", arguments[0], self.storage, self.lists, *arguments[1:]],
                              cwd=ROOT, capture_output=True, text=True, check=True)
        return json.loads(done.stdout)

    def put(self, path, content):
        (self.storage / path).write_bytes(content)

    def packed(self, path, **files):
        with zipfile.ZipFile(self.storage / path, "w") as archive:
            for name, content in files.items():
                archive.writestr(f"{name}.bin", content)

    def test_sorts_new_games(self):
        self.put("import/sub/a.smc", b"mario")
        self.packed("import/b.zip", x=b"sonic")
        self.packed("import/two.zip", x=b"sonic", y=b"mario")
        self.put("import/c.sfc", b"zelda")
        self.put("import/mine.txt", b"notes")
        self.put("import/evil.md", b"evil")
        self.put("import/empty.bin", b"")
        self.put("roms/nintendo/snes/Zelda (USA).sfc", b"my own version")
        report = self.run_it("import")
        self.assertEqual((self.storage / "roms/nintendo/snes/Mario (USA).sfc").read_bytes(), b"mario")
        self.assertTrue((self.storage / "roms/sega/megadrive/Sonic (USA).zip").is_file())
        self.assertEqual((self.storage / "roms/nintendo/snes/Zelda (USA).sfc").read_bytes(), b"my own version")
        self.assertEqual((report["moved_count"], report["already"]), (2, ["c.sfc"]))
        self.assertEqual(sorted(report["unknown"]), ["empty.bin", "evil.md", "mine.txt", "two.zip"])
        self.assertTrue((self.storage / "import/c.sfc").exists())
        self.assertFalse((self.storage / "import/sub").exists())
        self.assertTrue((self.storage / "import").is_dir())

    def test_checks_and_renames(self):
        self.put("roms/nintendo/snes/Mario (USA).sfc", b"mario")
        self.put("roms/nintendo/snes/zel.sfc", b"zelda")
        self.put("roms/nintendo/snes/hack.sfc", b"hack")
        self.put("roms/nintendo/snes/save.srm", b"save")
        (self.storage / "roms/nintendo/snes/loop").symlink_to("..")
        (self.storage / "roms/nintendo/snes/out").symlink_to("/etc")
        found = self.run_it("check")["nintendo/snes"]
        self.assertEqual((found["good"], found["misnamed"], found["unknown"]),
                         (1, [["zel.sfc", "Zelda (USA).sfc"]], ["hack.sfc"]))
        self.assertTrue((self.storage / "roms/nintendo/snes/zel.sfc").exists())      # looking changes nothing
        self.assertEqual(self.run_it("rename", "nintendo/snes")["nintendo/snes"]["renamed"], 1)
        self.assertEqual((self.storage / "roms/nintendo/snes/Zelda (USA).sfc").read_bytes(), b"zelda")

    def test_sidecartridge(self):
        carts, floppies = self.storage / webfiles.CARTS, self.storage / webfiles.FLOPPIES
        (floppies / "Menu").mkdir(parents=True)
        carts.mkdir(parents=True)
        (carts / 'Buggy "B" Boy.img').write_bytes(b"x" * 131072)
        (carts / "Huge.img").write_bytes(b"x" * 200000)
        (carts / "readme.txt").write_text("x")
        (floppies / "Menu/A; 001.ST").write_bytes(b"disk")
        server = webfiles.Server(("127.0.0.1", 0), self.storage)
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

        def get(path):
            with urllib.request.urlopen(f"http://127.0.0.1:{server.server_port}/sidecart/{path}", timeout=5) as answer:
                return answer.read()
        self.assertEqual(get("roms.csv").decode(), '"URL","Name","Description","Tags","Size (KB)"\n'
                         '"carts/Buggy%20%22B%22%20Boy.img","Buggy ""B"" Boy","","","128"\n')
        self.assertEqual(json.loads(get("roms.json"))[0]["size_kb"], 128)
        self.assertEqual(len(get("carts/Buggy%20%22B%22%20Boy.img")), 131072)
        row = '"A, 001";"0";"";"";"RetroLink";"floppies/Menu/A%3B%20001.ST"\n'
        self.assertEqual((get("db/a.csv").decode(), get("db/_.csv").decode(), get("db/b.csv")), (row, row, b""))
        self.assertEqual(get("floppies/Menu/A%3B%20001.ST"), b"disk")
        for bad in ("", "carts", "x.csv", "db/ab.csv", "carts/../../../import", "carts/..%2f..%2f..%2f..%2f..%2flists/Snes.txt"):
            with self.assertRaises(urllib.error.HTTPError):
                get(bad)

    def test_pinned_lists(self):
        lists = json.loads((ROOT / "retrolink/data/romlists.json").read_text())["lists"]
        self.assertTrue(all(len(entry["sha256"]) == 64 and entry["folders"] for entry in lists))

    def test_floppy_batch_file(self):
        self.assertIn("C:\\RETROLNK\\ETHFLOP I %1", dosdisk.FLOPPY)
        self.assertTrue(dosdisk.FLOPPY.startswith("@echo off\n"))


if __name__ == "__main__":
    unittest.main()
