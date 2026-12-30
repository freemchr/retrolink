import json
import socketserver
import threading
import xml.etree.ElementTree as ET
from http.server import BaseHTTPRequestHandler

from retrolink import sync
from retrolink.system import RetroLinkError
from tests.test_retrolink import Case

ME, OTHER = "-".join(["AAAAAAA"] * 8), "-".join(["BBBBBBB"] * 8)
CONFIG = f"""<configuration version="37"><device id="{ME}" name="RetroLink"/><device id="{OTHER}" name="Deck"/>
<folder id="retrolink-roms" path="/x"/><folder id="mine" path="/y"/><gui><apikey>key</apikey></gui>
<options><listenAddress>default</listenAddress><globalAnnounceEnabled>true</globalAnnounceEnabled></options>
</configuration>"""


class Fake(BaseHTTPRequestHandler):
    folder = {"id": "retrolink-saves", "label": "RetroLink Saves", "devices": [{"deviceID": ME}]}
    sent = []

    def answer(self):
        size = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(size)) if size else None
        path = self.path.split("?")[0]
        if self.command != "GET":
            self.sent.append((self.command, path, body))
        found = {"/rest/system/status": {"myID": ME}, "/rest/system/connections": {"connections": {OTHER: {"connected": True}}},
                 "/rest/stats/device": {OTHER: {"lastSeen": "1970-01-01T00:00:00Z"}},
                 "/rest/config/folders": [self.folder], "/rest/db/completion": {"completion": 99.6},
                 "/rest/config/devices": [{"deviceID": ME, "name": "me"}, {"deviceID": OTHER, "name": "Deck"}],
                 "/rest/db/status": {"state": "idle", "globalFiles": 2, "globalBytes": 9, "needFiles": 0, "errors": 0},
                 "/rest/cluster/pending/devices": {"C": {"name": "Phone", "address": "192.0.2.4:22000"}}}
        good = self.headers["X-API-Key"] == "key"
        content = json.dumps(found.get(path)).encode() if good else b"Forbidden"
        self.send_response(200 if good else 403)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        self.wfile.write(content)

    do_GET = do_POST = do_PUT = do_DELETE = answer

    def address_string(self):
        return "test"

    def log_message(self, *_):
        pass


class SyncTests(Case):
    def start(self):
        self.system.write(f"{sync.HOME}/config.xml", CONFIG)
        path = self.system.path(sync.SOCKET)
        path.parent.mkdir(parents=True)
        server = socketserver.ThreadingUnixStreamServer(str(path), Fake)
        Fake.sent.clear()
        threading.Thread(target=server.serve_forever, daemon=True).start()
        self.addCleanup(server.server_close)
        self.addCleanup(server.shutdown)

    def test_stays_at_home_unless_asked(self):
        for away, wanted in ((False, "false"), (True, "true"), (False, "false")):
            root = ET.fromstring(CONFIG)
            sync.configure(root, "/srv/retrolink", ["saves"], away)
            for name in ("globalAnnounceEnabled", "relaysEnabled", "natEnabled"):
                self.assertEqual(root.findtext(f"options/{name}"), wanted)
            self.assertEqual("default" in [n.text for n in root.iter("listenAddress")], away)
            self.assertEqual(root.findtext("options/urAccepted"), "-1")
            self.assertEqual(root.findtext("options/crashReportingEnabled"), "false")

    def test_folders_follow_the_settings_and_devices_stay(self):
        root = ET.fromstring(CONFIG)
        for _ in range(2):
            sync.configure(root, "/srv/retrolink", ["saves", "savestates"], False)
        self.assertEqual([f.get("id") for f in root.findall("folder")], ["mine", "retrolink-saves", "retrolink-savestates"])
        folder = root.findall("folder")[1]
        self.assertEqual(folder.get("path"), "/srv/retrolink/saves")
        self.assertEqual([d.get("id") for d in folder.findall("device")], [ME, OTHER])
        self.assertEqual(folder.find("versioning").get("type"), "staggered")
        sync.configure(root, "/srv/retrolink", [], False)
        self.assertEqual([f.get("id") for f in root.findall("folder")], ["mine"])

    def test_status_add_and_remove(self):
        self.start()
        now = sync.status(self.system)
        self.assertEqual((now["id"], now["devices"][0]["name"], now["devices"][0]["done"], now["devices"][0]["seen"]),
                         (ME, "Deck", 99, ""))
        self.assertEqual((now["folders"][0]["files"], now["waiting"][0]["name"]), (2, "Phone"))
        self.engine.sync_add(f" {OTHER.lower()} ", "Deck")
        self.assertEqual(Fake.sent[0], ("POST", "/rest/config/devices", {"deviceID": OTHER, "name": "Deck"}))
        self.assertEqual(Fake.sent[1][2]["devices"], [{"deviceID": ME}, {"deviceID": OTHER}])
        self.engine.sync_remove(OTHER)
        self.assertEqual(Fake.sent[2][:2], ("DELETE", f"/rest/config/devices/{OTHER}"))
        for device, name in ((ME, "me"), ("../../x", "x"), (OTHER, ""), (None, "x"), (OTHER, None)):
            with self.assertRaises(RetroLinkError):
                self.engine.sync_add(device, name)

    def test_says_so_when_it_is_off(self):
        with self.assertRaisesRegex(RetroLinkError, "isn't answering"):
            sync.status(self.system)

    def test_service_has_no_open_control_page(self):
        self.engine.install("syncthing", {"savestates": False})
        unit = (self.root / "etc/systemd/system/retrolink-syncthing.service").read_text()
        self.assertIn("--gui-address=unix:///run/retrolink-syncthing/api", unit)
        self.assertIn("retrolink.sync /srv/retrolink saves no\n", unit)
        self.assertIn("StateDirectoryMode=0700", unit)
