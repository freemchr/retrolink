import io
import json
import os
import shutil
import stat
import tempfile
import threading
import time
import unittest
import urllib.error
import urllib.request
import zipfile
from pathlib import Path
from unittest import mock

from retrolink import auth, config, daemon, fetch, layouts, web
from retrolink.engine import Engine
from retrolink.services import SERVICES
from retrolink.services.base import Context, Service
from retrolink.system import RetroLinkError, System

USER = __import__("pwd").getpwuid(os.getuid()).pw_name


class FakeSystem(System):
    """Real files under a temporary root, recorded commands."""

    def __init__(self, root):
        super().__init__(root, log=lambda line: None)
        self.commands, self.fail = [], None

    def run(self, *command, input=None, check=True, quiet=False, **kwargs):
        command = [str(part) for part in command]
        if "retrolink.layouts" in command or "retrolink.nas" in command:
            return super().run(*command, input=input, check=check, quiet=quiet, **kwargs)
        if command[0] == "mkdir":
            return super().run(*command, check=check, quiet=quiet)
        self.commands.append((command, input))
        if self.fail and self.fail in command:
            raise RetroLinkError("broken on purpose")
        if command[:2] == ["systemctl", "is-active"]:
            return 0, "\n".join("active" for _ in command[2:])
        return 0, "install ok installed" if command[0] == "dpkg-query" else "active"

    def has_systemd(self):
        return True

    def has(self, command):
        return True


class Case(unittest.TestCase):
    def setUp(self):
        self.root = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.root)
        self.system = FakeSystem(self.root)
        self.engine = Engine(self.system)
        config.save_config(self.system, {"storage": "/srv/retrolink", "user": USER, "web_port": 8480})
        self.storage = self.root / "srv/retrolink"
        self.storage.mkdir(parents=True)
        patcher = mock.patch("retrolink.engine.time.sleep")
        patcher.start()
        self.addCleanup(patcher.stop)


class LayoutTests(Case):
    def test_game_is_visible_through_every_layout(self):
        for name in ("mister", "batocera"):
            self.engine.set_layout(name, True)
        (self.storage / "roms/nintendo/gameboy/tetris.gb").write_text("rom")
        self.assertEqual((self.storage / "mister/games/GAMEBOY/tetris.gb").read_text(), "rom")
        self.assertEqual((self.storage / "batocera/ROMS/gb/tetris.gb").read_text(), "rom")

    def test_every_layout_builds_twice_and_stays_inside_storage(self):
        for layout in layouts.LAYOUTS.values():
            for _ in range(2):
                layouts.build(self.storage, layout, log=lambda line: None)
            links = [p for p in (self.storage / layout.id).rglob("*") if p.is_symlink()]
            self.assertTrue(links, layout.id)
            for link in links:
                self.assertFalse(os.path.isabs(os.readlink(link)))
                self.assertTrue(link.resolve().is_relative_to(self.storage.resolve()))
                self.assertTrue(link.is_dir(), link)

    def test_names_are_unique_when_case_is_ignored(self):
        for layout in layouts.LAYOUTS.values():
            names = [link.lower() for link, _ in layouts.plan(layout)]
            self.assertEqual(len(names), len(set(names)))

    def test_real_files_are_never_replaced_or_removed(self):
        mine = self.storage / "mister/games/SNES"
        mine.mkdir(parents=True)
        (mine / "game.sfc").write_text("mine")
        self.engine.set_layout("mister", True)
        self.engine.set_layout("mister", False)
        self.assertEqual((mine / "game.sfc").read_text(), "mine")
        self.assertFalse((self.storage / "mister/saves").exists())


class EngineTests(Case):
    def test_samba_lifecycle_restores_the_original_file(self):
        smb = self.root / "etc/samba/smb.conf"
        smb.parent.mkdir(parents=True)
        smb.write_text("original")
        self.engine.install("samba")
        self.engine.install("samba", {"legacy": "yes"})
        self.assertIn("CORE", smb.read_text())
        self.engine.set_layout("mister", True)
        self.assertIn("[mister]", smb.read_text())
        self.engine.set_layout("mister", False)
        self.assertNotIn("[mister]", smb.read_text())
        self.engine.remove("samba")
        self.assertEqual(smb.read_text(), "original")

    def test_smb1_is_off_by_default(self):
        self.engine.install("samba")
        text = (self.root / "etc/samba/smb.conf").read_text()
        self.assertIn("SMB2_10", text)
        self.assertNotIn("lanman", text)

    def test_failed_change_puts_the_old_configuration_back(self):
        self.engine.install("samba")
        smb = self.root / "etc/samba/smb.conf"
        before = smb.read_text()
        self.system.fail = "restart"
        with self.assertRaises(RetroLinkError):
            self.engine.install("samba", {"legacy": True})
        self.assertEqual(smb.read_text(), before)
        self.assertFalse(config.load_state(self.system)["services"]["samba"]["settings"]["legacy"])

    def test_failed_change_stops_what_it_added(self):
        self.engine.install("netatalk")
        self.system.unit_state = lambda unit: "failed" if unit == "atalkd.service" else "active"
        with self.assertRaises(RetroLinkError):
            self.engine.install("netatalk", {"appletalk": True})
        last = [c[1:] for c, _ in self.system.commands if c[0] == "systemctl" and "atalkd.service" in c][-2:]
        self.assertEqual(last, [["disable", "--now", "atalkd.service"], ["reset-failed", "atalkd.service"]])
        self.assertFalse((self.root / "etc/netatalk/atalkd.conf").exists())

    def test_failed_first_install_leaves_nothing(self):
        self.system.fail = "restart"
        with self.assertRaises(RetroLinkError):
            self.engine.install("ftp")
        self.assertFalse((self.root / "etc/vsftpd.conf").exists())
        self.assertEqual(config.load_state(self.system)["services"], {})

    def test_programs_are_kept_when_only_settings_change(self):
        with mock.patch.object(SERVICES["udpfs"], "provide", create=True,
                               return_value={"/opt/retrolink/bin/udpfsd": b"program"}) as provide:
            self.engine.install("udpfs")
            self.engine.install("udpfs", {"writable": True})
        self.assertEqual(provide.call_count, 1)
        self.assertEqual((self.root / "opt/retrolink/bin/udpfsd").stat().st_mode & 0o777, 0o755)
        self.assertNotIn(" -ro", (self.root / "etc/systemd/system/retrolink-udpfs.service").read_text())
        with self.assertRaises(RetroLinkError):
            self.engine.set_layout("ps2", False)
        self.engine.remove("udpfs")
        self.assertFalse((self.root / "opt/retrolink/bin/udpfsd").exists())

    def test_bad_settings_are_refused(self):
        for settings in ({"workgroup": "X\nguest ok = yes"}, {"workgroup": "a b"}, {"nope": 1},
                         {"legacy": "maybe"}, {"legacy": 1}, {"workgroup": "HOME\n"}):
            with self.assertRaises(RetroLinkError, msg=settings):
                self.engine.install("samba", settings)
        with self.assertRaises(RetroLinkError):
            self.engine.install("etherdfs", {"interface": "eth0; reboot"})

    def test_bad_storage_is_refused(self):
        for storage in ("/", "/etc", "/home", "relative", "/srv/a b", "/srv/../etc", "/srv/x\n", "/usr/games"):
            with self.assertRaises(RetroLinkError, msg=storage):
                config.validate({"storage": storage, "user": "retro", "web_port": 8480})

    def test_more_share_users(self):
        for name in ("samba", "netatalk", "ftp"):
            self.engine.install(name, {})
        self.engine.set_web_password("correct horse")
        self.engine.share_user_save("kidspc", "sekrit-pw", False)
        self.engine.share_user_save("den", "sekrit-pw")
        smb, afp = ((self.root / path).read_text() for path in ("etc/samba/smb.conf", "etc/netatalk/afp.conf"))
        user = config.load_config(self.system)["user"]
        self.assertIn(f"valid users = {user} den kidspc\n   read list = kidspc\n", smb)
        self.assertIn("rolist = kidspc\n", afp)
        self.assertEqual((self.root / "etc/vsftpd.retrolink-users").read_text().split(), [user, "den", "kidspc"])
        self.assertEqual((self.root / "etc/vsftpd.retrolink.d/kidspc").read_text(), "write_enable=NO\n")
        self.engine.share_user_save("kidspc", "", True)
        self.assertNotIn("read list", (self.root / "etc/samba/smb.conf").read_text())
        for bad in ("root", "Bad", "a b", user, "", None, "x\ny"):
            with self.assertRaises(RetroLinkError):
                self.engine.share_user_save(bad, "sekrit-pw")
        for password in ("", "short", "correct horse"):
            with self.assertRaises(RetroLinkError):
                self.engine.share_user_save("new", password)
        self.engine.share_user_remove("kidspc")
        self.assertFalse((self.root / "etc/vsftpd.retrolink.d/kidspc").exists())
        self.assertNotIn("kidspc", (self.root / "etc/samba/smb.conf").read_text())
        with self.assertRaises(RetroLinkError):
            self.engine.share_user_remove(user)
        self.assertNotIn("sekrit-pw", json.dumps(self.engine.overview()) + json.dumps(config.load_state(self.system)))

    def test_share_password_goes_through_stdin_only(self):
        self.engine.set_share_password("sekrit-pw")
        self.assertFalse(any("sekrit-pw" in part for command, _ in self.system.commands for part in command))
        self.assertNotIn(b"sekrit-pw", self.system.read(config.STATE))
        for password in ("short", "with\nnewline", "a:bcdefg", "é" * 8, None):
            with self.assertRaises(RetroLinkError):
                self.engine.set_share_password(password)

    def test_two_changes_cannot_overlap(self):
        with self.engine.changing(), self.assertRaises(RetroLinkError):
            self.engine.set_layout("mister", True)

    def test_overview_covers_every_service(self):
        self.engine.install("samba")
        overview = json.loads(json.dumps(self.engine.overview()))
        self.assertEqual({s["id"] for s in overview["services"]}, set(SERVICES))
        self.assertNotIn("{", "".join(s["help"] for s in overview["services"]))


class ServiceTests(unittest.TestCase):
    def test_descriptions_are_complete(self):
        for service in SERVICES.values():
            self.assertTrue(service.name and service.summary and service.group and service.ports)
            self.assertIsInstance(service, Service)
            self.assertLessEqual(set(service.layouts), set(layouts.LAYOUTS))
            settings = {s.key: s.default for s in service.settings}
            ctx = Context("/srv/retrolink", USER, "host", settings, ("mister",))
            self.assertTrue(service.units(ctx))
            for path, text in service.files(ctx).items():
                self.assertTrue(path.startswith("/etc/"))
                if path.endswith(".service"):
                    if service.id == "dialup":      # PPP only works as root, so it gets two rights and no more
                        self.assertIn("\nCapabilityBoundingSet=CAP_NET_ADMIN CAP_NET_RAW\n", text)
                        continue
                    self.assertRegex(text, rf"\nUser=({USER}|retrolink-\w+)\n")


class FetchTests(unittest.TestCase):
    def setUp(self):
        self.folder = Path(tempfile.mkdtemp())
        self.addCleanup(shutil.rmtree, self.folder)

    def test_wrong_checksum_and_http_are_refused(self):
        with mock.patch("urllib.request.urlopen", return_value=io.BytesIO(b"tampered")):
            with self.assertRaisesRegex(RetroLinkError, "checksum"):
                fetch.fetch(fetch.Download("https://example.com/x", "0" * 64), self.folder / "x", lambda l: None)
        self.assertFalse((self.folder / "x").exists())
        with self.assertRaises(RetroLinkError):
            fetch.fetch(fetch.Download("http://example.com/x", ""), self.folder / "x")

    def test_archives_cannot_escape(self):
        link = zipfile.ZipInfo("link")
        link.external_attr = (stat.S_IFLNK | 0o777) << 16
        for entry in ("../evil", "/tmp/evil-retrolink", link):
            with zipfile.ZipFile(self.folder / "a.zip", "w") as archive:
                archive.writestr(entry, "x")
            with self.assertRaises(RetroLinkError):
                fetch.unzip(self.folder / "a.zip", self.folder / "out")


class SessionTests(unittest.TestCase):
    def test_login_expiry_and_throttling(self):
        now = [0.0]
        sessions, stored = auth.Sessions(lambda: now[0]), auth.hash_password("correct horse")
        token = sessions.login("admin", "correct horse", {"admin": stored})
        self.assertTrue(sessions.valid(token))
        self.assertFalse(sessions.valid("") or sessions.valid(None))
        now[0] = auth.LIFETIME + 1
        self.assertFalse(sessions.valid(token))
        for _ in range(5):
            self.assertIsNone(sessions.login("admin", "wrong", {"admin": stored}))
        self.assertIsNone(sessions.login("admin", "correct horse", {"admin": stored}))
        now[0] += 100
        self.assertTrue(sessions.login("admin", "correct horse", {"admin": stored}))


class KeptSessionTests(Case):
    def test_sessions_survive_a_restart(self):
        accounts = {"admin": auth.hash_password("correct horse"), "Sam": auth.hash_password("battery staple")}
        first = auth.Sessions(system=self.system, accounts=accounts)
        admin, sam = first.login("admin", "correct horse", accounts), first.login("sam", "battery staple", accounts)
        kept = self.root / "var/lib/retrolink/sessions.json"
        self.assertEqual(kept.stat().st_mode & 0o777, 0o600)
        self.assertNotIn(admin, kept.read_text())
        again = auth.Sessions(system=self.system, accounts=accounts)
        self.assertEqual((again.valid(admin), again.user(sam)), (True, "Sam"))
        changed = auth.Sessions(system=self.system, accounts={"admin": auth.hash_password("something new")})
        self.assertFalse(changed.valid(admin) or changed.valid(sam))
        again.logout(admin)
        self.assertFalse(auth.Sessions(system=self.system, accounts=accounts).valid(admin))
        self.assertFalse(auth.Sessions(lambda: 9e12, self.system, accounts).valid(sam))
        kept.write_text("[broken")
        self.assertFalse(auth.Sessions(system=self.system, accounts=accounts).valid(sam))


class WebTests(Case):
    def setUp(self):
        super().setUp()
        self.engine.set_web_password("correct horse")
        path = str(self.root / "api.sock")
        back = daemon.Server(path, daemon.Api(lambda log: Engine(self.system)), group=None)
        front = web.serve(0, path, "127.0.0.1")
        for server in (back, front):
            threading.Thread(target=server.serve_forever, daemon=True).start()
            self.addCleanup(server.server_close)
            self.addCleanup(server.shutdown)
        self.url, self.cookie = f"http://127.0.0.1:{front.server_port}", ""

    def post(self, method, headers=None, **params):
        request = urllib.request.Request(
            self.url + "/api", json.dumps({"method": method, "params": params}).encode(),
            {"Content-Type": "application/json", "Cookie": self.cookie, **(headers or {})})
        try:
            with urllib.request.urlopen(request) as response:
                if response.headers["Set-Cookie"]:
                    self.assertIn("HttpOnly; SameSite=Strict", response.headers["Set-Cookie"])
                    self.cookie = response.headers["Set-Cookie"].split(";")[0]
                return 200, json.load(response)
        except urllib.error.HTTPError as error:
            with error:
                return error.code, json.load(error)

    def test_everything_needs_a_login(self):
        for method in [name[3:] for name in dir(daemon.Api) if name.startswith("do_")]:
            self.assertEqual(self.post(method)[0], 401, method)
        self.assertEqual(self.post("login", user="admin", password="nope")[0], 400)
        self.assertEqual(self.post("login", user="root", password="correct horse")[0], 400)
        self.assertEqual(self.post("login", password="correct horse")[0], 400)

    def test_install_through_the_web(self):
        status, answer = self.post("login", user="Admin", password="correct horse")
        self.assertEqual((status, answer), (200, {"result": {}}))
        self.assertEqual(self.post("install", service="samba", settings={"legacy": True})[0], 200)
        for _ in range(100):
            job = self.post("job")[1]["result"]
            if job["status"] != "running":
                break
            time.sleep(0.05)
        self.assertEqual((job["status"], job["error"]), ("done", ""))
        self.assertIn("CORE", (self.root / "etc/samba/smb.conf").read_text())
        for bad in (("install", {"service": "samba"}), ("control", {"service": "../x", "action": "stop"}),
                    ("call", {}), ("__init__", {}), ("overview", {"extra": 1})):
            self.assertEqual(self.post(bad[0], **bad[1])[0], 400, bad)
        self.post("logout")
        self.assertEqual(self.post("overview")[0], 401)

    def test_change_user_name_and_password(self):
        self.post("login", user="admin", password="correct horse")
        change = {"current": "correct horse", "user": "chris", "password": ""}
        for bad in ({"current": "nope"}, {"user": "a b"}, {"user": ""}, {"password": "short"}):
            self.assertEqual(self.post("web_login", **{**change, **bad})[0], 400, bad)
        self.assertEqual(self.post("web_login", **change)[0], 200)
        self.assertEqual(self.post("overview")[0], 401)
        self.assertEqual(self.post("login", user="admin", password="correct horse")[0], 400)
        self.assertEqual(self.post("login", user="chris", password="correct horse")[0], 200)

    def test_more_web_users(self):
        self.post("login", user="admin", password="correct horse")
        new = {"current": "correct horse", "user": "Sam", "password": "battery staple"}
        for bad in ({"current": "nope"}, {"user": "ADMIN"}, {"user": "a b"}, {"password": "short"}):
            self.assertEqual(self.post("web_user_add", **{**new, **bad})[0], 400, bad)
        self.assertEqual(self.post("web_user_add", **new)[0], 200)
        self.assertEqual(self.post("web_user_remove", user="admin")[0], 400)
        first = self.cookie
        self.assertEqual(self.post("login", user="sam", password="correct horse")[0], 400)
        self.assertEqual(self.post("login", user="sam", password="battery staple")[0], 200)
        found = self.post("overview")[1]["result"]
        self.assertEqual((found["signed_in"], [u["name"] for u in found["web_users"]]), ("Sam", ["admin", "Sam"]))
        self.assertTrue(all(u["time"] for u in found["web_users"]))
        self.assertNotIn(config.load_state(self.system)["web_users"]["Sam"]["password"], json.dumps(found))
        self.assertEqual(self.post("web_user_remove", user="Sam")[0], 400)      # not yourself
        self.assertEqual(self.post("web_login", current="battery staple", user="Kim", password="")[0], 200)
        self.assertEqual(self.post("overview")[0], 401)
        self.post("login", user="kim", password="battery staple")
        second, self.cookie = self.cookie, first
        self.assertEqual(self.post("overview")[0], 200)     # changing one user leaves the others signed in
        self.assertEqual(self.post("web_user_password", current="correct horse", user="Kim", password="new password")[0], 200)
        self.assertEqual(self.post("web_user_remove", user="Kim")[0], 200)
        self.cookie = second
        self.assertEqual(self.post("overview")[0], 401)

    def test_other_sites_are_refused(self):
        self.post("login", user="Admin", password="correct horse")
        self.assertEqual(self.post("overview", {"Origin": "http://evil.example"})[0], 403)
        self.assertEqual(self.post("overview", {"Content-Type": "text/plain"})[0], 403)
        self.assertEqual(self.post("overview", {"Origin": self.url})[0], 200)

    def test_static_files(self):
        for path in web.PAGES:
            with urllib.request.urlopen(self.url + path) as response:
                self.assertIn("default-src 'none'", response.headers["Content-Security-Policy"])
        with self.assertRaises(urllib.error.HTTPError) as caught:
            urllib.request.urlopen(self.url + "/../auth.py")
        caught.exception.close()


if __name__ == "__main__":
    unittest.main()
