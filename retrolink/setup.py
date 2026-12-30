"""First-time setup: accounts, storage folder and the web app's services."""

import getpass
import os
import pwd
import shutil
import sys

from . import config
from .config import WEB_GROUP
from .engine import ip_address
from .services import SERVICES
from .system import RetroLinkError

OWN_UNITS = {name: (f"retrolink-{name}.service",) for name in
             ("etherdfs", "webfiles", "oldweb", "clock", "gopher", "dialup", "bbs")}

DAEMON_UNIT = """\
[Unit]
Description=RetroLink
After=network.target

[Service]
ExecStart=/usr/bin/retrolink daemon
RuntimeDirectory=retrolink
RuntimeDirectoryMode=0755
Restart=on-failure

[Install]
WantedBy=multi-user.target
"""

WEB_UNIT = """\
[Unit]
Description=RetroLink web app
After=retrolink.service
Wants=retrolink.service

[Service]
User=retrolink-web
ExecStart=/usr/bin/retrolink web --port {port}
Restart=on-failure
NoNewPrivileges=yes
CapabilityBoundingSet=
ProtectSystem=strict
ProtectHome=yes
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictAddressFamilies=AF_UNIX AF_INET AF_INET6
MemoryDenyWriteExecute=yes

[Install]
WantedBy=multi-user.target
"""


def ensure_user(system, name, comment, home):
    try:
        pwd.getpwnam(name)
    except KeyError:
        system.run("useradd", "--system", "--user-group", "--no-create-home", "--home-dir", home,
                   "--shell", "/usr/sbin/nologin", "--comment", comment, name)


def run(engine, storage=None, user=None, port=None, web_user=None):
    system = engine.system
    current = config.load_config(system)
    state = config.load_state(system)
    chosen = {"storage": (storage or current["storage"]).rstrip("/"),
              "user": user or current["user"], "web_port": port or current["web_port"]}
    config.validate(chosen)
    if state["services"] or state["layouts"]:
        if (chosen["storage"], chosen["user"]) != (current["storage"], current["user"]):
            raise RetroLinkError("Remove all services and layouts before changing the storage or user")
    ensure_user(system, WEB_GROUP, "RetroLink web app", "/nonexistent")
    ensure_user(system, chosen["user"], "RetroLink shares", chosen["storage"])

    folder = system.path(chosen["storage"])
    created = not folder.exists()
    folder.mkdir(parents=True, exist_ok=True)
    account = pwd.getpwnam(chosen["user"])
    if created or not any(folder.iterdir()):
        shutil.chown(folder, account.pw_uid, account.pw_gid)
        folder.chmod(0o2775)
    elif folder.stat().st_uid != account.pw_uid:
        raise RetroLinkError(f"{folder} already has files owned by someone else. If it is meant for "
                             f"RetroLink, run: chown -R {chosen['user']}: {folder}")
    config.save_config(system, chosen)

    if not state["web_password"]:
        if web_user is None and sys.stdin.isatty():
            web_user = input(f"User name for the web app [{state['web_user']}]: ").strip()
        engine.set_web_user(web_user or state["web_user"])
        engine.set_web_password(ask_password("Choose a password for the web app (10 or more characters)"))

    engine.date_passwords()
    engine.renew_shares()
    engine.renew_units(OWN_UNITS)
    system.write("/etc/systemd/system/retrolink.service", DAEMON_UNIT)
    system.write("/etc/systemd/system/retrolink-web.service", WEB_UNIT.format(port=chosen["web_port"]))
    system.systemctl("daemon-reload")
    if "nfs" in state["services"] and system.unit_state("nfs-server.service") != "active":
        system.systemctl("stop", "nfsdcld.service", check=False)        # see the NFS service
    for unit in ("retrolink.service", "retrolink-web.service"):
        system.systemctl("enable", unit)
        system.systemctl("restart", unit)
    # Services that are part of RetroLink run the new version from now on. Ones that are switched off stay off
    ours = [unit for name in state["services"] if name in SERVICES for unit in OWN_UNITS.get(name, ())]
    if ours:
        system.systemctl("try-restart", *ours, check=False)
    system.log(f"\nRetroLink is ready: http://{ip_address()}:{chosen['web_port']}\n"
               f"Sign in as '{config.load_state(system)['web_user']}'")


def ask_password(prompt):
    if not sys.stdin.isatty():
        password = sys.stdin.readline().rstrip("\n")
        if not password:
            raise RetroLinkError("No password was given")
        return password
    password = getpass.getpass(prompt + ": ")
    if getpass.getpass("Type it again: ") != password:
        raise RetroLinkError("The passwords did not match")
    return password


def require_root():
    if os.geteuid():
        raise RetroLinkError("This needs root, try again with sudo")


def ask_once(prompt):
    """A password that already exists, from the keyboard or from a pipe."""
    if sys.stdin.isatty():
        return getpass.getpass(f"{prompt}: ")
    return sys.stdin.readline().rstrip("\n")
