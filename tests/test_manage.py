import json
import unittest
from unittest import mock

from retrolink import config, manage, monitor
from retrolink.system import RetroLinkError
from tests.test_retrolink import Case


class ManageTests(Case):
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
