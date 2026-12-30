import contextlib
import io
import json
import subprocess
import os
import unittest
from unittest import mock

from retrolink import cli, config, manage, monitor
from retrolink.system import RetroLinkError
from tests.test_retrolink import Case


class ManageTests(Case):
    def test_url_needs_no_rights(self):
        out = io.StringIO()
        with mock.patch.object(cli, "System", lambda: self.system), mock.patch.object(cli, "ip_address", lambda: "192.0.2.7"), \
                mock.patch.object(cli.setup, "require_root", side_effect=AssertionError), contextlib.redirect_stdout(out), \
                contextlib.redirect_stderr(out):
            self.assertEqual(cli.main(["url"]), 1)
            self.assertIn("isn't set up yet", out.getvalue())
            self.system.write("/etc/systemd/system/retrolink-web.service", "ExecStart=/usr/bin/retrolink web --port 9000\n")
            self.assertEqual((cli.main(["url"]), cli.main([])), (0, 0))
        self.assertEqual(out.getvalue().count("http://192.0.2.7:9000\n"), 2)

    def test_an_update_renews_our_own_units(self):
        self.engine.install("bbs", {"uploads": True})
        path = "/etc/systemd/system/retrolink-bbs.service"
        good = self.system.read(path)
        self.assertIn(b"StateDirectory=retrolink-bbs", good)
        self.system.write(path, "old")
        self.engine.renew_units(("bbs", "gopher"))
        self.assertEqual(self.system.read(path), good)

    def test_backup_and_restore(self):
        self.engine.install("ftp", {"read_only": True})
        self.engine.set_layout("mister", True)
        self.engine.share_add("Box", read_only=True)
        self.engine.share_change("mister", False, False, True)
        watch = monitor.Monitor(self.system)
        watch.add_device("192.168.1.9", "Mac SE", "mac")
        saved = json.loads(json.dumps(manage.backup(self.engine, watch.devices)))
        config.save_state(self.system, {})
        self.system.delete(monitor.DEVICES)
        fresh = monitor.Monitor(self.system)
        manage.restore(self.engine, fresh, saved)
        again = manage.backup(self.engine, fresh.devices)
        self.assertEqual({**again, "made": 0}, {**saved, "made": 0})
        for bad in ([], {}, {"retrolink": 1, "services": []}, None):
            with self.assertRaises(RetroLinkError):
                manage.restore(self.engine, fresh, bad)
        with self.assertRaisesRegex(RetroLinkError, "except for: ../x"):
            manage.restore(self.engine, fresh, {"retrolink": "1", "services": {"../x": {}, "ftp": {}}})

    def test_a_folder_for_one_machine(self):
        self.engine.install("samba", {})
        self.engine.install("netatalk", {})
        deep = self.storage / "nas/box/Good, Old [Games]"
        deep.mkdir(parents=True)
        (self.storage / "way").symlink_to(self.storage / "nas/box")
        real = self.engine.as_user

        def as_user(*command, **options):
            if command[0] == "timeout" and command[2] == "realpath":
                path = os.path.realpath(command[-1])
                return (0, path) if os.path.exists(path) else (1, "")
            if command[0] in ("ln", "unlink", "rmdir"):
                subprocess.run(command, check=command[0] != "rmdir", stderr=subprocess.DEVNULL)
            return (0, "") if command[0] in ("ln", "unlink", "rmdir") or "test" in command else real(*command, **options)
        with mock.patch.object(self.engine, "as_user", side_effect=as_user):
            self.engine.machine_folder("gamecube", ["way/Good, Old [Games]"], True)
            self.engine.machine_folder("mac", ["nas/box"])
            smb = (self.root / "etc/samba/smb.conf").read_text()
            self.assertIn("[gamecube]\n", smb)
            self.assertIn("nas/box/Good, Old [Games]\n", smb)
            self.assertNotIn("[mac]", smb)
            self.assertIn("[mac]\n", (self.root / "etc/netatalk/afp.conf").read_text())
            self.engine.machine_folder("dos", ["way"])
            self.assertEqual(os.readlink(self.storage / "dos/GAMES"), str(self.storage / "nas/box"))
            for bad in ("../x", "nothere", "nas/box/../../.."):
                with self.assertRaises(RetroLinkError):
                    self.engine.machine_folder("xbox", [bad])
            with self.assertRaises(RetroLinkError):
                self.engine.machine_folder("mister", ["way"])
            (self.storage / "local/box").mkdir(parents=True)
            self.engine.machine_folder("amiga", ["local/box", "nas/box", "way"], True)      # 'way' is nas/box again
            both = self.storage / "shares/amiga"
            self.assertEqual(sorted(os.listdir(both)), ["box", "box (box)"])
            self.assertIn("/shares/amiga\n", (self.root / "etc/samba/smb.conf").read_text())
            (both / "mine.txt").write_text("kept")
            self.engine.machine_folder("amiga")
            self.assertEqual(os.listdir(both), ["mine.txt"])
            self.engine.machine_folder("dos", ["nas/box", "local/box"])
            self.assertEqual(len(os.listdir(self.storage / "dos/GAMES")), 2)
            with self.assertRaises(RetroLinkError):
                self.engine.machine_folder("dos", ["dos"])
            saved = manage.backup(self.engine, {})
            self.assertEqual((saved["shares"], sorted(saved["machine_folders"])), ({}, ["dos", "gamecube", "mac"]))
            self.engine.share_remove("mac")
            self.engine.machine_folder("dos")
            self.engine.take_away([], ["gamecube"])
            state = config.load_state(self.system)
            self.assertEqual((state["machine_folders"], state["shares"]), ({}, {}))
            self.assertTrue(deep.is_dir() and not (self.storage / "dos/GAMES").is_symlink())
            self.engine.install("samba", {})
            self.engine.share_add("Xbox", "", True, False)
            with self.assertRaisesRegex(RetroLinkError, "already"):
                self.engine.machine_folder("xbox", ["way"])

    def test_drives_and_misters_come_back(self):
        drive = {"uuid": "1234-ABCD", "fstype": "exfat", "model": "Stick", "writable": True, "unit": "x", "files": []}
        state = config.load_state(self.system)
        state["drives"], state["update_check"] = {"games2": drive, "gone": {**drive, "uuid": "FFFF-0000"}}, False
        config.save_state(self.system, state)
        self.engine.mister_add("arcade", "192.0.2.7", now=False)
        self.engine.mister_add("lounge", "192.0.2.8", "root", "my-secret", now=False)
        saved = json.loads(json.dumps(manage.backup(self.engine, {})))
        self.assertNotIn("my-secret", json.dumps(saved))
        for path in ("mister-arcade", "mister-lounge"):
            self.system.delete(f"/etc/retrolink/{path}")
        config.save_state(self.system, {})
        free = [{"device": "sdb", "uuid": "", "state": "empty"}, {"device": "sdc1", "uuid": "1234-ABCD", "state": "ready"}]
        with mock.patch.object(self.engine, "drives_free", return_value=free), \
                mock.patch.object(self.engine, "drive_add") as add, mock.patch.object(self.engine, "mister_copy") as copy:
            left = manage.restore(self.engine, monitor.Monitor(self.system), saved)
            add.assert_called_once_with("sdc1", "games2", True)     # never prepared, so never formatted
            copy.assert_not_called()                                # the MiSTer may be off
        self.assertEqual(left, ["lounge", "gone"])
        state = config.load_state(self.system)
        self.assertEqual((list(state["misters"]), state["misters"]["arcade"]["last"], state["update_check"]), (["arcade"], 0, False))
        with mock.patch.object(self.engine, "mister_copy", return_value={"new": True, "files": 1, "copied": 1, "folder": "x"}) as copy:
            self.engine.mister_backup(due=True)
            copy.assert_called_once()

    def test_backup_holds_no_passwords(self):
        self.engine.set_web_password("correct horse")
        self.assertNotIn("scrypt", json.dumps(manage.backup(self.engine, {})))
        self.assertNotIn(config.load_state(self.system)["web_password"], json.dumps(manage.backup(self.engine, {})))

    def test_system_settings_are_checked(self):
        for name, zone, port in (("a b", "UTC", 8480), ("-x", "UTC", 8480), ("x" * 16, "UTC", 8480),
                                 ("ok", "../etc", 8480), ("ok", "UTC", 80), ("ok", "UTC", "8480")):
            with self.assertRaises(RetroLinkError):
                manage.save(self.engine, name, zone, port)
        self.assertEqual(self.system.commands, [])
        self.engine.install("samba")
        self.system.write("/etc/hosts", "127.0.0.1\tlocalhost\n127.0.1.1\told\n")
        manage.save(self.engine, "NewName", "Australia/Sydney", 8480)
        commands = [c for c, _ in self.system.commands]
        self.assertIn(["hostnamectl", "set-hostname", "NewName"], commands)
        self.assertIn(["timedatectl", "set-timezone", "Australia/Sydney"], commands)
        self.assertIn("127.0.1.1\tNewName\n", (self.root / "etc/hosts").read_text())

    def test_logs_can_be_cleared_and_shown_again(self):
        self.engine.record("Something happened")
        self.assertEqual(len(manage.log_entries(self.engine, 24)), 1)
        self.engine.clear_logs(True)
        self.assertEqual(manage.log_entries(self.engine, 24), [])
        self.assertTrue(self.engine.overview()["logs_cleared"])
        self.engine.clear_logs(False)
        self.assertEqual(len(manage.log_entries(self.engine, 24)), 1)

    def test_reasons_for_stopped_services(self):
        self.engine.install("samba")
        self.assertEqual(self.engine.why_stopped(), {})
        real = self.system.run
        for status, enabled, reason in (("inactive", "disabled", "Installed, switched off"),
                                        ("inactive", "enabled", "Installed, but stopped by itself"),
                                        ("failed", "enabled", "Stopped working: no room")):
            def run(*command, status=status, enabled=enabled, **kwargs):
                if command[:2] == ("systemctl", "is-enabled"):
                    return 1, enabled
                return (0, "no room") if command[0] == "journalctl" else real(*command, **kwargs)
            with mock.patch.object(self.system, "run", run), mock.patch.object(
                    self.system, "unit_states", lambda units, status=status: dict.fromkeys(units, status)):
                self.assertEqual(self.engine.why_stopped(), {"samba": reason})

    def test_log_entries(self):
        self.engine.install("samba")
        lines = [{"MESSAGE": "bad thing", "PRIORITY": "3", "_SYSTEMD_UNIT": "smbd.service"},
                 {"MESSAGE": "a|b|openat|ok|r|x", "PRIORITY": "6", "SYSLOG_IDENTIFIER": "smbd_audit"},
                 {"MESSAGE": "[2026/12/30 02:10:33.5, 0] source3/x.c:1(y)", "PRIORITY": "3", "_SYSTEMD_UNIT": "smbd.service"},
                 {"MESSAGE": [1, 2], "PRIORITY": "6"}]
        output = "\n".join(json.dumps({**line, "__REALTIME_TIMESTAMP": "5000000"}) for line in lines) + "\nnot json"
        with mock.patch.object(self.system, "run", return_value=(0, output)):
            found = manage.log_entries(self.engine, 24)
        self.assertEqual([(e["level"], e["source"], e["text"]) for e in found],
                         [("info", "Activity", "Samba installed"), ("error", "Samba", "bad thing")])
        with self.assertRaises(RetroLinkError):
            manage.log_entries(self.engine, "24")


if __name__ == "__main__":
    unittest.main()
