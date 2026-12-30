"""Keeps saves the same on other devices with Syncthing, without needing its own web page.

As a program it prepares Syncthing's configuration, run as the share user before each start. The functions
below it talk to the running Syncthing over a socket that only root and the share user can open.
"""

import base64
import http.client
import json
import re
import socket
import subprocess
import sys
import urllib.parse
import xml.etree.ElementTree as ET
from pathlib import Path

from .system import RetroLinkError

HOME = "/var/lib/retrolink-syncthing"
SOCKET = "/run/retrolink-syncthing/api"
PREFIX = "retrolink-"
FOLDERS = {"saves": "RetroLink Saves", "savestates": "RetroLink Save States"}
KEEP_DAYS = 30
DEVICE = re.compile(r"[A-Z2-7]{7}(-[A-Z2-7]{7}){7}")


# -- before each start ---------------------------------------------------------

def _set(parent, name, value):
    node = parent.find(name)
    if node is None:
        node = ET.SubElement(parent, name)
    node.text = value


def configure(root, storage, folders, away):
    """Apply RetroLink's choices to a Syncthing configuration. Devices people added are kept."""
    options = root.find("options")
    if options is None:
        options = ET.SubElement(root, "options")
    for node in options.findall("listenAddress"):
        options.remove(node)
    for address in ("default",) if away else ("tcp://:22000", "quic://:22000"):
        ET.SubElement(options, "listenAddress").text = address
    outside = "true" if away else "false"
    for name, value in {"globalAnnounceEnabled": outside, "relaysEnabled": outside, "natEnabled": outside,
                        "localAnnounceEnabled": "true", "startBrowser": "false", "crashReportingEnabled": "false",
                        "urAccepted": "-1", "autoUpgradeIntervalH": "0"}.items():
        _set(options, name, value)

    devices = [device.get("id") for device in root.findall("device")]
    old = {folder.get("id"): folder for folder in root.findall("folder")}
    for key, folder in old.items():
        if key.startswith(PREFIX):
            root.remove(folder)
    for name in folders:
        folder = ET.SubElement(root, "folder", {
            "id": PREFIX + name, "label": FOLDERS[name], "path": f"{storage}/{name}", "type": "sendreceive",
            "rescanIntervalS": "3600", "fsWatcherEnabled": "true", "fsWatcherDelayS": "10", "ignorePerms": "true",
            "autoNormalize": "true"})
        for device in devices:
            ET.SubElement(folder, "device", {"id": device, "introducedBy": ""})
        versions = ET.SubElement(folder, "versioning", {"type": "staggered"})
        ET.SubElement(versions, "param", {"key": "maxAge", "val": str(KEEP_DAYS * 86400)})
        ET.SubElement(versions, "cleanupIntervalS").text = "3600"


def prepare(storage, folders, away, home=HOME):
    path = Path(home) / "config.xml"
    if not path.exists():
        subprocess.run(["syncthing", "generate", f"--home={home}", "--no-default-folder"], check=True,
                       stdout=subprocess.DEVNULL)
    tree = ET.parse(path)
    configure(tree.getroot(), storage, folders, away)
    new = path.with_suffix(".new")
    new.touch(0o600)
    tree.write(new, encoding="utf-8")
    new.replace(path)


# -- while it runs -------------------------------------------------------------

class _Connection(http.client.HTTPConnection):
    def __init__(self, path):
        super().__init__("localhost", timeout=8)
        self.path = path

    def connect(self):
        self.sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        self.sock.settimeout(self.timeout)
        self.sock.connect(self.path)


def ask(system, method, path, body=None, raw=False):
    try:
        key = ET.fromstring(system.read(f"{HOME}/config.xml") or b"<none/>").findtext("gui/apikey") or ""
        connection = _Connection(str(system.path(SOCKET)))
        try:
            connection.request(method, path, None if body is None else json.dumps(body),
                               {"X-API-Key": key, "Content-Type": "application/json"})
            answer = connection.getresponse()
            content = answer.read(5_000_000)
        finally:
            connection.close()
    except (OSError, http.client.HTTPException, ET.ParseError):
        raise RetroLinkError("Syncthing isn't answering. It may still be starting, or it is switched off") from None
    if answer.status >= 400:
        raise RetroLinkError(f"Syncthing refused that: {content.decode(errors='replace').strip()[:200]}")
    return content if raw else json.loads(content) if content.strip() else None


def check(device):
    device = device.strip().upper() if isinstance(device, str) else ""
    if not DEVICE.fullmatch(device):
        raise RetroLinkError("That isn't a Syncthing device ID. It has 8 groups of 7 letters and digits")
    return device


def status(system):
    """What the page shows: this server, its folders, its devices and the ones asking to join."""
    mine = ask(system, "GET", "/rest/system/status")["myID"]
    connections = ask(system, "GET", "/rest/system/connections")["connections"]
    seen = ask(system, "GET", "/rest/stats/device")
    folders = []
    for folder in ask(system, "GET", "/rest/config/folders"):
        if folder["id"].startswith(PREFIX):
            now = ask(system, "GET", f"/rest/db/status?folder={urllib.parse.quote(folder['id'])}")
            folders.append({"name": folder["label"], "state": now["state"], "files": now["globalFiles"],
                            "bytes": now["globalBytes"], "missing": now["needFiles"],
                            "problem": now.get("error") or ("Some files could not be copied" if now["errors"] else "")})
    devices = []
    for device in ask(system, "GET", "/rest/config/devices"):
        key = device["deviceID"]
        if key != mine:
            online = connections.get(key, {}).get("connected", False)
            done = ask(system, "GET", f"/rest/db/completion?device={key}")["completion"] if online else None
            last = seen.get(key, {}).get("lastSeen", "")
            devices.append({"id": key, "name": device["name"] or key[:7], "online": online,
                            "done": None if done is None else int(done),
                            "seen": "" if last.startswith(("1970", "0001")) else last})
    waiting = [{"id": key, "name": info.get("name") or key[:7], "address": info.get("address", "")}
               for key, info in (ask(system, "GET", "/rest/cluster/pending/devices") or {}).items()]
    return {"id": mine, "folders": folders, "devices": devices, "waiting": waiting}


def picture(system):
    """This server's device ID as a QR code, for phones."""
    mine = ask(system, "GET", "/rest/system/status")["myID"]
    return base64.b64encode(ask(system, "GET", f"/qr/?text={mine}", raw=True)).decode()


def add(system, device, name):
    device = check(device)
    if not isinstance(name, str) or not 0 < len(name.strip()) <= 40 or not name.isprintable():
        raise RetroLinkError("Give the device a name of up to 40 characters")
    if device == ask(system, "GET", "/rest/system/status")["myID"]:
        raise RetroLinkError("That is the ID of this server. Enter the ID of the other device")
    ask(system, "POST", "/rest/config/devices", {"deviceID": device, "name": name.strip()})
    for folder in ask(system, "GET", "/rest/config/folders"):
        if folder["id"].startswith(PREFIX) and device not in [other["deviceID"] for other in folder["devices"]]:
            folder["devices"].append({"deviceID": device})
            ask(system, "PUT", f"/rest/config/folders/{urllib.parse.quote(folder['id'])}", folder)


def remove(system, device):
    ask(system, "DELETE", f"/rest/config/devices/{check(device)}")


if __name__ == "__main__":
    _, place, wanted, outside = sys.argv
    prepare(place, [name for name in wanted.split(",") if name in FOLDERS], outside == "yes")
