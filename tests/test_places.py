import errno
import os
import types
from unittest import mock

from retrolink import config, monitor, places, romcheck
from retrolink.system import RetroLinkError
from tests.test_retrolink import Case


class PlaceTests(Case):
    """The system here has no systemd, so a moved folder is on the drive and its own place is empty."""

    def setUp(self):
        super().setUp()
        self.drive = self.storage / "drives/games2"
        self.drive.mkdir(parents=True)
        state = config.load_state(self.system)
        state["drives"] = {"games2": {"uuid": "1", "fstype": "ext4", "model": "M", "writable": True, "unit": "drive-unit", "files": []},
                           "usb": {"uuid": "2", "fstype": "exfat", "model": "M", "writable": True, "unit": "usb-unit", "files": []}}
        config.save_state(self.system, state)
        for path in ("roms/sega/a.bin", "saves/a.sav", "dos/x.exe"):
            (self.storage / path).parent.mkdir(parents=True, exist_ok=True)
            (self.storage / path).write_text(path)
        (self.storage / "roms/link").symlink_to("/srv/retrolink/nas/x")
        self.real, self.fail = self.system.run, None

        def run(*command, **kwargs):
            if self.fail and self.fail(command):
                raise RetroLinkError("no")
            if command[0] in ("cp", "diff"):
                return type(self.system).__mro__[1].run(self.system, *command, **kwargs)
            return self.real(*command, **kwargs)

        def mounted(folder):        # as the last command left it
            unit = f"srv-retrolink-{folder.name}.mount"
            asked = [c for c, _ in self.system.commands if c[0] == "systemctl" and c[-1] == unit and
                     (c[1] in ("start", "stop") or "--now" in c)]
            return bool(asked) and (asked[-1][1] == "start" or asked[-1][1] == "enable")
        for patch in (mock.patch.object(places, "mounted", mounted),
                      mock.patch.object(self.system, "run", run),
                      mock.patch.object(self.system, "unit_state", return_value="active")):
            patch.start()
            self.addCleanup(patch.stop)
        self.addCleanup(lambda: [os.chmod(p, 0o755) for p in self.storage.iterdir() if p.is_dir() and not p.is_symlink()])

    def tree(self):
        return {str(p.relative_to(self.storage)): p.read_text() for p in self.storage.rglob("*") if p.is_file()}

    def test_games_go_to_a_drive_and_come_back(self):
        before = self.tree()
        self.engine.folder_move(True, "games2")
        self.assertEqual((self.drive / "RetroLink/roms/sega/a.bin").read_text(), "roms/sega/a.bin")
        self.assertEqual(os.readlink(self.drive / "RetroLink/roms/link"), "/srv/retrolink/nas/x")
        self.assertEqual(list((self.storage / "roms").iterdir()), [])
        self.assertEqual((self.storage / "roms").stat().st_mode & 0o222, 0)     # closed while the drive is away
        text = (self.root / "etc/systemd/system/srv-retrolink-roms.mount").read_text()
        for line in ("What=/srv/retrolink/drives/games2/RetroLink/roms", "Where=/srv/retrolink/roms", "BindsTo=drive-unit.mount",
                     "WantedBy=drive-unit.mount"):
            self.assertIn(line + "\n", text)
        self.assertEqual(config.load_state(self.system)["places"], {"roms": "games2"})
        with self.assertRaisesRegex(RetroLinkError, "Move them back first"):
            self.engine.drive_remove("games2")
        with self.assertRaisesRegex(RetroLinkError, "there already"):
            self.engine.folder_move(True, "games2")
        # Stand in for the mount, then go back
        (self.storage / "roms").rmdir()
        os.rename(self.drive / "RetroLink/roms", self.storage / "roms")
        self.engine.folder_move(True, "")
        self.assertEqual(self.tree(), before)
        self.assertEqual(config.load_state(self.system)["places"], {})
        self.assertFalse((self.root / "etc/systemd/system/srv-retrolink-roms.mount").exists())

    def test_everything_else_moves_but_connections_stay(self):
        (self.storage / "nas/x").mkdir(parents=True)
        self.engine.folder_move(False, "games2")
        self.assertEqual(config.load_state(self.system)["places"], {"dos": "games2", "saves": "games2"})
        self.assertTrue((self.storage / "nas/x").is_dir())
        self.assertTrue((self.storage / "roms/sega/a.bin").exists())

    def test_any_failure_puts_everything_back(self):
        before = self.tree()
        for name, fail in (("copying", lambda c: c[0] == "cp"), ("starting", lambda c: c[:2] == ("systemctl", "enable")),
                           ("last", lambda c: c[:2] == ("systemctl", "start") and "roms" in c[-1])):
            with self.subTest(name):
                self.fail = fail
                with self.assertRaises(RetroLinkError):
                    self.engine.folder_move(True, "games2")
                self.fail = None
                self.assertEqual(self.tree(), before)
                self.assertEqual(config.load_state(self.system)["places"], {})
                self.assertFalse((self.root / "etc/systemd/system/srv-retrolink-roms.mount").exists())

    def test_a_bad_copy_is_never_used(self):
        before = self.tree()
        with mock.patch.object(type(self.system).__mro__[1], "run", lambda s, *c, **k: (1, "Files differ") if c[0] == "diff" else (0, "")), \
                self.assertRaisesRegex(RetroLinkError, "isn't the same"):
            self.engine.folder_move(True, "games2")
        self.assertEqual(self.tree(), before)

    def test_a_file_that_changes_during_the_copy_is_copied_again(self):
        original, first = places.copy, []

        def slow(system, source, target):
            original(system, source, target)
            if not first:
                first.append(1)
                (self.storage / "roms/sega/new.bin").write_text("late")
        with mock.patch.object(places, "copy", slow):
            self.engine.folder_move(True, "games2")
        self.assertEqual((self.drive / "RetroLink/roms/sega/new.bin").read_text(), "late")

    def test_refuses_what_is_not_safe(self):
        for drive, why in (("usb", "Linux format"), ("nothing", "no drive"), (None, "no drive"), ("../x", "no drive")):
            with self.assertRaisesRegex(RetroLinkError, why):
                self.engine.folder_move(True, drive)
        with mock.patch("retrolink.engine.shutil.disk_usage", return_value=types.SimpleNamespace(free=1000)), \
                self.assertRaisesRegex(RetroLinkError, "enough room"):
            self.engine.folder_move(True, "games2")
        aside = self.storage / ".retrolink-old-roms"
        aside.mkdir()
        (aside / "only").write_text("original")
        with self.assertRaisesRegex(RetroLinkError, "cut off"):
            self.engine.folder_move(True, "games2")
        self.assertEqual((aside / "only").read_text(), "original")
        (self.drive / "RetroLink/roms").mkdir(parents=True)
        with self.assertRaisesRegex(RetroLinkError, "already has a folder"):
            self.engine.folder_move(True, "games2")

    def test_sorting_games_works_across_drives(self):
        source, target = self.storage / "roms/sega/a.bin", self.storage / "dos/a.bin"
        link = os.link

        def across(a, b):
            if str(a) == str(source):
                raise OSError(errno.EXDEV, "other drive")
            link(a, b)
        with mock.patch.object(romcheck.os, "link", across):
            romcheck.move(str(source), str(target))
        self.assertEqual((source.exists(), target.read_text(), sorted(p.name for p in target.parent.iterdir())),
                         (False, "roms/sega/a.bin", ["a.bin", "x.exe"]))

    def test_moved_folders_do_not_count_as_space_on_this_server(self):
        state = config.load_state(self.system)
        state["places"] = {"roms": "games2"}
        config.save_state(self.system, state)
        (self.storage / "roms/sega/a.bin").write_bytes(b"x" * 9000)
        used = monitor.Monitor(self.system).read_usage()
        self.assertNotIn("roms", used["folders"])
        self.assertIn("sega", used["platforms"])
