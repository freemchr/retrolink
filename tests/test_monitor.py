import base64
import json
import os
import struct
import subprocess
import time
import unittest
import unittest.mock
from unittest import mock

from retrolink import config, discs, monitor, updates, whois
from retrolink.system import RetroLinkError
from tests.test_retrolink import Case

TCP = """  sl  local_address rem_address   st
   0: 00000000:01BD 00000000:0000 0A 0
   1: 3301A8C0:01BD 1E01A8C0:C001 01 0
   2: 3301A8C0:0016 1F01A8C0:C002 01 0
   3: 0100007F:01BD 0100007F:C003 01 0
"""
TCP6 = """  sl  local_address rem_address   st
   0: 0000000000000000FFFF00003301A8C0:0224 0000000000000000FFFF00003701A8C0:C001 01 0
"""


class UpdateTests(Case):
    def answer(self, location):
        connection = mock.Mock()
        connection.getresponse.return_value.getheader.return_value = location
        return mock.patch.object(updates.http.client, "HTTPSConnection", return_value=connection)

    def test_only_a_newer_version_is_announced(self):
        page = "https://github.com/freemchr/retrolink/releases/tag/v"
        for latest, shown in (("0.10.0", "0.10.0"), ("0.9.9", ""), ("0.9.8", "")):
            watcher = updates.Updates(self.system)
            with self.answer(page + latest), mock.patch.object(updates, "__version__", "0.9.9"):
                watcher.check()
                self.assertEqual(watcher.describe()["newer"], shown)

    def test_strange_answers_and_no_internet_are_harmless(self):
        for location in (None, "https://example.com/releases/tag/v9.9.9", "https://github.com/x/releases/tag/v9.9.9<b>"):
            watcher = updates.Updates(self.system)
            with self.answer(location):
                watcher.check()
            self.assertEqual((watcher.describe()["newer"], watcher.failed), ("", True))
        with mock.patch.object(updates, "ask", side_effect=OSError):
            watcher.check()
        self.assertTrue(watcher.failed)

    def test_once_a_day_and_can_be_switched_off(self):
        watcher = updates.Updates(self.system)
        with mock.patch.object(updates, "ask", return_value="0.0.1") as ask:
            self.engine.watch_updates(False)
            watcher.check_if_due()
            ask.assert_not_called()
            self.engine.watch_updates(True)
            watcher.check_if_due()
            watcher.check_if_due()
            ask.assert_called_once()


class MonitorTests(Case):
    def put(self, path, text):
        self.system.write(path, text)

    def setUp(self):
        super().setUp()
        self.put("/proc/net/route", "Iface Destination Gateway Flags RefCnt Use Metric Mask\n"
                                    "eth0 00000000 0101A8C0 0003 0 0 0 00000000\n")
        self.put("/proc/net/arp", "IP HW Flags Address Mask Device\n"
                                  "192.168.1.30 0x1 0x2 aa:bb:cc:00:00:30 * eth0\n")
        self.put("/proc/meminfo", "MemTotal: 2000 kB\nMemFree: 1 kB\nMemAvailable: 1500 kB\n")
        self.put("/proc/uptime", "3600.5 100.0\n")
        self.traffic(1000, 500, "cpu 100 0 0 900 0 0 0 0")
        self.put("/proc/net/tcp", TCP)
        self.put("/proc/net/tcp6", TCP6)
        self.monitor = monitor.Monitor(self.system)

    def traffic(self, received, sent, cpu):
        self.put("/proc/net/dev", f"x\ny\n  eth0: {received} 0 0 0 0 0 0 0 {sent} 0 0 0 0 0 0 0\n")
        self.put("/proc/stat", cpu + "\ncpu0 1\n")

    def test_measurements(self):
        self.monitor.sample(1000)
        self.assertEqual(self.monitor.describe()["history"], [])
        self.traffic(3000, 10500, "cpu 125 0 0 975 0 0 0 0")
        self.monitor.sample(1010)
        found = self.monitor.describe()
        self.assertEqual(found["history"], [[1010, 1000, 200]])
        self.assertEqual((found["cpu"], found["uptime"], found["temperature"]), (25, 3600, None))
        self.assertEqual(found["memory"], {"total": 2048000, "used": 512000})

    def test_devices(self):
        self.put(monitor.DOS_CLIENTS, json.dumps({"02:00:00:00:00:01": [990, 5, 6], "02:00:00:00:00:02": [10, 0, 0],
                                                   "bad": [990, 0, 0]}))
        self.monitor.sample(1000)
        found = {d["key"]: d for d in self.monitor.describe()["devices"]}
        self.assertEqual({k: (d["ip"], d["services"], d["kind"]) for k, d in found.items()}, {
            "aa:bb:cc:00:00:30": ("192.168.1.30", ["samba"], "other"),
            "192.168.1.55": ("192.168.1.55", ["netatalk"], "mac"),
            "02:00:00:00:00:01": ("", ["etherdfs"], "dos")})
        self.monitor.name_device("aa:bb:cc:00:00:30", "MiSTer", "mister")
        self.put("/proc/net/tcp", "")
        self.monitor.sample(1010)
        again = monitor.Monitor(self.system).devices["aa:bb:cc:00:00:30"]
        self.assertEqual((again["name"], again["kind"]), ("MiSTer", "mister"))
        self.assertFalse(next(d for d in self.monitor.describe()["devices"] if d["name"])["online"])
        for bad in (("nope", "x", "mac"), ("192.168.1.55", "a\nb", "mac"), ("192.168.1.55", "x", "toaster")):
            with self.assertRaises(RetroLinkError):
                self.monitor.name_device(*bad)

    def test_untrusted_client_file_cannot_block_or_mislead(self):
        path = self.system.path(monitor.DOS_CLIENTS)
        path.parent.mkdir(parents=True)
        os.mkfifo(path)
        self.assertEqual(self.monitor.dos_clients(0), {})
        path.unlink()
        path.symlink_to("/etc/passwd")
        self.assertEqual(self.monitor.dos_clients(0), {})

    def test_daily_totals(self):
        """Every byte counts once, also when a connection closes, a new one opens or RetroLink restarts."""
        line = "0 0 192.168.1.5:445 192.168.1.30:{} cubic bytes_acked:{} bytes_received:0\n"
        noon = time.mktime((2026, 6, 10, 12, 0, 0, 0, 0, -1))

        def go(now, *connections, on=None):
            self.system.run = lambda *a, **k: (0, "".join(line.format(*c) for c in connections) if a[0] == "ss" else "")
            (on or self.monitor).sample(now)
        go(noon, (1000, 500))                               # open before RetroLink started
        go(noon + 10, (1000, 700))
        go(noon + 20, (1000, 800), (1001, 50))              # +100, and a new one with 50
        go(noon + 30, (1001, 60))                           # the first one closed
        key = "aa:bb:cc:00:00:30"
        self.assertEqual(self.monitor.days, {"2026-06-10": {key: 360}})
        go(noon + 86400, (1001, 100))
        found = self.monitor.daily(noon + 86400)
        self.assertEqual([day[:2] for day in found["days"]], [["2026-06-10", 360], ["2026-06-11", 40]])
        self.assertEqual((found["today"], found["top"][7]), ("2026-06-11", [[key, 400]]))
        self.assertEqual(self.monitor.daily(noon + 20 * 86400)["top"][7], [])
        again = monitor.Monitor(self.system)
        self.assertEqual(again.days, self.monitor.days)
        go(noon + 86410, (1001, 100), on=again)
        go(noon + 86420, (1001, 105), on=again)
        self.assertEqual(again.days["2026-06-11"], {key: 45})
        again.forget_device(key)
        self.assertEqual((again.daily(noon + 86420)["days"][0][1:], again.daily(noon + 86420)["top"][7]), ([360, [], 0], []))
        self.system.write(monitor.USAGE, "[1]")
        self.assertEqual(monitor.Monitor(self.system).days, {})

    def test_daily_totals_of_dos_pcs(self):
        """EtherDFS totals go on for ever, and a PC that was away must not count twice."""
        mac = "aa:bb:cc:00:00:99"
        for now, dos in ((0, 900), (10, 1000), (20, None), (30, 1005), (40, 7)):
            self.monitor.count_day({}, {} if dos is None else {mac: (dos, 0)}, {}, 1781000000 + now)
        self.assertEqual([sum(d.values()) for d in self.monitor.days.values()], [100 + 5 + 7])

    def test_traffic_per_device(self):
        line = "0 0 192.168.1.5:{} {}:49153 cubic bytes_sent:1 bytes_acked:{} bytes_received:7\n"
        def go(sent, now):
            output = line.format(445, "192.168.1.30", sent) + line.format(22, "192.168.1.30", 10 ** 9)
            with unittest.mock.patch.object(self.system, "run", return_value=(0, output)):
                self.monitor.sample(now)
            return next(d for d in self.monitor.describe()["devices"] if d["ip"] == "192.168.1.30")
        go(1000, 1000)
        found = go(51000, 1010)
        self.assertEqual((found["sent"], found["received"], found["rate"]), (51000, 7, 5000))

    def test_space_by_folder(self):
        for path, amount in (("roms/atari/st/a.st", 9000), ("saves/x", 100), ("nas/syno/big", 90000)):
            (self.storage / path).parent.mkdir(parents=True, exist_ok=True)
            (self.storage / path).write_bytes(b"x" * amount)
        (self.storage / "mister").symlink_to("roms")
        found = self.monitor.read_usage()
        self.assertEqual((set(found["folders"]), set(found["platforms"])), ({"roms", "saves"}, {"atari"}))

    def test_file_events(self):
        event = monitor.Monitor.file_event
        self.assertEqual(event("smbd_audit", "::ffff:192.168.1.30|mister|openat|ok|w|games/a|b.st", "/s"),
                         {"action": "written", "file": "games/a|b.st", "share": "mister", "client": "192.168.1.30"})
        self.assertIsNone(event("smbd_audit", "1.2.3.4|mister|openat|ok|r|.", "/s"))
        self.assertEqual(event("vsftpd", '[retro] OK DOWNLOAD: Client "1.2.3.4", "/roms/x", 5 bytes', "/s")["file"], "roms/x")
        self.assertEqual(event("retrolink-dos", "file|aa:bb|r|/s/dos/A.TXT", "/s")["file"], "dos/A.TXT")
        self.assertIsNone(event("vsftpd", "CONNECT", "/s"))

    def test_add_device(self):
        self.monitor.add_device("192.168.1.30", "MiSTer", "mister")
        self.assertIn("aa:bb:cc:00:00:30", self.monitor.devices)
        for bad in (("x", "a", "mac"), ("192.168.1.30", "again", "mac"), ("192.168.1.9", "a", "toaster")):
            with self.assertRaises(RetroLinkError):
                self.monitor.add_device(*bad)
        self.assertEqual(len(self.monitor.devices), 1)

    def test_shares(self):
        self.engine.install("samba")
        self.engine.install("netatalk")
        smb, afp = self.root / "etc/samba/smb.conf", self.root / "etc/netatalk/afp.conf"
        self.assertIn("[retrolink]", smb.read_text())
        self.engine.share_add("Transfer Box", read_only=True)
        for text in (smb.read_text(), afp.read_text()):
            self.assertIn("path = /srv/retrolink/shares/transfer-box", text.split("[Transfer Box]")[1])
            self.assertIn("read only = yes", text.split("[Transfer Box]")[1])
            self.assertNotIn("read only = yes", text.split("[Transfer Box]")[0])
        self.engine.share_change("Transfer Box", True, False, False)
        self.assertNotIn("read only = yes", smb.read_text())
        self.assertNotIn("Transfer Box", afp.read_text())
        self.engine.share_change("retrolink", False, True, True)
        self.assertNotIn("[retrolink]", smb.read_text())
        self.assertIn("read only = yes", afp.read_text().split("[RetroLink]")[1])
        self.assertIn("Transfer Box", smb.read_text())
        for bad in ("transfer box", "global", "mister", "a]\nx", "", "../x", None):
            with self.assertRaises(RetroLinkError):
                self.engine.share_add(bad)
        self.engine.share_remove("Transfer Box")
        self.assertNotIn("Transfer", smb.read_text() + afp.read_text())
        self.assertTrue((self.storage / "shares/transfer-box").exists())

    def test_share_an_existing_folder(self):
        self.engine.install("samba")
        (self.storage / "roms/atari/st").mkdir(parents=True, exist_ok=True)
        (self.storage / "sneaky").symlink_to("/etc")
        self.assertIn("roms/atari/st", self.engine.share_folders())
        self.assertNotIn("sneaky", self.engine.share_folders())
        self.engine.share_add("Atari", "roms/atari/st")
        self.assertIn("path = /srv/retrolink/roms/atari/st\n", (self.root / "etc/samba/smb.conf").read_text())
        for bad in ("../etc", "/etc", "roms/../..", "sneaky", "nope", "nas/x", "nas/../roms", "roms/%U", "a\nb", "roms ", 5):
            with self.assertRaises(RetroLinkError, msg=bad):
                self.engine.share_add("Bad", bad)

    def test_shortcuts(self):
        def really(*command, check=True, **_):
            done = subprocess.run(command, capture_output=True, text=True)
            return done.returncode, done.stdout + done.stderr

        self.engine.as_user = really
        storage = self.root / self.engine.storage().lstrip("/")
        (storage / "roms/pc").mkdir(parents=True, exist_ok=True)
        (storage / "roms/pc/keep.txt").write_text("x")
        self.assertIn("pc", self.engine.browse("roms"))
        self.engine.shortcut_add("roms/pc", "dos", "Games")
        self.assertEqual([(s["path"], s["target"]) for s in self.engine.shortcuts({"nas": {}})], [("dos/Games", "roms/pc")])
        for bad in (("roms/pc", "dos", "Games"), ("../etc", "dos", "x"), ("roms/pc", "roms", "x"), ("roms/pc", "../x", "x"),
                    ("roms/pc", "dos", "../x"), ("roms/none", "dos", "x"), ("", "dos", "x"), ("roms/pc", "nas", "x")):
            with self.assertRaises(RetroLinkError, msg=bad):
                self.engine.shortcut_add(*bad)
        with self.assertRaises(RetroLinkError):
            self.engine.shortcut_remove("roms/pc")
        self.engine.shortcut_remove("dos/Games")
        self.assertTrue((storage / "roms/pc/keep.txt").exists())
        self.assertEqual(self.engine.shortcuts({"nas": {}}), [])

    def test_upload(self):
        def really(*command, check=True, input=None, **_):
            done = subprocess.run(command, capture_output=True, input=input)
            return done.returncode, done.stdout.decode()

        self.engine.as_user = really
        storage = self.root / self.engine.storage().lstrip("/")
        storage.mkdir(parents=True, exist_ok=True)

        def send(path, offset, size, data):
            self.engine.upload(path, offset, size, base64.b64encode(data).decode())

        self.engine.folder_make("games")
        with self.assertRaises(RetroLinkError):
            self.engine.folder_make("games")
        send("games/it's $x.bin", 0, 5, b"abc")
        self.assertEqual(self.engine.files("games")["files"], [])       # not shown until it is complete
        send("games/it's $x.bin", 3, 5, b"de")
        self.assertEqual((storage / "games/it's $x.bin").read_bytes(), b"abcde")
        send("games/empty", 0, 0, b"")
        self.assertEqual(self.engine.files("")["folders"][0], "games")
        self.assertEqual(self.engine.files("games")["files"], [["empty", 0, False], ["it's $x.bin", 5, False]])
        for bad in (("games/empty", 0, 1, b"x"), ("../x", 0, 1, b"x"), ("games/.x", 0, 1, b"x"), ("games/y", 0, 1, b"xx"),
                    ("games/y", 3, 5, b"xx"), ("nowhere/y", 0, 1, b"x"), ("games/y", -1, 5, b"x"), (7, 0, 1, b"x")):
            with self.assertRaises(RetroLinkError, msg=bad):
                send(*bad)
        self.assertEqual((storage / "games/empty").read_bytes(), b"")

    def test_disc_images(self):
        blank = bytearray(65536)
        self.assertIsNone(discs.kind(blank))
        blank[0x8001:0x8006] = b"CD001"
        self.assertEqual(discs.kind(blank), "iso9660")
        self.assertIsNone(discs.kind(b""))
        boot = bytearray(65536)
        boot[11:24] = bytes([0, 2, 2, 1, 0, 2, 112, 0, 0xD0, 2, 0xFD, 5, 0])      # a 360 KB floppy
        self.assertEqual(discs.kind(boot), "vfat")
        self.assertEqual(discs.suggest("Command & Conquer (Disc 1).iso"), "COMMANDC")
        self.assertEqual(discs.suggest("....iso"), "DISC")
        unit = next(iter(discs.files("/srv/x", "retro", "GAME", "/srv/x/100% fun.iso", "iso9660").values()))
        self.assertIn("What=/srv/x/100%% fun.iso\n", unit)
        self.assertIn("ro,loop,nosuid,nodev,noexec", unit)
        for bad in (("../x.iso", "A"), ("roms/x.iso", "a/b"), ("roms/x.txt", "A"), ("roms/none.iso", "A"), (5, "A")):
            with self.assertRaises(RetroLinkError, msg=bad):
                self.engine.disc_mount(*bad)
        with self.assertRaises(RetroLinkError):
            self.engine.disc_eject("NONE")

    def test_quick_setup(self):
        for bad in ([], ["toaster"], "mac", [1]):
            with self.assertRaises(RetroLinkError):
                self.engine.quick_setup(bad, "secret1")
        with self.assertRaises(RetroLinkError):
            self.engine.quick_setup(["mac"], "x")
        self.assertEqual([s["id"] for s in self.engine.overview()["services"] if s["installed"]], [])
        self.engine.quick_setup(["mac", "oldwindows", "mister"], "secret1")
        smb, afp = (self.root / "etc/samba/smb.conf").read_text(), (self.root / "etc/netatalk/afp.conf").read_text()
        self.assertIn("server min protocol = CORE", smb)
        self.assertIn("streams_xattr", smb)
        self.assertIn("[mister]", smb)
        self.assertIn("uams_clrtxt.so", afp)
        self.assertTrue(self.engine.overview()["share_password_set"])
        self.engine.quick_setup(["windows"])        # adding more later needs no new password, and keeps SMB1 on
        self.assertIn("server min protocol = CORE", (self.root / "etc/samba/smb.conf").read_text())

    def test_old_protocols_off(self):
        self.engine.quick_setup(["mac", "oldwindows"], "secret1")
        self.engine.old_protocols_off()
        self.assertNotIn("CORE", (self.root / "etc/samba/smb.conf").read_text())
        self.assertNotIn("uams_clrtxt", (self.root / "etc/netatalk/afp.conf").read_text())

    def test_unticking_uninstalls(self):
        def installed():
            return set(config.load_state(self.system)["services"])
        self.engine.quick_setup(["mister", "oldwindows", "oldweb", "mac"], "secret1")
        self.assertIn("CORE", (self.root / "etc/samba/smb.conf").read_text())
        self.engine.quick_setup([], "", ["mister", "mac"], ["oldwindows", "oldweb"])
        self.assertEqual(installed(), {"samba", "netatalk"})
        self.assertNotIn("CORE", (self.root / "etc/samba/smb.conf").read_text())
        self.engine.quick_setup(["dos"], "", ["mac"], ["mister"])
        self.assertEqual(installed(), {"netatalk", "etherdfs"})
        self.assertNotIn("mister", config.load_state(self.system)["layouts"])
        for bad in (([], "", [], []), ([], "", ["mac"], ["mac"]), (["mac"], "", [], ["mac"]), ([], "", [], ["x"])):
            with self.assertRaises(RetroLinkError, msg=bad):
                self.engine.quick_setup(*bad)

    def test_recognises_computers(self):
        def hello(major, minor, build, flags=0x02000000):
            return b"E" + b"x" * 90 + b"NTLMSSP\0" + struct.pack("<II16xBBHI", 1, flags, major, minor, build, 0)
        for version, name in (((10, 0, 26100), "Windows 11"), ((10, 0, 19045), "Windows 10"), ((6, 1, 7601), "Windows 7"),
                              ((5, 1, 2600), "Windows XP"), ((6, 1, 0), ""), ((9, 9, 9), "")):
            self.assertEqual(whois.windows(hello(*version)), name)
        for junk in (b"", hello(10, 0, 26100)[:-10], hello(10, 0, 26100, 0), hello(10, 0, 26100).replace(b"\x01\0\0\0", b"\x03\0\0\0", 1)):
            self.assertEqual(whois.windows(junk), "")
        line = "+|::ffff:192.168.1.9|old_pc|Win95|NT1|retrolink|connect|ok|retrolink"
        self.assertEqual(whois.samba(line), ("192.168.1.9", "OLD_PC", "Windows 95, 98 or Me"))
        self.assertEqual(whois.samba(line.replace("old_pc", "192.168.1.9"))[1], "")
        self.assertIsNone(whois.samba("192.168.1.9|retrolink|openat|ok|r|a+|b"))
        self.assertEqual([whois.kind(x) for x in ("Windows 95, 98 or Me", "Windows 11", "Windows 7", "")],
                         ["windows", "modern", "modern", ""])
        event = monitor.Monitor.file_event
        self.assertIsNone(event("smbd_audit", line, "/s"))
        self.assertEqual(event("smbd_audit", "+|1.2.3.4|pc|Vista|SMB3_11|mister|openat|ok|w|games/a|b.st", "/s"),
                         event("smbd_audit", "1.2.3.4|mister|openat|ok|w|games/a|b.st", "/s"))
        watch = monitor.Monitor(self.system)
        watch.recognise("192.168.1.9", "Windows 11")
        watch.names["192.168.1.9"] = "DESK"
        device = {"name": "", "kind": "other", "ip": "", "seen": 0, "services": []}
        self.assertTrue(watch.describe_device(device, "192.168.1.9"))
        self.assertEqual((device["system"], device["host"], device["kind"]), ("Windows 11", "DESK", "modern"))
        self.assertFalse(watch.describe_device(device, "192.168.1.9"))
        mine = {**device, "kind": "other", "chosen": True}
        watch.describe_device(mine, "192.168.1.9")
        self.assertEqual(mine["kind"], "other")

    def test_networks_and_guests(self):
        self.engine.install("samba", {"networks": "192.168.1.0/24, fd00::/64", "mac_details": True})
        self.engine.install("netatalk", {"networks": "192.168.1.0/24", "guest": True, "links": True})
        smb, afp = (self.root / "etc/samba/smb.conf").read_text(), (self.root / "etc/netatalk/afp.conf").read_text()
        self.assertIn("hosts allow = 127.0.0.1 ::1 fe80::/10 192.168.1.0/24 fd00::/64\n   hosts deny = ALL", smb)
        self.assertIn("full_audit catia fruit streams_xattr", smb)
        for line in ("uams_guest.so", "rwlist = ", "follow symlinks = yes", "hosts allow = 127.0.0.1"):
            self.assertIn(line, afp)
        for bad in ("192.168.1.5/24", "x", "1.1.1.1\nx = y", 5):
            with self.assertRaises(RetroLinkError):
                self.engine.install("samba", {"networks": bad})
        self.engine.share_add("all", "/")
        self.assertIn("path = ", (self.root / "etc/samba/smb.conf").read_text().split("[all]")[1])

    def test_layout_share_access(self):
        self.engine.install("samba")
        self.engine.set_layout("mister", True)
        self.engine.share_change("mister", True, True, True)
        self.assertIn("read only = yes", (self.root / "etc/samba/smb.conf").read_text().split("[mister]")[1])
        self.assertEqual([s["afp"] for s in self.engine.overview()["shares"] if s["id"] == "mister"], [False])

    def test_missing_information_is_not_invented(self):
        for path in ("net/route", "net/dev", "stat", "meminfo", "uptime", "net/tcp", "net/tcp6", "net/arp"):
            self.system.delete("/proc/" + path)
        self.monitor.sample(1000)
        found = self.monitor.describe()
        self.assertEqual([found[k] for k in ("cpu", "memory", "temperature", "uptime", "network")], [None] * 5)

    def test_activity(self):
        self.engine.install("ftp")
        self.engine.control("ftp", "stop")
        self.assertEqual([a["text"] for a in monitor.activity(self.system)], ["FTP stopped", "FTP installed"])
        self.assertIn(["systemctl", "disable", "vsftpd.service"], [c for c, _ in self.system.commands])
        self.assertEqual(self.engine.statuses(), {"ftp": "running"})


if __name__ == "__main__":
    unittest.main()
