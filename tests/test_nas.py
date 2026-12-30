import os
import struct
import unittest
from unittest import mock

from retrolink import nas
from retrolink.system import RetroLinkError
from tests.test_retrolink import Case


class NasTests(Case):
    def setUp(self):
        super().setUp()
        self.nas = self.storage / "nas/synology"
        for path in ("Games/SNES/a.sfc", "Games/Atari ST/b.st", "Games/Old Macs/c.dsk", "Games/MSDOS/d.zip",
                     "Games/Misc/1.gba", "Games/Misc/2.gba", "Games/Misc/3.gba", "Photos/x.jpg",
                     "@eaDir/SNES/no.sfc", "#recycle/NES/no.nes", "MEGA65/e.d81"):
            file = self.nas / path
            file.parent.mkdir(parents=True, exist_ok=True)
            file.write_text(path)

    def add(self, **changes):
        self.engine.nas_add(**{"name": "synology", "host": "192.0.2.5", "share": "My Games", "user": "me",
                               "password": "p,w%d=x", **changes})

    def test_names_point_at_real_systems(self):
        known = nas.systems()
        for table in (nas.ALIASES, nas.TYPES):
            self.assertEqual([s for s in table if s not in known], [])
        for name, system in (("SNES", "nintendo/superfamicom"), ("Sega - Mega Drive - Genesis", "sega/megadrive"),
                             ("Macintosh", "apple/macintosh"), ("mega65", "commodore/mega65"),
                             ("AtariST", "atari/st"), ("psx", "sony/playstation1")):
            self.assertEqual(nas.names()[nas.plain(name)], system)

    def test_scan_recognises_folders(self):
        found = {f["folder"]: f["system"] for f in nas.scan(self.nas, "My Games")}
        self.assertEqual(found, {
            "Games/SNES": "nintendo/superfamicom", "Games/Atari ST": "atari/st", "Games/Old Macs": "apple/macintosh",
            "Games/MSDOS": "microsoft/dos", "Games/Misc": "nintendo/gameboyadvance", "Photos": "",
            "MEGA65": "commodore/mega65"})

    def test_whole_life(self):
        self.add()
        rom = self.storage / "roms/nintendo/superfamicom/synology"
        self.assertEqual((rom / "a.sfc").read_text(), "Games/SNES/a.sfc")
        self.assertEqual((self.storage / "dos/synology/d.zip").read_text(), "Games/MSDOS/d.zip")
        units = {p.name: p.read_text() for p in (self.root / "etc/systemd/system").iterdir()}
        mount = units["srv-retrolink-nas-synology.mount"]
        self.assertIn("What=//192.0.2.5/My Games\nWhere=/srv/retrolink/nas/synology\n", mount)
        self.assertIn("Options=ro,", mount)
        secret = self.root / "etc/retrolink/nas-synology"
        self.assertEqual(secret.stat().st_mode & 0o777, 0o600)
        everything = str(self.system.commands) + str(self.engine.overview()) + mount \
            + (self.root / "var/lib/retrolink/state.json").read_text()
        self.assertNotIn("p,w%d=x", everything)

        self.engine.nas_assign("synology", "Games/SNES", "")
        self.assertFalse(os.path.lexists(rom))
        self.engine.nas_assign("synology", "Photos", "sega/megadrive")
        self.engine.nas_refresh("synology")
        self.assertFalse(os.path.lexists(rom))
        self.assertTrue((self.storage / "roms/sega/megadrive/synology/x.jpg").exists())
        with self.assertRaises(RetroLinkError):
            self.engine.nas_assign("synology", "Photos", "../../etc")

        self.engine.nas_remove("synology")
        self.assertEqual([p for p in (self.storage / "roms").rglob("*") if p.is_symlink()], [])
        self.assertFalse(secret.exists())
        self.assertTrue((self.nas / "Games/SNES/a.sfc").exists())
        self.assertEqual(self.engine.overview()["nas"], [])

    def test_two_folders_for_one_system_and_local_files(self):
        local = self.storage / "roms/nintendo/superfamicom/synology"
        local.mkdir(parents=True)
        (local / "mine.sfc").write_text("local")
        self.add()
        self.assertEqual((local / "mine.sfc").read_text(), "local")
        self.assertTrue((local.parent / "synolog2").is_symlink())
        self.engine.nas_remove("synology")
        self.assertEqual(sorted(p.name for p in local.parent.iterdir()), ["synology"])

    def test_links_people_made_are_kept(self):
        mine = self.storage / "dos/DOSGAMES"
        mine.parent.mkdir(parents=True)
        mine.symlink_to(self.nas / "Games/MSDOS")
        self.add()
        self.engine.nas_refresh("synology")
        self.assertTrue((mine / "d.zip").exists())
        self.engine.nas_remove("synology")
        self.assertTrue(mine.is_symlink())
        self.assertFalse(os.path.lexists(self.storage / "dos/synology"))

    def test_access_can_change_later(self):
        self.add()
        unit = self.root / "etc/systemd/system/srv-retrolink-nas-synology.mount"
        for writable, option in ((True, "Options=rw,"), (False, "Options=ro,")):
            with mock.patch.object(self.system, "unit_state", return_value="inactive"):
                self.engine.nas_change("synology", writable)
            self.assertIn(option, unit.read_text())
            self.assertIs(self.engine.overview()["nas"][0]["writable"], writable)
        with self.assertRaises(RetroLinkError):
            self.engine.nas_change("other", True)
        before = unit.read_text()
        with self.assertRaisesRegex(RetroLinkError, "using the NAS"):     # still connected
            self.engine.nas_change("synology", True)
        self.assertEqual(unit.read_text(), before)

    def test_share_login_can_be_renamed(self):
        self.engine.install("samba")
        self.add()
        self.engine.set_share_login("newname", "secret12")
        smb = (self.root / "etc/samba/smb.conf").read_text()
        self.assertIn("valid users = newname", smb)
        self.assertIn("veto files = /@eaDir/#recycle/", smb)
        self.assertIn("uid=newname", (self.root / "etc/systemd/system/srv-retrolink-nas-synology.mount").read_text())
        self.assertEqual(self.engine.overview()["user"], "newname")
        self.assertNotIn("secret12", str([command for command, _ in self.system.commands]))
        for bad in ("root", "Has Space", "nobody", None):
            with self.assertRaises(RetroLinkError):
                self.engine.set_share_login(bad, "secret12")

    def test_failed_rename_puts_everything_back(self):
        self.engine.install("samba")
        before = (self.root / "etc/samba/smb.conf").read_text()
        user = self.engine.overview()["user"]
        with mock.patch.object(self.engine, "store_share_password", side_effect=RetroLinkError("no")), \
                self.assertRaises(RetroLinkError):
            self.engine.set_share_login("newname", "secret12")
        self.assertEqual((self.root / "etc/samba/smb.conf").read_text(), before)
        self.assertEqual(self.engine.overview()["user"], user)

    def test_bad_input_is_refused(self):
        for bad in ({"name": "../x"}, {"name": "Toolongname"}, {"host": "a b"}, {"host": "x/y"}, {"host": "-x"},
                    {"share": "a/b"}, {"share": "a\nOptions=exec"}, {"password": "a\nb"}, {"user": ""}, {"name": 5}):
            with self.assertRaises(RetroLinkError, msg=str(bad)):
                self.add(**bad)
        self.assertFalse((self.root / "etc/systemd/system").exists())

    def test_failure_leaves_nothing(self):
        self.system.unit_state = lambda unit: "failed"
        with self.assertRaises(RetroLinkError):
            self.add()
        self.assertFalse((self.root / "etc/retrolink/nas-synology").exists())
        self.assertEqual(list((self.root / "etc/systemd/system").iterdir()), [])

    def test_unit_names(self):
        self.assertEqual(nas.unit_name("/srv/my-games/nas/a"), "srv-my\\x2dgames-nas-a")

    def test_network_answers(self):
        question = b"\4_smb\4_tcp\5local\0"
        answer = struct.pack(">6H", 0, 0x8400, 1, 1, 0, 0) + question + struct.pack(">HH", 12, 1) \
            + b"\xc0\x0c" + struct.pack(">HHIH", 12, 1, 10, 11) + b"\x08DiskNas1\xc0\x0c"
        self.assertEqual(nas.parse(answer), ["DiskNas1"])
        loop = struct.pack(">6H", 0, 0, 1, 0, 0, 0) + b"\xc0\x0c"
        for bad in (b"", answer[:-6], loop, os.urandom(50)):
            self.assertEqual(nas.parse(bad), [])


if __name__ == "__main__":
    unittest.main()
