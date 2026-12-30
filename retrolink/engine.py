"""Installs, changes and removes services. All of it runs as root."""

import base64
import contextlib
import fcntl
import hashlib
import json
import os
import pwd
import re
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path
from urllib.parse import quote

from . import __version__, auth, config, discs, dosdisk, drives, nas, places, sync
from .fetch import Download, fetch
from .layouts import LAYOUTS, systems
from .monitor import record
from .services import SERVICES
from .services.base import BIN
from .services.base import Context, Share, interfaces
from .system import RetroLinkError, System

LOCK = "/run/lock/retrolink.lock"
POLICY = "/usr/sbin/policy-rc.d"


# What the setup guide installs for each kind of device
ARCHIVES = (".zip", ".7z", ".rar", ".lha", ".lzh", ".arj", ".cab", ".zoo", ".tar", ".tgz", ".tar.gz")
CHD_SOURCES = (".cue", ".gdi", ".iso")
# Machines that can have a folder of their own, and what shows it to them
OWN_FOLDER = {"windows": "smb", "oldwindows": "smb", "xbox": "smb", "gamecube": "smb", "amiga": "smb", "mac": "afp", "dos": "dos"}
DEVICES = {
    "mac": {"netatalk": {"legacy": True, "appletalk": True, "links": True}},
    "dos": {"etherdfs": {}},
    "windows": {"samba": {}},
    "oldwindows": {"samba": {"legacy": True}},
    "xbox": {"samba": {"legacy": True}},
    "gamecube": {"samba": {"legacy": True}},
    "amiga": {"samba": {"legacy": True}},
    "mister": {"samba": {}},
    "other": {"ftp": {}, "webfiles": {}},
    "sidecart": {"webfiles": {}},
    "fujinet": {"tnfs": {}},
    "dialup": {"dialup": {}},
    "bbs": {"bbs": {}},
    "ps2": {"udpfs": {}},
    "ps3": {"ps3netsrv": {}},
    "xbox360": {"netiso": {}},
    "oldweb": {"oldweb": {}, "clock": {}},
    "sync": {"syncthing": {}},
}
OLD_SMB = {name for name, needs in DEVICES.items() if needs.get("samba", {}).get("legacy")}


class Engine:
    def __init__(self, system=None):
        self.system = system or System()

    @property
    def log(self):
        return self.system.log

    def record(self, text):
        record(self.system, text)

    # -- shared helpers ------------------------------------------------------

    @contextlib.contextmanager
    def changing(self):
        """Allow one change at a time across the web app and the command line."""
        path = self.system.path(LOCK)
        path.parent.mkdir(parents=True, exist_ok=True)
        with open(path, "w") as handle:
            try:
                fcntl.flock(handle, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                raise RetroLinkError("Another change is still running, try again shortly") from None
            yield

    def service(self, service_id):
        if service_id not in SERVICES:
            raise RetroLinkError(f"Unknown service '{service_id}'")
        return SERVICES[service_id]

    def layout(self, layout_id):
        if layout_id not in LAYOUTS:
            raise RetroLinkError(f"Unknown layout '{layout_id}'")
        return LAYOUTS[layout_id]

    def context(self, settings, state=None):
        current = config.load_config(self.system)
        state = state or config.load_state(self.system)
        return Context(current["storage"], current["user"], socket.gethostname().split(".")[0],
                       settings, tuple(sorted(state["layouts"])), self.shares(state),
                       tuple((name, entry["writable"]) for name, entry in sorted(state["share_users"].items())))

    def clean(self, service, settings, saved=None):
        known = {setting.key: setting for setting in service.settings}
        if set(settings) - set(known):
            raise RetroLinkError(f"Unknown setting: {', '.join(sorted(set(settings) - set(known)))}")
        merged = {key: setting.default for key, setting in known.items()}
        merged.update({k: v for k, v in (saved or {}).items() if k in known})
        merged.update(settings)
        return {key: known[key].clean(value) for key, value in merged.items()}

    def as_user(self, *command, **kwargs):
        """Run a command as the share user, dropping root completely."""
        kwargs.setdefault("cwd", "/")       # the current folder may be closed to that user
        user = config.load_config(self.system)["user"]
        try:
            account = pwd.getpwnam(user)
        except KeyError:
            raise RetroLinkError(f"The user '{user}' does not exist, run 'retrolink setup'") from None
        if os.geteuid() == 0:
            kwargs.update(user=account.pw_uid, group=account.pw_gid, extra_groups=[], umask=0o002)
        return self.system.run(*command, **kwargs)

    def build_layouts(self, action, layout_ids):
        storage = config.load_config(self.system)["storage"]
        for layout_id in layout_ids:
            self.as_user(sys.executable, "-m", "retrolink.layouts", action,
                         self.system.path(storage), layout_id, quiet=False,
                         cwd=Path(__file__).resolve().parents[1])

    # -- packages ------------------------------------------------------------

    @contextlib.contextmanager
    def no_autostart(self):
        """Stop Debian starting services before they are configured."""
        policy = self.system.path(POLICY)
        if policy.exists():
            yield
            return
        self.system.write(POLICY, "#!/bin/sh\nexit 101\n", 0o755)
        try:
            yield
        finally:
            policy.unlink(missing_ok=True)

    def install_packages(self, packages):
        missing = [name for name in packages if self.system.run(
            "dpkg-query", "-W", "-f=${Status}", name, check=False, quiet=True)[1]
            != "install ok installed"]
        if not missing:
            return
        self.log(f"Installing packages: {', '.join(missing)}")
        with self.no_autostart():
            lists = Path("/var/lib/apt/lists")
            if not any(lists.glob("*Packages*")) or time.time() - lists.stat().st_mtime > 86400:
                self.system.run("apt-get", "update", "-q")
            self.system.run("apt-get", "install", "-y", "-q", "--no-install-recommends", *missing)

    # -- configuration files -------------------------------------------------

    def put_files(self, files, state):
        """Write files, keeping the first original. Returns what is needed to undo it."""
        undo = []
        try:
            for path, content in files.items():
                before = self.system.read(path)
                mode = self.system.path(path).stat().st_mode & 0o777 if before is not None else None
                owned = any(path in entry["files"] for entry in state["services"].values())
                if before is not None and not owned and path not in state["backups"]:
                    self.system.write(config.BACKUPS + path, before, 0o600)
                    state["backups"].append(path)
                undo.append((path, before, mode))
                self.system.write(path, content, 0o755 if isinstance(content, bytes) else 0o644)
        except BaseException:
            self.undo_files(undo)
            raise
        return undo

    def undo_files(self, undo):
        for path, content, mode in reversed(undo):
            if content is None:
                self.system.delete(path)
            else:
                self.system.write(path, content, mode)

    def apply_units(self, service, ctx, restart=True):
        units = service.units(ctx)
        self.system.systemctl("daemon-reload")
        for unit, wanted in units.items():
            if wanted:
                self.system.systemctl("enable", unit)
                if restart:
                    self.system.systemctl("restart", unit)
            else:
                self.system.systemctl("disable", "--now", unit, check=False)
        self.confirm_running([unit for unit, wanted in units.items() if wanted])

    def confirm_running(self, units):
        """A unit can start and then crash at once, so look again shortly after."""
        if not self.system.has_systemd() or not units:
            return
        time.sleep(2)
        for unit in units:
            state = self.system.unit_state(unit)
            if state != "active":
                self.system.run("journalctl", "-u", unit, "-n", "15", "--no-pager", check=False)
                raise RetroLinkError(f"{unit} did not stay running (it is {state})")

    # -- public operations ---------------------------------------------------

    def install(self, service_id, settings=None):
        """Install a service, or change the settings of an installed one."""
        service = self.service(service_id)
        with self.changing():
            state = config.load_state(self.system)
            saved = state["services"].get(service_id)
            clean = self.clean(service, settings or {}, saved and saved["settings"])
            layouts = sorted(set(state["layouts"]) | set(service.layouts))
            after = {**state, "layouts": layouts}
            ctx = self.context(clean, after)

            self.log(f"{'Updating' if saved else 'Installing'} {service.name}")
            self.install_packages(service.packages_for(ctx))
            service.prepare(self.system, ctx)
            storage = self.system.path(ctx.storage)
            for folder in service.folders:
                self.as_user("mkdir", "-p", storage / folder, quiet=True)
            self.build_layouts("build", service.layouts)
            for name in service.placeholders:
                self.as_user("touch", storage / name, quiet=True)

            # Programs are only fetched again when RetroLink ships a newer version
            programs, kept = {}, []
            if saved and saved["version"] == service.version and all(
                    self.system.read(path) is not None for path in saved["programs"]):
                kept = saved["programs"]
            else:
                with tempfile.TemporaryDirectory(prefix="retrolink-") as work:
                    programs = service.provide(self.system, ctx, Path(work))
            files = {**programs, **service.files(ctx)}
            undo = self.put_files(files, state)
            try:
                service.check(self.system, ctx)
                self.apply_units(service, ctx)
            except RetroLinkError:
                self.log("That did not work, putting the previous configuration back")
                self.undo_files(undo)
                self.system.systemctl("daemon-reload", check=False)
                before = service.units(self.context(self.clean(service, {}, saved["settings"]), after)) \
                    if saved else {}
                for unit in service.units(ctx):
                    if before.get(unit):
                        self.system.systemctl("restart", unit, check=False)
                    else:
                        self.system.systemctl("disable", "--now", unit, check=False)
                        self.system.systemctl("reset-failed", unit, check=False)
                raise
            state["services"][service_id] = {
                "settings": clean, "version": service.version,
                "programs": sorted({*programs, *kept}), "files": sorted({*files, *kept})}
            new_layouts = set(layouts) - set(state["layouts"])
            state["layouts"] = layouts
            config.save_state(self.system, state)
            if new_layouts:
                self.refresh_shares(state)
            self.log(f"{service.name} is ready")
            self.record(f"{service.title} {'settings changed' if saved else 'installed'}")
            if service.uses_share_password and (
                    service_id == "samba" and not self.samba_has_password()
                    or not state["share_password_set"]):
                self.log("Now set the share password so that devices can log in")

    def remove(self, service_id):
        """Remove a service. Games, saves and Debian packages stay."""
        service = self.service(service_id)
        with self.changing():
            state = config.load_state(self.system)
            entry = state["services"].get(service_id)
            if not entry:
                raise RetroLinkError(f"{service.name} is not installed")
            ctx = self.context(self.clean(service, {}, entry["settings"]), state)
            for unit in service.units(ctx):
                shared = unit == "avahi-daemon.service"
                if not shared:
                    self.system.systemctl("disable", "--now", unit, check=False)
            for path in entry["files"]:
                original = self.system.read(config.BACKUPS + path)
                if path in state["backups"] and original is not None:
                    self.system.write(path, original)
                    self.system.delete(config.BACKUPS + path)
                    state["backups"].remove(path)
                else:
                    self.system.delete(path)
            self.system.systemctl("daemon-reload", check=False)
            del state["services"][service_id]
            config.save_state(self.system, state)
            self.record(f"{service.title} removed")
            self.log(f"{service.name} was removed. Your games and saves were not touched.")

    def control(self, service_id, action):
        service = self.service(service_id)
        if action not in ("start", "stop", "restart"):
            raise RetroLinkError("Unknown action")
        with self.changing():
            entry = config.load_state(self.system)["services"].get(service_id)
            if not entry:
                raise RetroLinkError(f"{service.name} is not installed")
            units = [unit for unit, wanted in service.units(
                self.context(self.clean(service, {}, entry["settings"]))).items() if wanted]
            for unit in units:
                if unit != "avahi-daemon.service":      # other programs use it too
                    # Stopped means stopped: it also stays off after a restart of the server
                    if action != "restart":
                        self.system.systemctl("enable" if action == "start" else "disable", unit)
                    self.system.systemctl(action, unit)
                    if action == "stop":    # some programs report an error when they are told to stop
                        self.system.systemctl("reset-failed", unit, check=False)
            if action != "stop":
                self.confirm_running(units)
            self.record(f"{service.title} {dict(start='started', stop='stopped', restart='restarted')[action]}")

    def refresh_shares(self, state, changed=None):
        """Rewrite the shares and sign-ins of file sharing. Devices using the changed one are disconnected from it."""
        undo = []
        try:
            for service_id, unit in (("samba", "smbd.service"), ("netatalk", "netatalk.service"),
                                     ("ftp", "vsftpd.service"), ("nfs", "nfs-server.service")):
                entry = state["services"].get(service_id)
                if not entry:
                    continue
                service = self.service(service_id)
                ctx = self.context(self.clean(service, {}, entry["settings"]), state)
                wanted = service.files(ctx)
                files = {path: content for path, content in wanted.items() if self.system.read(path) != content.encode()}
                for path in [path for path in entry["files"] if path.startswith("/etc/vsftpd.retrolink.d/") and path not in wanted]:
                    undo.append((path, self.system.read(path), 0o644))
                    self.system.delete(path)
                    entry["files"].remove(path)
                if not files:
                    continue
                undo += self.put_files(files, state)
                entry["files"] = [*entry["files"], *(path for path in files if path not in entry["files"])]
                service.check(self.system, ctx)
                if self.system.unit_state(unit) == "active":
                    self.system.systemctl("reload-or-restart", unit)
                    if changed and service_id == "samba":
                        self.system.run("smbcontrol", "smbd", "close-share", changed, check=False, quiet=True)
        except RetroLinkError:
            self.undo_files(undo)
            raise

    def renew_shares(self):
        """After an update: give the sharing services the settings files of this version."""
        with self.changing():
            state = config.load_state(self.system)
            try:
                self.refresh_shares(state)
            except RetroLinkError as problem:
                self.log(f"The file sharing settings were left as they were: {problem}")
                return
            config.save_state(self.system, state)

    def set_layout(self, layout_id, enabled):
        layout = self.layout(layout_id)
        with self.changing():
            state = config.load_state(self.system)
            users = [SERVICES[s].name for s in state["services"] if layout_id in SERVICES[s].layouts]
            if not enabled and users:
                raise RetroLinkError(f"{layout.name} is used by: {', '.join(users)}")
            if enabled:
                self.build_layouts("build", [layout_id])
            layouts = set(state["layouts"])
            (layouts.add if enabled else layouts.discard)(layout_id)
            state["layouts"] = sorted(layouts)
            self.refresh_shares(state)
            config.save_state(self.system, state)
            if not enabled:
                self.build_layouts("remove", [layout_id])
            self.record(f"{layout.name} folders turned {'on' if enabled else 'off'}")

    # -- shares --------------------------------------------------------------

    @staticmethod
    def shares(state):
        """Everything that can be opened over the network: all of the storage, the layouts, the user's own."""
        access = state["access"]
        found = [Share("retrolink", "Everything", "", **{"afp": True, **access.get("retrolink", {})})]
        found += [Share(name, LAYOUTS[name].name, name, layout=True, **access.get(name, {}))
                  for name in sorted(state["layouts"])]
        return tuple(found + [Share(name, name, **share) for name, share in sorted(state["shares"].items())])

    def shared_folder(self, state, folder):
        """Check a folder that the user wants to share."""
        if not isinstance(folder, str) or len(folder) > 200 or not re.fullmatch(
                r"[A-Za-z0-9_][A-Za-z0-9._+()&' -]*(/[A-Za-z0-9_][A-Za-z0-9._+()&' -]*)*", folder) \
                or any(part != part.strip() for part in folder.split("/")):
            raise RetroLinkError("Choose a folder inside the storage folder, such as roms/atari")
        first, _, rest = folder.partition("/")
        if first == "nas":
            if rest not in state["nas"]:        # never looked at, as the NAS may be off
                raise RetroLinkError("There is no NAS with that name")
            return
        storage = self.system.path(config.load_config(self.system)["storage"])
        if not (storage / folder).is_dir() or (storage / folder).resolve() != storage.resolve() / folder:
            raise RetroLinkError(f"There is no folder {folder}")

    # -- folder shortcuts ----------------------------------------------------

    def browse(self, path):
        """The folders inside a folder of the storage, for choosing one. Runs as the share user."""
        folder = self.inside_storage(path) if path else self.system.path(self.storage())
        code, output = self.as_user("timeout", "25", "ls", "-1ApL", "--quoting-style=literal", str(folder),
                                    check=False, quiet=True)
        names = [line[:-1] for line in output.splitlines() if line.endswith("/") and not line.startswith(".")]
        if code and not names:
            raise RetroLinkError("That folder can't be opened. If it is on a NAS, check that the NAS is on")
        return sorted(names, key=str.lower)[:2000]

    def storage(self):
        return config.load_config(self.system)["storage"]

    def inside_storage(self, path):
        parts = path.split("/") if isinstance(path, str) and path.isprintable() and len(path) <= 600 else [""]
        if not all(parts) or any(part.startswith(".") or not part for part in parts):
            raise RetroLinkError("Choose a folder inside the storage folder")
        return self.system.path(self.storage()) / path

    def shortcuts(self, state):
        """Links in the top two levels of the storage folder that point elsewhere inside it."""
        root, found = str(self.system.path(self.storage())), []
        skip = {"nas", "cd", "roms", "bios", "saves", "savestates", *LAYOUTS}

        def look(path, deeper):
            try:
                with os.scandir(f"{root}/{path}") as entries:
                    for entry in entries:
                        if not path and entry.name in skip:
                            continue
                        if entry.is_symlink():
                            target = os.readlink(entry.path)
                            if target.startswith(root + "/"):
                                target = target[len(root) + 1:]
                                first, _, rest = target.partition("/")
                                if first == "cd":       # listed as a disc
                                    continue
                                found.append({"path": f"{path}{entry.name}", "target": target,
                                              "missing": first == "nas" and rest.split("/")[0] not in state["nas"]})
                        elif deeper and entry.is_dir(follow_symlinks=False):
                            look(f"{path}{entry.name}/", False)
            except OSError:
                pass

        look("", True)
        return sorted(found, key=lambda item: item["path"].lower())[:500]

    def shortcut_add(self, target, folder, name=""):
        """Show a folder, such as one on a NAS, inside another folder. Nothing is copied."""
        source = self.inside_storage(target)
        name = name or source.name
        for word in (folder, name):
            if not isinstance(word, str) or not re.fullmatch(r"[A-Za-z0-9_][A-Za-z0-9 ._+()&',!-]{0,63}", word) \
                    or word != word.strip():
                raise RetroLinkError("Use letters, digits and spaces for the folder and name")
        if folder in ("nas", "drives", "shares", *LAYOUTS):
            raise RetroLinkError("Choose another folder to show it in")
        if target.split("/")[0] == folder:
            raise RetroLinkError("That folder is already inside there")
        with self.changing():
            place = self.inside_storage(folder)
            if os.path.lexists(place / name):
                raise RetroLinkError(f"{folder} already has something named {name}")
            if place.is_symlink():
                raise RetroLinkError("Choose another folder to show it in")
            if self.as_user("timeout", "25", "test", "-d", str(source), check=False, quiet=True)[0]:
                raise RetroLinkError("That folder can't be opened. If it is on a NAS, check that the NAS is on")
            self.as_user("mkdir", "-p", str(place), quiet=True)
            self.as_user("ln", "-s", str(source), str(place / name), quiet=True)
            self.record(f"{name} now shows in {folder}")
            entry = config.load_state(self.system)["services"].get("netatalk")
        if entry and not entry["settings"].get("links"):
            self.log("Letting Macs follow links between folders")
            self.install("netatalk", {"links": True})

    def shortcut_remove(self, path):
        with self.changing():
            if path not in [item["path"] for item in self.shortcuts(config.load_state(self.system))]:
                raise RetroLinkError("There is no such shortcut")
            # unlink never touches what the link points to
            self.as_user("unlink", str(self.inside_storage(path)), quiet=True)
            self.record(f"Shortcut {path} removed, files kept")

    # -- files --------------------------------------------------------------

    def files(self, path):
        """Everything in one folder of the storage, looked at as the share user."""
        folder = self.inside_storage(path) if path else self.system.path(self.storage())
        code, output = self.as_user("timeout", "25", "find", "-L", str(folder), "-mindepth", "1", "-maxdepth", "1",
                                    "-printf", r"%y\t%s\t%f\0", check=False, quiet=True)
        found = [line.lstrip("\n").split("\t", 2) for line in output.split("\0")]
        found = [item for item in found if len(item) == 3 and not item[2].startswith(".") and item[2].isprintable()]
        if code and not found:
            raise RetroLinkError("That folder can't be opened. If it is on a NAS, check that the NAS is on")
        found.sort(key=lambda item: item[2].lower())
        return {"folders": [name for kind, _, name in found if kind == "d"][:5000],
                "files": [[name, int(size), name.lower().endswith(discs.ENDINGS)]
                          for kind, size, name in found if kind == "f"][:5000]}

    def folder_make(self, path):
        folder = self.inside_storage(path)
        if len(folder.name.encode()) > 200:
            raise RetroLinkError("That name is too long")
        if self.as_user("mkdir", "--", str(folder), check=False, quiet=True)[0]:
            raise RetroLinkError("That folder could not be made. It may exist already, or be on a read-only NAS")

    def upload(self, path, offset, size, data):
        """Add one part of a file. It gets its real name when it is complete, and never replaces another file."""
        target = self.inside_storage(path)
        if not all(isinstance(n, int) and n >= 0 for n in (offset, size)) or len(target.name.encode()) > 200:
            raise RetroLinkError("That file can't be uploaded")
        try:
            data = base64.b64decode(data, validate=True)
        except (TypeError, ValueError):
            raise RetroLinkError("That file can't be uploaded") from None
        if offset + len(data) > size or not data and size:
            raise RetroLinkError("The upload got mixed up, try again")
        if not offset:
            if os.path.lexists(target):
                raise RetroLinkError(f"{target.name} is already there")
            with contextlib.suppress(OSError):
                if shutil.disk_usage(target.parent).free < size + 100_000_000:
                    raise RetroLinkError("There is not enough free space")
        # As the share user, so it can only reach what that user can
        script = ('if [ "$2" = 0 ]; then rm -f -- "$1"; set -C; cat > "$1"; else '
                  '[ "$(stat -c %s -- "$1")" = "$2" ] && cat >> "$1"; fi && '
                  'if [ "$4" = 1 ]; then mv -nT -- "$1" "$3" && [ ! -e "$1" ]; fi')
        part = target.with_name(f".{target.name}.upload")
        code, _ = self.as_user("sh", "-c", script, "sh", str(part), str(offset), str(target),
                               "1" if offset + len(data) == size else "0", input=data, check=False, quiet=True)
        if code:
            self.as_user("rm", "-f", "--", str(part), check=False, quiet=True)
            raise RetroLinkError("The file could not be saved. The folder may be read-only")

    def beside(self, path, ending=""):
        """The full path of a file in the storage, and an unused name next to it."""
        source = self.inside_storage(path)
        target = source.with_name(source.stem + ending)
        if os.path.lexists(target):
            raise RetroLinkError(f"{target.name} is already there")
        part = source.with_name(f".{target.name}.making")
        self.as_user("rm", "-rf", "--", str(part), check=False, quiet=True)
        return source, target, part

    def keep(self, part, target):
        """Give a finished file or folder its real name, unless something took it meanwhile."""
        self.as_user("mv", "-nT", "--", str(part), str(target), check=False, quiet=True)
        if os.path.lexists(part):
            raise RetroLinkError(f"{target.name} could not be saved")

    def unpack(self, path):
        """Unpack an archive into a new folder next to it. The archive stays."""
        if not isinstance(path, str) or not path.lower().endswith(ARCHIVES):
            raise RetroLinkError("That kind of file can't be unpacked here")
        source, target, part = self.beside(path)
        with self.changing():
            self.install_packages(("unar",))
        self.log(f"Unpacking {source.name}")
        try:
            code, _ = self.as_user("timeout", "3600", "unar", "-quiet", "-no-directory", "-force-skip",
                                   "-output-directory", str(part), str(source), check=False)
            if code:
                raise RetroLinkError(f"{source.name} could not be unpacked. It may be damaged, need a password, "
                                     "or be in a folder that is read-only")
            # A link in an archive could point at any file on this server
            self.as_user("find", str(part), "-type", "l", "-delete", quiet=True)
            self.keep(part, target)
        finally:
            self.as_user("rm", "-rf", "--", str(part), check=False, quiet=True)
        self.log(f"The files are in '{target.name}'")
        self.record(f"Unpacked {source.name}")

    # -- recognising games ---------------------------------------------------

    def rom_lists(self):
        """The checksum lists, downloaded once. Returns their folder."""
        source = json.loads((Path(__file__).parent / "data" / "romlists.json").read_text(encoding="utf-8"))
        folder = "/var/cache/retrolink/romlists"
        for entry in source["lists"]:
            path = f"{folder}/{entry['name']}.txt"
            content = self.system.path(path)
            if content.is_file() and hashlib.sha256(content.read_bytes()).hexdigest() == entry["sha256"]:
                continue
            with tempfile.TemporaryDirectory(prefix="retrolink-") as work:
                fetch(Download(f"{source['source']}{quote(entry['name'])}.txt", entry["sha256"]), Path(work) / "list",
                      lambda text: None)
                self.system.write(path, (Path(work) / "list").read_bytes())
            self.log(f"Downloaded the list {entry['name']}")
        self.system.write(f"{folder}/index.json", json.dumps(source))
        return folder

    def rom_check(self, action="check", folder=""):
        """Compare games with the lists of known good ones, 'rename' them, or 'import' new ones into their folders."""
        known = {f for entry in json.loads((Path(__file__).parent / "data" / "romlists.json").read_text(
            encoding="utf-8"))["lists"] for f in entry["folders"]}
        if action not in ("check", "rename", "import") or folder not in {"", *known}:
            raise RetroLinkError("There is no checksum list for that")
        lists = self.rom_lists()
        self.log("Reading the games. A large collection takes a while")
        code, output = self.as_user(
            "nice", "timeout", "21600", "env", f"PYTHONPATH={Path(__file__).parent.parent}", "python3", "-P", "-B", "-m",
            "retrolink.romcheck", action, str(self.system.path(self.storage())), str(self.system.path(lists)), folder,
            check=False, quiet=True)
        try:
            report = json.loads(output.splitlines()[-1])
        except (ValueError, IndexError):
            code = 1
        if code:
            raise RetroLinkError("The games could not be read")
        with self.changing():
            path = "/var/lib/retrolink/romcheck.json"
            saved = self.rom_report()
            if action == "import":
                saved["import"] = {"time": int(time.time()), **report}
                self.record(f"Sorted {report['moved_count']} games into their folders")
            else:
                saved["systems"] = {**({} if not folder else saved.get("systems", {})), **report}
                saved["time"] = int(time.time())
            self.system.write(path, json.dumps(saved), 0o600)
        if action == "import":
            self.log(f"{report['moved_count']} sorted, {len(report['unknown'])} not recognised, "
                     f"{len(report['already'])} already there")
        for name, result in sorted(report.items()) if action != "import" else ():
            self.log(f"{name}: {result['good'] + result['renamed']} good, {result['misnamed_count']} with another name, "
                     f"{result['unknown_count']} not recognised")

    def rom_report(self):
        try:
            return json.loads(self.system.read("/var/lib/retrolink/romcheck.json") or "{}")
        except ValueError:
            return {}

    def squeeze(self, path):
        """Make a CHD from a disc image. The original stays."""
        if not isinstance(path, str) or not path.lower().endswith(CHD_SOURCES):
            raise RetroLinkError("Choose a .cue, .gdi or .iso file")
        source, target, part = self.beside(path, ".chd")
        with self.changing():
            self.install_packages(("mame-tools",))
        dvd = source.suffix.lower() == ".iso" and source.stat().st_size > 900_000_000
        self.log(f"Making {target.name}. A full disc can take several minutes")
        try:
            code, _ = self.as_user("nice", "timeout", "7200", "chdman", "createdvd" if dvd else "createcd",
                                   "-i", str(source), "-o", str(part), check=False, quiet=True)
            if code:
                raise RetroLinkError(f"{source.name} could not be converted. Check that all its .bin files are next to "
                                     "it, and that the folder is not read-only")
            self.keep(part, target)
        finally:
            self.as_user("rm", "-f", "--", str(part), check=False, quiet=True)
        self.log(f"{target.name} is ready. The original is still there")
        self.record(f"Converted {source.name} to CHD")

    def upload_stop(self, path):
        target = self.inside_storage(path)
        self.as_user("rm", "-f", "--", str(target.with_name(f".{target.name}.upload")), check=False, quiet=True)

    # -- discs ---------------------------------------------------------------

    def browse_discs(self, path):
        """Folders and disc images in a folder of the storage."""
        folder = self.inside_storage(path) if path else self.system.path(self.storage())
        code, output = self.as_user("timeout", "25", "ls", "-1ApL", "--quoting-style=literal", str(folder),
                                    check=False, quiet=True)
        names = sorted((n for n in output.splitlines() if not n.startswith(".")), key=str.lower)
        images = [n for n in names if n.lower().endswith(discs.ENDINGS)]
        folders = [n[:-1] for n in names if n.endswith("/") and (path or n != "cd/")]
        if code and not images and not folders:
            raise RetroLinkError("That folder can't be opened. If it is on a NAS, check that the NAS is on")
        return {"folders": folders[:2000], "images": [[n, discs.suggest(n)] for n in images[:2000]]}

    def disc_mount(self, path, name=""):
        """Open a disc image, share what is on it and show it on the DOS drive. The file isn't changed."""
        source = self.inside_storage(path)
        name = (name or discs.suggest(source.name)).upper() if isinstance(name, str) else ""
        if not discs.NAME.fullmatch(name):
            raise RetroLinkError("Use 1 to 8 letters and digits for the disc name")
        if not source.name.lower().endswith(discs.ENDINGS):
            raise RetroLinkError("Choose a disc image, such as an ISO file")
        storage, user = self.storage(), config.load_config(self.system)["user"]
        root = os.path.realpath(self.system.path(storage))
        with self.changing():
            state = config.load_state(self.system)
            if name in state["discs"] or name.lower() in (share.lower() for share in state["shares"]):
                raise RetroLinkError(f"{name} is already in use, choose another name")
            code, start = self.read_start(source)
            filesystem = None if code else discs.kind(start)
            real = os.path.realpath(source)
            if not filesystem or not real.startswith(root + "/"):
                raise RetroLinkError("That file isn't a CD, DVD or floppy image that can be opened")
            files = discs.files(storage, user, name, real, filesystem)
            unit = next(Path(p).name for p in files if p.endswith(".automount")).removesuffix(".automount")
            entry = {"source": path, "unit": unit, "files": sorted(files)}
            self.log(f"Mounting {source.name} as {name}")
            place = self.inside_storage(f"cd/{name}")
            self.as_user("mkdir", "-p", str(place), quiet=True)
            for target, content in files.items():
                self.system.write(target, content)
            try:
                self.system.systemctl("daemon-reload")
                self.system.systemctl("start", f"{unit}.mount", check=False)
                if self.system.unit_state(f"{unit}.mount") != "active":
                    raise RetroLinkError("That disc image could not be opened. It may be damaged")
                self.system.systemctl("stop", f"{unit}.mount")
                self.system.systemctl("enable", "--now", f"{unit}.automount")
            except BaseException:
                self.disc_forget(name, entry)
                raise
            state["discs"][name] = entry
            config.save_state(self.system, state)
            link = self.inside_storage(f"dos/{name}")
            if "etherdfs" in state["services"] and not os.path.lexists(link):
                self.as_user("ln", "-s", str(place), str(link), quiet=True)
            self.record(f"Disc {name} mounted ({source.name})")
        self.share_add(name, f"cd/{name}", smb=True, afp=True, read_only=True)
        self.log(f"{name} is ready")

    def read_start(self, source):
        """The first 64 KiB of a file, read as the share user."""
        code, output = self.as_user("timeout", "25", "sh", "-c", 'head -c 65536 -- "$1" | base64 -w0', "sh",
                                    str(source), check=False, quiet=True)
        try:
            return code, base64.b64decode(output)
        except ValueError:
            return 1, b""

    def disc_forget(self, name, entry):
        # Quiet, as systemd complains about parts that are already gone
        for command in (("disable", "--now", f"{entry['unit']}.automount"), ("stop", f"{entry['unit']}.mount"),
                        ("reset-failed", f"{entry['unit']}.mount")):
            self.system.run("systemctl", *command, check=False, quiet=True)
        for path in entry["files"]:
            self.system.delete(path)
        self.system.systemctl("daemon-reload", check=False)
        link, place = self.inside_storage(f"dos/{name}"), self.inside_storage(f"cd/{name}")
        if link.is_symlink() and os.readlink(link) == str(place):
            self.as_user("unlink", str(link), check=False, quiet=True)
        self.as_user("rmdir", str(place), check=False, quiet=True)     # only works on an empty folder

    def disc_eject(self, name):
        with self.changing():
            state = config.load_state(self.system)
            entry = state["discs"].pop(name, None) if isinstance(name, str) else None
            if not entry:
                raise RetroLinkError("There is no disc with that name")
            if state["shares"].get(name, {}).get("folder") == f"cd/{name}":
                del state["shares"][name]
                self.refresh_shares(state, name)
            self.disc_forget(name, entry)
            config.save_state(self.system, state)
            self.record(f"Disc {name} ejected, its file was kept")

    def share_folders(self):
        """Folders worth offering for a new share."""
        state = config.load_state(self.system)
        storage = self.system.path(config.load_config(self.system)["storage"])

        def inside(path, depth):
            try:
                with os.scandir(storage / path) as entries:
                    names = sorted(e.name for e in entries if e.is_dir(follow_symlinks=False) and e.name[0] != ".")
            except OSError:
                return
            for name in names:
                if not path and name in ("nas", "shares", *LAYOUTS):
                    continue
                yield f"{path}{name}"
                if depth > 1 and (path or name in ("roms", "drives")):
                    yield from inside(f"{path}{name}/", depth - 1)
        return [*(f"nas/{name}" for name in sorted(state["nas"])), *inside("", 3)][:1000]

    def share_add(self, name, folder="", smb=True, afp=True, read_only=False):
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9]([A-Za-z0-9 _-]{0,22}[A-Za-z0-9])?", name):
            raise RetroLinkError("Use 1 to 24 letters, digits, spaces, '-' and '_' for the name")
        with self.changing():
            state = config.load_state(self.system)
            if name.lower() in {"global", "homes", "printers", "retrolink", *LAYOUTS,
                                *(other.lower() for other in state["shares"])}:
                raise RetroLinkError("That name is already in use")
            new = f"shares/{name.lower().replace(' ', '-')}"
            if folder == "/":           # all of it
                folder = ""
            elif folder in ("", new):
                folder = new
                storage = config.load_config(self.system)["storage"]
                self.as_user("mkdir", "-p", self.system.path(f"{storage}/{folder}"), quiet=True)
            if folder:
                self.shared_folder(state, folder)
            state["shares"][name] = {"folder": folder, "smb": smb is True, "afp": afp is True,
                                     "read_only": read_only is True}
            self.refresh_shares(state)
            config.save_state(self.system, state)
            self.record(f"Share {name} created")

    def share_change(self, name, smb, afp, read_only):
        with self.changing():
            state = config.load_state(self.system)
            wanted = {"smb": smb is True, "afp": afp is True, "read_only": read_only is True}
            if name in state["shares"]:
                state["shares"][name].update(wanted)
                if name in state["machine_folders"]:
                    state["machine_folders"][name]["writable"] = not wanted["read_only"]
            elif name == "retrolink" or name in state["layouts"]:
                # Layouts are made of links, which Netatalk can't follow safely
                state["access"][name] = {**wanted, "afp": wanted["afp"] and name == "retrolink"}
            else:
                raise RetroLinkError("There is no share with that name")
            self.refresh_shares(state, name)
            config.save_state(self.system, state)
            title = "Everything" if name == "retrolink" else name
            using = " and ".join(kind for kind, on in (("SMB", smb), ("AFP", afp)) if on)
            self.record(f"Share {title}: {using or 'off'}{', read-only' if read_only else ''}")

    def real_folder(self, folder):
        """Where a folder really is inside the storage, as the way there can lead through a link to a NAS."""
        root = os.path.realpath(self.system.path(self.storage()))
        code, real = self.as_user("timeout", "25", "realpath", "-e", "--", str(self.inside_storage(folder)), check=False, quiet=True)
        if code or self.as_user("timeout", "25", "test", "-d", real, check=False, quiet=True)[0]:
            raise RetroLinkError(f"{folder} can't be opened. If it is on a NAS, check that the NAS is on")
        found = os.path.relpath(real, root)
        if found == "." or found.startswith("..") or found != found.strip() \
                or not re.fullmatch(r"[^\x00-\x1f\x7f%$;#\"\\]{1,400}", found):
            raise RetroLinkError(f"{folder} can't be used. Its name may not contain % $ ; # \" or \\")
        return found

    def unlink_all(self, place):
        """Removes the links in a folder RetroLink made, and the folder if nothing else is in it. Never a file."""
        if place.is_symlink():
            self.as_user("unlink", str(place), quiet=True)
        elif place.is_dir():
            for entry in list(place.iterdir()):
                if entry.is_symlink():
                    self.as_user("unlink", str(entry), quiet=True)
            self.as_user("rmdir", str(place), check=False, quiet=True)

    def link_all(self, place, folders):
        """Shows several folders side by side in one."""
        root, used = self.system.path(self.storage()), set()
        self.as_user("mkdir", "-p", str(place), quiet=True)
        for folder in folders:
            parts = folder.split("/")
            # Two with the same name get the name of the NAS or folder they are in
            name = next(n for n in (parts[-1], f"{parts[-1]} ({parts[1] if parts[0] in ('nas', 'drives') else parts[0]})",
                                    *(f"{parts[-1]} {number}" for number in range(2, 99)))
                        if n.lower() not in used and not os.path.lexists(place / n))
            used.add(name.lower())
            self.as_user("ln", "-s", str(root / folder), str(place / name), quiet=True)

    def machine_folder(self, machine, folders=(), writable=False):
        """Give one kind of machine a share that opens in folders of its choice, or with none take it away again.

        One folder opens directly, several appear side by side. On a DOS PC they are in GAMES on the network drive.
        """
        kind = OWN_FOLDER.get(machine) if isinstance(machine, str) else None
        if kind is None or not isinstance(folders, (list, tuple)) or len(folders) > 20:
            raise RetroLinkError("That machine can't have folders of its own")
        with self.changing():
            state = config.load_state(self.system)
            before = state["machine_folders"].get(machine)
            folders = list(dict.fromkeys(self.real_folder(folder) for folder in folders))
            root = self.system.path(self.storage())
            place = root / "dos" / "GAMES" if kind == "dos" else root / "shares" / machine
            inside = place.relative_to(root).parts
            if any(tuple(folder.split("/"))[:len(inside)] == inside or kind == "dos" and folder == "dos" for folder in folders):
                raise RetroLinkError("Choose the folders themselves, not the place where they are shown together")
            taken = next((name for name in state["shares"] if name.lower() == machine), None) if kind != "dos" else None
            if not before and (taken or kind == "dos" and os.path.lexists(place)):
                raise RetroLinkError("The DOS drive already has a folder GAMES. Rename that one first" if kind == "dos" else
                                     f"You have a share called {taken} already. Remove that one first")
            if before:
                self.unlink_all(place)
            if kind == "dos" and len(folders) == 1:
                self.as_user("mkdir", "-p", str(place.parent), quiet=True)
                self.as_user("ln", "-s", str(root / folders[0]), str(place), quiet=True)
            elif len(folders) > 1:
                self.link_all(place, folders)
            if taken:
                del state["shares"][taken]
            if folders:
                state["machine_folders"][machine] = {"folders": folders, "writable": writable is True}
                if kind != "dos":
                    state["shares"][machine] = {"folder": folders[0] if len(folders) == 1 else f"shares/{machine}",
                                                "smb": kind == "smb", "afp": kind == "afp", "read_only": writable is not True}
            else:
                state["machine_folders"].pop(machine, None)
            if kind != "dos":
                self.refresh_shares(state, machine)
            config.save_state(self.system, state)
            self.record(f"Folders for {machine}: {', '.join(folders) or 'everything'}")
            entry = state["services"].get("netatalk")
        if kind == "afp" and len(folders) > 1 and entry and not entry["settings"].get("links"):
            self.log("Letting Macs follow links between folders")
            self.install("netatalk", {"links": True})

    def share_remove(self, name):
        """Stop sharing a folder. The files stay where they are."""
        with self.changing():
            state = config.load_state(self.system)
            if state["shares"].pop(name, None) is None:
                raise RetroLinkError("There is no share with that name")
            if state["machine_folders"].pop(name, None):
                self.unlink_all(self.system.path(self.storage()) / "shares" / name)
            self.refresh_shares(state, name)
            config.save_state(self.system, state)
            self.record(f"Share {name} removed, files kept")

    # -- another NAS ---------------------------------------------------------

    def nas_shares(self, host, user, password):
        nas.check("x", host, "x")
        nas.credentials(user, password)
        with self.changing():
            self.install_packages(("smbclient", "cifs-utils"))
        self.log(f"Asking {host} for its shared folders")
        found = nas.shares(self.system, host, user, password)
        if not found:
            raise RetroLinkError("That user can't see any shared folders on the NAS")
        return found

    def nas_module(self, *arguments):
        return self.as_user(sys.executable, "-m", "retrolink.nas", *arguments, quiet=True,
                            cwd=Path(__file__).resolve().parents[1])[1]

    def nas_folder(self, name):
        return self.system.path(f"{config.load_config(self.system)['storage']}/nas/{name}")

    def nas_links(self, name, entry):
        links = {f["folder"]: f["system"] for f in entry["folders"] if f["system"]}
        self.nas_module("link", self.system.path(config.load_config(self.system)["storage"]), name,
                        json.dumps(links))

    def nas_scan(self, name, entry):
        """Look through a NAS again, keeping what the user chose for each folder."""
        self.log("Looking for games")
        chosen = {f["folder"]: f["system"] for f in entry["folders"] if f.get("chosen")}
        found = json.loads(self.nas_module("scan", self.nas_folder(name), entry["share"]).splitlines()[-1])
        for folder in found:
            if folder["folder"] in chosen:
                folder.update(system=chosen[folder["folder"]], chosen=True)
        entry["folders"] = found
        self.nas_links(name, entry)
        for folder in found:
            if folder["system"]:
                self.log(f"  {folder['folder'] or entry['share']}: {systems()[folder['system']]['name']}")

    def nas_add(self, name, host, share, user, password, writable=False):
        """Connect a shared folder of a NAS and link the games on it."""
        nas.check(name, host, share)
        secret = nas.credentials(user, password)
        with self.changing():
            state, current = config.load_state(self.system), config.load_config(self.system)
            if name in state["nas"]:
                raise RetroLinkError(f"'{name}' is already in use, choose another short name")
            self.install_packages(("smbclient", "cifs-utils"))
            files = {**nas.files(current["storage"], current["user"], name, host, share, writable is True)}
            automount = next(Path(path).name for path in files if path.endswith(".automount"))
            entry = {"host": host, "share": share, "user": user, "writable": writable is True,
                     "folders": [], "files": sorted(files), "unit": automount.removesuffix(".automount")}
            self.log(f"Connecting to {share} on {host}")
            self.as_user("mkdir", "-p", self.nas_folder(name), quiet=True)
            self.system.write(f"/etc/retrolink/nas-{name}", secret, 0o600)
            for path, content in files.items():
                self.system.write(path, content)
            try:
                self.system.systemctl("daemon-reload")
                self.system.systemctl("start", f"{entry['unit']}.mount", check=False)
                if self.system.unit_state(f"{entry['unit']}.mount") != "active":
                    raise RetroLinkError(self.nas_problem(name, entry, secret))
                self.system.systemctl("stop", f"{entry['unit']}.mount")
                self.system.systemctl("enable", "--now", automount)
                self.nas_scan(name, entry)
            except BaseException:
                self.nas_forget(name, entry)
                raise
            state["nas"][name] = entry
            config.save_state(self.system, state)
            self.log(f"{name} is connected")
            self.record(f"{name.capitalize()} NAS connected ({share} on {host})")
            return name

    def nas_change(self, name, writable):
        """Choose whether devices may change the files on a NAS."""
        with self.changing():
            state, current = config.load_state(self.system), config.load_config(self.system)
            entry = self.nas_entry(state, name)
            files = nas.files(current["storage"], current["user"], name, entry["host"], entry["share"],
                              writable is True)
            before = {path: self.system.read(path) for path in files}
            mount, automount = f"{entry['unit']}.mount", f"{entry['unit']}.automount"
            self.system.systemctl("stop", automount, check=False)
            self.system.systemctl("stop", mount, check=False)
            try:
                if self.system.unit_state(mount) == "active" and self.system.has_systemd():
                    raise RetroLinkError("A device is using the NAS right now. Try again when it has finished")
                for path, content in files.items():
                    self.system.write(path, content)
                self.system.systemctl("daemon-reload")
                self.system.systemctl("start", mount)
                self.system.systemctl("stop", mount)
            except BaseException:
                for path, content in before.items():
                    self.system.write(path, content)
                self.system.systemctl("daemon-reload", check=False)
                raise
            finally:
                self.system.systemctl("start", automount, check=False)
            entry["writable"] = writable is True
            config.save_state(self.system, state)
            self.record(f"{name.capitalize()} NAS: {'devices can change files' if writable is True else 'read-only'}")

    def sync_add(self, device, name):
        with self.changing():
            sync.add(self.system, device, name)
            self.record(f"Save sync: {name.strip()} added")

    def sync_remove(self, device):
        with self.changing():
            sync.remove(self.system, device)
            self.record("Save sync: a device was removed")

    def watch_updates(self, wanted):
        with self.changing():
            state = config.load_state(self.system)
            state["update_check"] = wanted is True
            config.save_state(self.system, state)

    def clear_logs(self, cleared):
        """Hide everything logged so far, or show it again. Nothing is deleted."""
        with self.changing():
            state = config.load_state(self.system)
            state["logs_cleared"] = int(time.time()) if cleared is True else 0
            config.save_state(self.system, state)

    def why_stopped(self):
        """For each installed service that isn't running, the reason in plain words."""
        wanted = self.wanted_units(config.load_config(self.system), config.load_state(self.system))
        found = {}
        for service_id, status in self.statuses().items():
            if status == "running":
                continue
            units = [unit for unit in wanted[service_id] if unit != "avahi-daemon.service"]
            enabled = self.system.run("systemctl", "is-enabled", *units, check=False, quiet=True)[1].split()
            if status == "failed":
                lines = self.system.run("journalctl", *(part for unit in units for part in ("-u", unit)), "-p", "warning",
                                        "-n", "1", "-o", "cat", "--no-pager", check=False, quiet=True)[1].splitlines()
                found[service_id] = f"Stopped working: {lines[-1][:140]}" if lines else "Stopped working, see its log"
            elif status == "starting":
                found[service_id] = "Starting now"
            else:
                found[service_id] = "Installed, but stopped by itself" if "enabled" in enabled \
                    else "Installed, switched off"
        return found

    # -- extra drives --------------------------------------------------------

    def drives_free(self):
        taken = {entry["uuid"] for entry in config.load_state(self.system)["drives"].values()}
        return drives.free(self.system, taken)

    def connections(self):
        """What the storage is connected to, and how: every NAS and extra drive."""
        state, storage = config.load_state(self.system), self.storage()
        now, found = drives.connections(self.system, storage), []
        shortcuts = self.shortcuts(state)

        def space(path):
            code, output = self.as_user("timeout", "4", "stat", "-f", "-c", "%S %b %a", str(self.system.path(path)),
                                        check=False, quiet=True)
            numbers = output.split()
            if code or len(numbers) != 3 or not all(n.isdigit() for n in numbers):
                return None
            block, total, left = map(int, numbers)
            return {"total": block * total, "free": block * left}

        for name, entry in state["nas"].items():
            active = name in now
            found.append({"kind": "nas", "name": name, "from": f"//{entry['host']}/{entry['share']}", "user": entry["user"],
                          "path": f"{storage}/nas/{name}", "writable": entry["writable"], "connected": active,
                          "how": now.get(name, {}).get("protocol") or "SMB", "encrypted": now.get(name, {}).get("encrypted"),
                          "space": space(f"{storage}/nas/{name}") if active else None,
                          "folders": [s["path"] for s in shortcuts if f"{s['target']}/".startswith(f"nas/{name}/")]})
        for name, entry in state["drives"].items():
            active = self.system.unit_state(f"{entry['unit']}.mount") == "active"
            found.append({"kind": "drive", "name": name, "from": entry["model"], "user": "",
                          "path": f"{storage}/drives/{name}", "writable": entry["writable"], "connected": active,
                          "how": entry["fstype"], "encrypted": False,
                          "space": space(f"{storage}/drives/{name}") if active else None,
                          "folders": [s["path"] for s in shortcuts if f"{s['target']}/".startswith(f"drives/{name}/")]})
        return found

    def drive_add(self, device, name, writable=True, prepare=False):
        """Connect a drive as a folder. 'prepare' formats it first, which only works on an empty disk."""
        drives.check_name(name)
        with self.changing():
            state, storage = config.load_state(self.system), self.storage()
            if name in state["drives"]:
                raise RetroLinkError(f"'{name}' is already in use, choose another name")
            found = next((d for d in self.drives_free() if d["device"] == device), None)
            if found is None:
                raise RetroLinkError("That drive isn't available. It may be in use or unplugged")
            if prepare is True:
                self.log(f"Preparing {found['model']}. This can take a few minutes")
                found.update(uuid=drives.prepare(self.system, device), fstype="ext4", state="ready")
            if found["state"] != "ready":
                raise RetroLinkError("That disk has to be prepared first" if found["state"] == "empty" else
                                     "RetroLink can't read what is on that disk, so it leaves it alone")
            account = pwd.getpwnam(config.load_config(self.system)["user"])
            files = drives.files(storage, name, found["uuid"], found["fstype"], writable is True or prepare is True,
                                 account.pw_uid, account.pw_gid)
            unit = Path(next(iter(files))).name.removesuffix(".mount")
            folder = self.system.path(f"{storage}/drives/{name}")
            # Closed while the drive is away, so that nothing lands on the system disk by mistake
            self.as_user("mkdir", "-p", str(folder.parent), quiet=True)
            if not folder.is_dir():
                self.as_user("mkdir", "-m", "555", str(folder), quiet=True)
            if any(folder.iterdir()):
                raise RetroLinkError(f"The folder drives/{name} already has files in it. Choose another name")
            for path, content in files.items():
                self.system.write(path, content)
            try:
                self.system.systemctl("daemon-reload")
                self.system.systemctl("enable", f"{unit}.mount")
                self.system.systemctl("start", f"{unit}.mount")
                if prepare is True:
                    self.system.run("chown", f"{account.pw_uid}:{account.pw_gid}", str(folder), quiet=True)
                    self.system.run("chmod", "2775", str(folder), quiet=True)
            except BaseException:
                self.drive_forget(unit, files)
                self.as_user("rmdir", str(folder), check=False, quiet=True)
                raise
            state["drives"][name] = {"uuid": found["uuid"], "fstype": found["fstype"], "model": found["model"],
                                     "writable": writable is True or prepare is True, "unit": unit, "files": sorted(files)}
            config.save_state(self.system, state)
            self.record(f"Drive {name} connected ({found['model']})")
            if (writable is True or prepare is True) and self.as_user("test", "-w", str(folder), check=False, quiet=True)[0]:
                self.log("Its files belong to another computer's user, so devices can read them but not change them")

    def drive_forget(self, unit, files):
        self.system.systemctl("disable", "--now", f"{unit}.mount", check=False)
        for path in files:
            self.system.delete(path)
        self.system.systemctl("daemon-reload", check=False)
        self.system.systemctl("reset-failed", f"{unit}.mount", check=False)

    def drive_remove(self, name):
        """Disconnect a drive. Its files stay on it."""
        with self.changing():
            state = config.load_state(self.system)
            if not isinstance(name, str) or name not in state["drives"]:
                raise RetroLinkError("There is no drive with that name")
            entry, inside = state["drives"][name], f"drives/{name}"
            using = [share for share, value in state["shares"].items() if f"{value['folder']}/".startswith(f"{inside}/")]
            if using:
                raise RetroLinkError(f"Remove these shares first: {', '.join(using)}")
            if name in state["places"].values():
                raise RetroLinkError("RetroLink keeps folders on this drive. Move them back first, under Settings, Default Storage")
            using = [disc for disc, value in state["discs"].items() if value["source"].startswith(f"{inside}/")]
            if using:
                raise RetroLinkError(f"Eject these discs first: {', '.join(using)}")
            self.system.systemctl("stop", f"{entry['unit']}.mount", check=False)
            if self.system.has_systemd() and self.system.unit_state(f"{entry['unit']}.mount") == "active":
                raise RetroLinkError("A device is using that drive. Try again when it has finished")
            self.drive_forget(entry["unit"], entry["files"])
            self.as_user("rmdir", str(self.system.path(f"{self.storage()}/{inside}")), check=False, quiet=True)
            del state["drives"][name]
            config.save_state(self.system, state)
            self.record(f"Drive {name} disconnected, files kept")
            self.log(f"{name} can be unplugged now. Its files were not changed.")

    # -- where the folders are kept --------------------------------------------

    def folder_move(self, games, drive=""):
        """Keep the games, or everything else, on a connected drive. An empty name brings them back to this server."""
        with self.changing():
            state, current = config.load_state(self.system), config.load_config(self.system)
            base = self.system.path(current["storage"])
            entry = None
            if drive != "":
                entry = state["drives"].get(drive) if isinstance(drive, str) else None
                if not entry:
                    raise RetroLinkError("There is no drive with that name")
                if not entry["writable"] or entry["fstype"] not in drives.OWNED:
                    raise RetroLinkError("That drive can't hold RetroLink's folders. It needs a Linux format such as ext4, and to be writable")
                if self.system.unit_state(f"{entry['unit']}.mount") != "active":
                    raise RetroLinkError("That drive isn't connected now")
            if state["discs"]:
                raise RetroLinkError(f"Eject these discs first: {', '.join(state['discs'])}")
            todo = [f for f in places.folders(base, games is True) if state["places"].get(f, "") != drive]
            if not todo:
                raise RetroLinkError("Those folders are there already")
            away = [f for f in todo if f in state["places"] and not places.mounted(base / f) and self.system.has_systemd()]
            if away:
                raise RetroLinkError(f"The drive with {away[0]} isn't connected now")

            holder = base / "drives" / drive / places.HOME if drive else base
            account = pwd.getpwnam(current["user"])
            if drive:
                if holder.is_symlink():
                    raise RetroLinkError(f"{places.HOME} on that drive is a link, so RetroLink leaves it alone")
                if not holder.exists():
                    holder.mkdir()
                    shutil.chown(holder, account.pw_uid, account.pw_gid)
                    holder.chmod(0o2775)
                taken = [f for f in todo if (holder / f).exists() or (holder / f).is_symlink()]
                if taken:
                    raise RetroLinkError(f"The drive already has a folder {places.HOME}/{taken[0]}. Rename or remove it first")
            need, free = sum(places.size(base / f) for f in todo), shutil.disk_usage(holder).free
            if need + places.SPARE > free:
                raise RetroLinkError(f"There isn't enough room: {need / 1e9:.1f} GB is needed and {free / 1e9:.1f} GB is free")

            title = "Games" if games is True else "Main folder"
            self.log(f"Copying {len(todo)} folder{'s' if len(todo) > 1 else ''}, {need / 1e9:.1f} GB. Your devices can go on until this is done")
            ready = {f: holder / f".retrolink-new-{f}" for f in todo}
            running, moved = [], []
            try:
                for folder, copy in ready.items():
                    self.log(f"  {folder}")
                    places.copy(self.system, base / folder, copy)
                running = [unit for units in self.wanted_units(current, state).values() for unit in units
                           if unit != "avahi-daemon.service" and self.system.unit_state(unit) == "active"]
                self.log("Every file is the same. Changing over, which stops sharing for about a minute")
                if running:
                    self.system.systemctl("stop", *running, check=False)
                for folder, copy in ready.items():
                    if places.listing(base / folder) != places.listing(copy):
                        self.log(f"  {folder} changed meanwhile, copying it again")
                        places.copy(self.system, base / folder, copy)
                for folder, copy in ready.items():
                    self.folder_switch(state, folder, drive, entry, copy)
                    moved.append(folder)
            finally:
                for copy in ready.values():
                    with contextlib.suppress(OSError, RetroLinkError):
                        places.remove(copy)
                if running:         # together, because AppleTalk takes long to start and nobody else should wait for it
                    self.system.systemctl("start", *running, check=False)
                if moved:
                    self.record(f"{title} moved to {drive or 'this server'}")
            self.confirm_running(running)
            self.log("Done. The folders have the same names as before, so your devices need no changes")

    def folder_switch(self, state, folder, drive, entry, copy):
        """Put the copy in the folder's place, and only then remove the original."""
        storage, before = self.storage(), state["places"].get(folder, "")
        base = self.system.path(storage)
        place, aside = base / folder, base / f".retrolink-old-{folder}"
        unit = f"{nas.unit_name(f'{storage}/{folder}')}.mount"
        path = f"/etc/systemd/system/{unit}"
        written, final = self.system.read(path), copy.with_name(folder)
        if os.path.lexists(aside):      # left by a power cut. It may be the only original, so never remove it here
            raise RetroLinkError(f"An earlier move was cut off. Look in {storage}/.retrolink-old-{folder} first: your files may be there")
        if before:
            self.system.systemctl("stop", unit)
            if self.system.has_systemd() and places.mounted(place):
                raise RetroLinkError(f"Something is using {folder}. Try again when it has finished")
        os.rename(place, aside)         # the folder itself, or the empty one that the drive's was mounted on
        try:
            os.rename(copy, final)
            if drive:
                place.mkdir(mode=0o555)         # closed while the drive is away, so nothing lands on this server
                place.chmod(0o555)
                for name, content in places.files(storage, folder, drive, entry["unit"]).items():
                    self.system.write(name, content)
                self.system.systemctl("daemon-reload")
                self.system.systemctl("enable", unit)
                self.system.systemctl("start", unit)
                if self.system.has_systemd() and not places.mounted(place):
                    raise RetroLinkError(f"{folder} could not be opened on the drive")
            else:
                self.system.systemctl("disable", unit, check=False)
                self.system.delete(path)
                self.system.systemctl("daemon-reload", check=False)
            state["places"].pop(folder, None)
            if drive:
                state["places"][folder] = drive
            config.save_state(self.system, state)
        except BaseException:
            self.log(f"That did not work, putting {folder} back")
            if drive:
                self.system.systemctl("disable", "--now", unit, check=False)
            if final != place and final.exists():
                os.rename(final, copy)
            elif final == place and place.exists():
                os.rename(place, copy)
            if place.exists():
                place.rmdir()
            os.rename(aside, place)
            if written is None:
                self.system.delete(path)
            else:
                self.system.write(path, written)
            self.system.systemctl("daemon-reload", check=False)
            if before:
                self.system.systemctl("enable", "--now", unit, check=False)
            raise
        places.remove(aside)
        if before:
            places.remove(base / "drives" / before / places.HOME / folder)
            with contextlib.suppress(OSError):
                (base / "drives" / before / places.HOME).rmdir()

    # -- MiSTer backups ------------------------------------------------------

    MISTER_UNITS = "retrolink-mister"

    def mister_copy(self, name, host, login):
        code, output = self.as_user(
            "timeout", "3600", "env", f"PYTHONPATH={Path(__file__).parent.parent}", "python3", "-P", "-B", "-m",
            "retrolink.misterbackup", str(self.system.path(f"{self.storage()}/backups/mister/{name}")),
            check=False, quiet=True, input=json.dumps({"host": host, **login}))
        try:
            result = json.loads(output.splitlines()[-1])
        except (ValueError, IndexError):
            code = 1
        if code:
            raise RetroLinkError("The backup stopped. The older backups are still there")
        if "error" in result:
            raise RetroLinkError(result["error"])
        return result

    def mister_add(self, name, host, user="root", password="1", now=True):
        """Back up a MiSTer now, and then every day that it is on. Without 'now', it starts the next time it is on."""
        if not isinstance(name, str) or not re.fullmatch(r"[a-z][a-z0-9-]{0,19}", name):
            raise RetroLinkError("The name needs up to 20 lower-case letters, digits and '-', such as arcade")
        if not isinstance(host, str) or not re.fullmatch(r"[A-Za-z0-9][A-Za-z0-9.-]{0,99}", host):
            raise RetroLinkError("Type the MiSTer's address, such as 192.168.1.30")
        if not all(isinstance(word, str) and 0 < len(word) <= 100 and word.isprintable() for word in (user, password)):
            raise RetroLinkError("Type the MiSTer's user name and password")
        login = {"user": user, "password": password}
        result, moment = {"new": False, "files": 0, "copied": 0, "folder": ""}, 0
        if now:
            self.log("Copying saves and settings. Nothing on the MiSTer is changed")
            result, moment = self.mister_copy(name, host, login), int(time.time())
        with self.changing():
            state = config.load_state(self.system)
            self.system.write(f"/etc/retrolink/mister-{name}", json.dumps(login), 0o600)
            state["misters"][name] = {"host": host, "last": moment, "changed": moment, **result}
            config.save_state(self.system, state)
            unit = f"/etc/systemd/system/{self.MISTER_UNITS}"
            self.system.write(f"{unit}.service", "# Written by RetroLink. Changes will be lost.\n[Unit]\n"
                              "Description=RetroLink MiSTer backup\n\n[Service]\nType=oneshot\n"
                              "ExecStart=/usr/bin/retrolink mister-backup --due\n")
            self.system.write(f"{unit}.timer", "# Written by RetroLink. Changes will be lost.\n[Unit]\n"
                              "Description=RetroLink MiSTer backup, when one is due\n\n[Timer]\nOnCalendar=*:0/20\n"
                              "RandomizedDelaySec=60\n\n[Install]\nWantedBy=timers.target\n")
            self.system.systemctl("daemon-reload")
            self.system.systemctl("enable", "--now", f"{self.MISTER_UNITS}.timer")
            if now:
                self.record(f"MiSTer {name} backed up ({result['files']} files)")
        self.log(f"{result['files']} files are in backups/mister/{name}/{result['folder']}" if now else
                 f"{name} is backed up the next time it is on")

    def mister_backup(self, name="", due=False):
        """Back up one MiSTer, or all. With 'due', only those without a backup today, and silently if switched off."""
        misters = config.load_state(self.system)["misters"]
        if name and name not in misters:
            raise RetroLinkError("There is no MiSTer with that name")
        problems = []
        for each in [name] if name else sorted(misters):
            if due and time.time() - misters[each]["last"] < 20 * 3600:
                continue
            try:
                login = json.loads(self.system.read(f"/etc/retrolink/mister-{each}") or "{}")
                result = self.mister_copy(each, misters[each]["host"], login)
            except RetroLinkError as exc:
                problems.append(f"{each}: {exc}")
                continue
            with self.changing():
                state = config.load_state(self.system)
                if each in state["misters"]:
                    state["misters"][each].update(result, last=int(time.time()))
                    if result["new"]:
                        state["misters"][each]["changed"] = int(time.time())
                        self.record(f"MiSTer {each} backed up ({result['copied']} changed files)")
                    config.save_state(self.system, state)
            self.log(f"{each}: {result['copied']} changed files copied" if result["new"] else f"{each}: nothing changed")
        if problems and not due:
            raise RetroLinkError(". ".join(problems))

    def mister_remove(self, name):
        """Stop backing up a MiSTer. The backups stay."""
        with self.changing():
            state = config.load_state(self.system)
            if not isinstance(name, str) or name not in state["misters"]:
                raise RetroLinkError("There is no MiSTer with that name")
            del state["misters"][name]
            self.system.delete(f"/etc/retrolink/mister-{name}")
            if not state["misters"]:
                self.system.systemctl("disable", "--now", f"{self.MISTER_UNITS}.timer", check=False)
                for kind in ("service", "timer"):
                    self.system.delete(f"/etc/systemd/system/{self.MISTER_UNITS}.{kind}")
                self.system.systemctl("daemon-reload", check=False)
            config.save_state(self.system, state)
            self.record(f"MiSTer {name} is no longer backed up")
            self.log(f"The backups are still in backups/mister/{name}")

    def nas_problem(self, name, entry, secret):
        """Why a NAS did not connect, in plain words."""
        code, output = self.system.run(
            "timeout", "25", "smbclient", f"//{entry['host']}/{entry['share']}", "-A",
            self.system.path(f"/etc/retrolink/nas-{name}"), "-m", "SMB3", "-c", "dir", check=False, quiet=True)
        return nas.explain(output) if code else "The NAS answered, but its folder could not be connected"

    def nas_forget(self, name, entry):
        with contextlib.suppress(RetroLinkError):
            self.nas_links(name, {"folders": []})
        for kind in ("automount", "mount"):
            self.system.systemctl("disable", "--now", f"{entry['unit']}.{kind}", check=False)
        for path in (*entry["files"], f"/etc/retrolink/nas-{name}"):
            self.system.delete(path)
        self.system.systemctl("daemon-reload", check=False)
        self.system.systemctl("reset-failed", f"{entry['unit']}.mount", check=False)
        # Only an empty folder can be removed this way, so a NAS that is still connected is safe
        self.as_user("rmdir", self.nas_folder(name), check=False, quiet=True)

    def nas_entry(self, state, name):
        if not isinstance(name, str) or name not in state["nas"]:
            raise RetroLinkError("There is no NAS with that name")
        return state["nas"][name]

    def nas_remove(self, name):
        """Disconnect a NAS. Nothing on it is changed."""
        with self.changing():
            state = config.load_state(self.system)
            entry = self.nas_entry(state, name)
            using = [share for share, value in state["shares"].items() if value["folder"] == f"nas/{name}"]
            if using:
                raise RetroLinkError(f"Remove these shares first: {', '.join(using)}")
            using = [disc for disc, value in state["discs"].items() if value["source"].startswith(f"nas/{name}/")]
            if using:
                raise RetroLinkError(f"Eject these discs first: {', '.join(using)}")
            self.nas_forget(name, entry)
            del state["nas"][name]
            config.save_state(self.system, state)
            self.record(f"{name.capitalize()} NAS disconnected")
            self.log(f"{name} was disconnected. Nothing on it was changed.")

    def nas_refresh(self, name):
        with self.changing():
            state = config.load_state(self.system)
            self.nas_scan(name, self.nas_entry(state, name))
            config.save_state(self.system, state)

    def nas_assign(self, name, folder, system_id):
        """Choose the system for a folder, or '' to leave it out."""
        with self.changing():
            state = config.load_state(self.system)
            entry = self.nas_entry(state, name)
            match = next((f for f in entry["folders"] if f["folder"] == folder), None)
            if match is None or system_id != "" and system_id not in systems():
                raise RetroLinkError("Unknown folder or system")
            match.update(system=system_id, chosen=True)
            self.nas_links(name, entry)
            config.save_state(self.system, state)

    # -- DOS setup disk ------------------------------------------------------

    def dos_disk(self, **options):
        return dosdisk.build(self.system, floppies="ethflop" in config.load_state(self.system)["services"], **options)

    # -- passwords -----------------------------------------------------------

    def samba_has_password(self):
        if not self.system.has("pdbedit"):
            return False
        user = config.load_config(self.system)["user"]
        return self.system.run("pdbedit", "-u", user, check=False, quiet=True)[0] == 0

    def quick_setup(self, devices, password="", keep=(), remove=()):
        """Install everything the chosen devices need, and uninstall what only the devices in 'remove' needed.

        'keep' are devices that are set up already. Services that are there already keep their other settings.
        """
        for names in (devices, keep, remove):
            if not isinstance(names, (list, tuple)) or not all(isinstance(n, str) and n in DEVICES for n in names):
                raise RetroLinkError("Choose at least one device")
        if not devices and not remove or set(remove) & {*devices, *keep}:
            raise RetroLinkError("Choose at least one device")
        before = config.load_state(self.system)
        wanted = {}
        for name in devices:
            for service, settings in DEVICES[name].items():
                wanted.setdefault(service, {}).update(settings)
        if devices and not password and (not before["share_password_set"]
                             or "samba" in wanted and "samba" not in before["services"]):
            raise RetroLinkError("Choose a share password")
        if password:
            self.check_share_password(before, password)
        self.take_away({*devices, *keep}, remove)
        before = config.load_state(self.system)
        both = {*wanted, *before["services"]}
        if {"samba", "netatalk"} <= both:       # keep Mac files whole when PCs use them too
            wanted.setdefault("samba", {})["mac_details"] = True
        failed = []
        for service, settings in wanted.items():
            try:
                try:
                    self.install(service, settings)
                except RetroLinkError as exc:
                    if not settings.get("appletalk"):
                        raise
                    self.log(f"AppleTalk is not available here ({exc}). Continuing without it")
                    self.install(service, {**settings, "appletalk": False})
            except RetroLinkError as exc:
                self.log(f"Error: {exc}")
                failed.append(f"{SERVICES[service].name}: {exc}")
        if "mister" in devices:
            self.set_layout("mister", True)
        if password:
            self.set_share_password(password)
        if failed:
            raise RetroLinkError("Some parts did not work. " + " ".join(failed))
        self.log("Everything is ready")

    def netdrive_disk(self, name, size):
        """Make an empty, formatted disk image for NetDrive."""
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z0-9_-]{1,8}", name):
            raise RetroLinkError("Use up to 8 letters and digits for the name")
        kinds = {"720": ("floppy",), "1440": ("floppy",), "32": ("hd", "FAT16"), "250": ("hd", "FAT16B"),
                 "500": ("hd", "FAT16B"), "2000": ("hd", "FAT16B")}
        if size not in kinds:
            raise RetroLinkError("Choose one of the sizes")
        if "netdrive" not in config.load_state(self.system)["services"]:
            raise RetroLinkError("Install NetDrive first")
        folder, name = f"{self.storage()}/netdrive", name.upper() + ".DSK"
        if os.path.lexists(self.system.path(f"{folder}/{name}")):
            raise RetroLinkError(f"{name} is already there")
        kind, *system = kinds[size]
        if self.as_user(f"{BIN}/netdrive", "create", kind, "-image_dir", folder, size, *system, name,
                        check=False, quiet=True)[0]:
            raise RetroLinkError("The disk could not be made. There may not be enough free space")
        self.record(f"Made the NetDrive disk {name}")

    def take_away(self, staying, leaving):
        """Uninstall services that only the leaving devices used. No files are deleted."""
        needed = {service for name in staying for service in DEVICES[name]}
        for name in leaving:
            if name in config.load_state(self.system)["machine_folders"]:
                self.machine_folder(name)
        if "mister" in leaving and "mister" in config.load_state(self.system)["layouts"]:
            self.set_layout("mister", False)
        for service in sorted({service for name in leaving for service in DEVICES[name]}):
            if service not in config.load_state(self.system)["services"]:
                continue
            if service not in needed:
                self.remove(service)
            elif service == "samba" and OLD_SMB & set(leaving) and not OLD_SMB & set(staying):
                self.install("samba", {"legacy": False})
            else:
                self.log(f"{SERVICES[service].name} stays, as other machines use it")

    def old_protocols_off(self):
        """Switch off SMB1, old Mac logins and FTP. Everything stays installed."""
        services = config.load_state(self.system)["services"]
        if "samba" in services:
            self.install("samba", {"legacy": False})
        if "netatalk" in services:
            self.install("netatalk", {"legacy": False, "appletalk": False})
        if "ftp" in services:
            self.control("ftp", "stop")

    @staticmethod
    def check_share_password(state, password):
        if not isinstance(password, str) or not 6 <= len(password) <= 64 or not password.isascii() \
                or not password.isprintable() or ":" in password:
            raise RetroLinkError("Use 6 to 64 plain letters, digits and symbols, without ':'")
        if any(auth.verify(password, stored) for stored in Engine.web_accounts(state).values()):
            raise RetroLinkError("Use a different password from the web app: "
                                 "old devices send this one unprotected")

    def set_share_password(self, password):
        """Used by SMB, AFP and FTP. Never stored by RetroLink itself."""
        with self.changing():
            state = config.load_state(self.system)
            self.check_share_password(state, password)
            self.store_share_password(state, config.load_config(self.system)["user"], password)

    def tell_password(self, user, password):
        """Gives a user this password on the system and in Samba. Returns whether Samba has it."""
        self.system.run("chpasswd", input=f"{user}:{password}\n", quiet=True)
        if not self.system.has("smbpasswd"):
            return False
        self.system.run("smbpasswd", "-s", "-a", user, input=f"{password}\n{password}\n", quiet=True)
        return True

    def store_share_password(self, state, user, password):
        self.tell_password(user, password)
        state["share_password_set"], state["share_password_time"] = True, int(time.time())
        config.save_state(self.system, state)
        self.log("Share password changed")
        self.record("Share password changed")

    def set_share_login(self, name, password):
        """Change the name devices sign in with, and its password. Files keep their owner."""
        current = config.load_config(self.system)
        old = current["user"]
        if name == old:
            return self.set_share_password(password)
        if not isinstance(name, str):
            raise RetroLinkError("Enter a user name")
        config.validate({**current, "user": name})
        with contextlib.suppress(KeyError):
            pwd.getpwnam(name)
            raise RetroLinkError(f"This server already has a user called '{name}'. Choose another name")
        with self.changing():
            state = config.load_state(self.system)
            self.check_share_password(state, password)
            if state["discs"]:
                raise RetroLinkError(f"Eject these discs first: {', '.join(state['discs'])}")
            running = [unit for units in self.wanted_units(current, state).values() for unit in units
                       if unit != "avahi-daemon.service" and self.system.unit_state(unit) == "active"]
            connections = [entry["unit"] for entry in state["nas"].values()]
            undo, renamed = [], []
            self.log(f"Changing the sign-in name from {old} to {name}")
            try:
                # A user can only be renamed while nothing runs under that name
                for unit in (*running, *(f"{c}.{kind}" for c in connections for kind in ("automount", "mount"))):
                    self.system.systemctl("stop", unit, check=False)
                for command in (("usermod", "-l"), ("groupmod", "-n")):
                    self.system.run(*command, name, old, quiet=True)
                    renamed.append(command)
                config.save_config(self.system, {**current, "user": name})
                for service_id, entry in state["services"].items():
                    service = self.service(service_id)
                    ctx = self.context(self.saved_settings(service, entry), state)
                    undo += self.put_files({path: content for path, content in service.files(ctx).items()
                                            if path in entry["files"]}, state)
                for nas_name, entry in state["nas"].items():
                    for path, content in nas.files(current["storage"], name, nas_name, entry["host"], entry["share"],
                                                   entry["writable"]).items():
                        undo.append((path, self.system.read(path), 0o644))
                        self.system.write(path, content)
                if self.system.has("smbpasswd"):
                    self.system.run("pdbedit", "-x", "-u", old, check=False, quiet=True)
                self.store_share_password(state, name, password)
                self.record(f"Devices now sign in as {name}")
            except BaseException:
                self.log("That did not work, putting the previous name back")
                self.undo_files(undo)
                config.save_config(self.system, current)
                for command in reversed(renamed):
                    self.system.run(*command, old, name, check=False, quiet=True)
                raise
            finally:
                self.system.systemctl("daemon-reload", check=False)
                for unit in (*(f"{c}.automount" for c in connections), *running):
                    self.system.systemctl("start", unit, check=False)
            self.confirm_running(running)

    # -- more sign-ins for devices ---------------------------------------------

    def share_user_save(self, name, password="", writable=True):
        """Add a sign-in for devices, or change one. An empty password keeps the one it has."""
        current = config.load_config(self.system)
        if not isinstance(name, str) or not config.USER_PATTERN.fullmatch(name):
            raise RetroLinkError("Use small letters, digits, '-' and '_' for the user name, starting with a letter")
        if name == current["user"]:
            raise RetroLinkError(f"'{name}' is the main sign-in already")
        with self.changing():
            state = config.load_state(self.system)
            entry = state["share_users"].get(name)
            if password or not entry:
                self.check_share_password(state, password)
            if not entry:
                if len(state["share_users"]) >= 50:
                    raise RetroLinkError("There are too many sign-ins")
                # Never touch a user that belongs to the system
                with contextlib.suppress(KeyError):
                    pwd.getpwnam(name)
                    raise RetroLinkError(f"This server already has a user called '{name}'. Choose another name")
            changed_access = entry and entry["writable"] != (writable is True)
            # Those who may change files are in the group that owns them. Others can only read
            group = current["user"] if writable is True else "nogroup"
            try:
                if not entry:
                    self.system.run("useradd", "--system", "--no-user-group", "--gid", group, "--no-create-home", "--home-dir",
                                    current["storage"], "--shell", "/usr/sbin/nologin", "--comment", "RetroLink device", name,
                                    quiet=True)
                elif changed_access:
                    self.system.run("usermod", "--gid", group, name, quiet=True)
                new = {**(entry or {"samba": False, "time": 0}), "writable": writable is True}
                if password:
                    new.update(samba=self.tell_password(name, password), time=int(time.time()))
                state["share_users"][name] = new
                self.refresh_shares(state)
            except BaseException:
                if not entry:
                    self.system.run("pdbedit", "-x", "-u", name, check=False, quiet=True)
                    self.system.run("userdel", name, check=False, quiet=True)
                elif changed_access:
                    self.system.run("usermod", "--gid", current["user"] if entry["writable"] else "nogroup", name,
                                    check=False, quiet=True)
                raise
            config.save_state(self.system, state)
            if entry:
                self.disconnect(name)
            self.record(f"Sign-in changed: {name}" if entry else f"Sign-in added: {name}")

    def share_user_remove(self, name):
        """Remove a sign-in. What it put on the server stays, and belongs to the main sign-in from then on."""
        with self.changing():
            state, current = config.load_state(self.system), config.load_config(self.system)
            if not isinstance(name, str) or name not in state["share_users"]:
                raise RetroLinkError("There is no such sign-in")
            del state["share_users"][name]
            self.refresh_shares(state)
            self.disconnect(name)
            base = self.system.path(current["storage"])
            self.system.run("find", str(base), *(str(base / folder) for folder in state["places"]), "-xdev", "-user", name,
                            "-exec", "chown", "-h", f"{current['user']}:", "{}", "+", check=False, quiet=True)
            if self.system.has("pdbedit"):
                self.system.run("pdbedit", "-x", "-u", name, check=False, quiet=True)
            self.system.run("userdel", name, quiet=True)
            config.save_state(self.system, state)
            self.record(f"Sign-in removed: {name}")

    def disconnect(self, name):
        """Ends the connections of one extra sign-in, so that a change counts at once."""
        if self.system.has("smbstatus"):
            with contextlib.suppress(ValueError, AttributeError, KeyError, TypeError):
                found = json.loads(self.system.run("smbstatus", "--json", check=False, quiet=True)[1])
                for session in found.get("sessions", {}).values():
                    if session["username"] == name:
                        self.system.run("kill", str(int(session["server_id"]["pid"])), check=False, quiet=True)
        self.system.run("pkill", "-u", name, check=False, quiet=True)      # AFP and FTP run as that user

    # -- sign-ins for the web app ----------------------------------------------

    @staticmethod
    def web_accounts(state):
        return {state["web_user"]: state["web_password"],
                **{name: entry["password"] for name, entry in state["web_users"].items()}}

    @staticmethod
    def check_web_user(state, name, but=None):
        if not isinstance(name, str) or not config.WEB_USER_PATTERN.fullmatch(name):
            raise RetroLinkError("The user name needs 1 to 32 letters, digits, '.', '_', '@' or '-'")
        if any(name.casefold() == other.casefold() for other in Engine.web_accounts(state) if other != but):
            raise RetroLinkError(f"There is already a user called '{name}'")

    @staticmethod
    def check_web_password(password):
        if not isinstance(password, str) or not 10 <= len(password) <= 128:
            raise RetroLinkError("The web password must have 10 to 128 characters")

    def web_user_add(self, name, password):
        with self.changing():
            state = config.load_state(self.system)
            self.check_web_user(state, name)
            self.check_web_password(password)
            if len(state["web_users"]) >= 50:
                raise RetroLinkError("There are too many users")
            state["web_users"][name] = {"password": auth.hash_password(password), "time": int(time.time())}
            config.save_state(self.system, state)
            self.record(f"Web user added: {name}")

    def web_user_change(self, name, new_name, password=""):
        """Change the name of a web user, and the password unless it is empty."""
        with self.changing():
            state = config.load_state(self.system)
            if name not in self.web_accounts(state):
                raise RetroLinkError("There is no such user")
            self.check_web_user(state, new_name, but=name)
            if password:
                self.check_web_password(password)
            fresh = {"password": auth.hash_password(password), "time": int(time.time())} if password else {}
            if name == state["web_user"]:
                state["web_user"] = new_name
                state.update({f"web_password{'_time' if key == 'time' else ''}": value for key, value in fresh.items()})
            else:
                state["web_users"][new_name] = {**state["web_users"].pop(name), **fresh}
            config.save_state(self.system, state)
            self.record(f"Web password changed: {new_name}" if password else f"Web user name changed: {new_name}")

    def web_user_remove(self, name):
        with self.changing():
            state = config.load_state(self.system)
            if not isinstance(name, str) or state["web_users"].pop(name, None) is None:
                raise RetroLinkError("There is no such user, or it is the main one, which can't be removed")
            config.save_state(self.system, state)
            self.record(f"Web user removed: {name}")

    def sign_ins(self, current, state):
        """Who can sign in, for devices and for the web app. Holds no passwords."""
        samba = "samba" in state["services"]
        return {"share_users": [{"name": current["user"], "main": True, "writable": True, "time": state["share_password_time"],
                                 "ready": state["share_password_set"]}] + [
                    {"name": name, "main": False, "writable": entry["writable"], "time": entry["time"],
                     "ready": bool(entry["samba"] or not samba)} for name, entry in sorted(state["share_users"].items())],
                "web_users": [{"name": state["web_user"], "main": True, "time": state["web_password_time"]}] + [
                    {"name": name, "main": False, "time": entry["time"]} for name, entry in sorted(state["web_users"].items())]}

    def date_passwords(self):
        """Finds out when the passwords were changed before RetroLink kept that itself."""
        state = config.load_state(self.system)
        for key, text in (("share_password_time", "Share password changed"), ("web_password_time", "Web password changed")):
            if state[key]:
                continue
            for line in (self.system.read("/var/lib/retrolink/activity.log") or b"").decode(errors="replace").splitlines():
                with contextlib.suppress(ValueError, KeyError, TypeError):
                    entry = json.loads(line)
                    if entry["text"] == text:
                        state[key] = int(entry["time"])
        config.save_state(self.system, state)

    def set_web_user(self, name):
        with self.changing():
            state = config.load_state(self.system)
            self.check_web_user(state, name, but=state["web_user"])
            if name != state["web_user"]:
                state["web_user"] = name
                config.save_state(self.system, state)
                self.record("Web user name changed")

    def set_web_password(self, password):
        self.check_web_password(password)
        with self.changing():
            state = config.load_state(self.system)
            state["web_password"], state["web_password_time"] = auth.hash_password(password), int(time.time())
            config.save_state(self.system, state)
            self.record("Web password changed")

    # -- information ---------------------------------------------------------

    def overview(self):
        current, state = config.load_config(self.system), config.load_state(self.system)
        address = ip_address()
        hostname = socket.gethostname().split(".")[0]
        words = {"host": hostname, "ip": address, "user": current["user"], "storage": current["storage"]}
        wanted = self.wanted_units(current, state)
        active = self.system.unit_states(sorted({u for units in wanted.values() for u in units}))
        services = []
        for service in SERVICES.values():
            entry = state["services"].get(service.id)
            settings = self.saved_settings(service, entry)
            units = {unit: active[unit] for unit in wanted.get(service.id, ())}
            services.append({
                "id": service.id, "name": service.name, "summary": service.summary,
                "group": service.group, "ports": list(service.ports), "insecure": service.insecure,
                "help": service.help.format(**words), "installed": bool(entry), "units": units,
                "title": service.title, "protocol": service.protocol,
                "status": self.status(units.values()) if entry else "not installed",
                "layouts": list(service.layouts),
                "settings": [{"key": s.key, "label": s.label, "type": s.type, "help": s.help,
                              "choices": list(interfaces() if s.type == "interface" else s.choices),
                              "optional": s.type == "text" and s.default == "",
                              "value": settings[s.key]}
                             for s in service.settings],
            })
        legacy = state["services"].get("samba", {}).get("settings", {}).get("legacy", False)
        layouts = [{"id": x.id, "name": x.name, "summary": x.summary,
                    "enabled": x.id in state["layouts"],
                    "used_by": [SERVICES[s].name for s in state["services"]
                                if x.id in SERVICES[s].layouts],
                    "note": "To use this over SMB, turn on 'Support old devices' in Windows file sharing."
                            if x.needs_legacy and not legacy else ""} for x in LAYOUTS.values()]
        storage = self.system.path(current["storage"])
        disk = None
        if storage.is_dir():
            usage = shutil.disk_usage(storage)
            disk = {"total": usage.total, "used": usage.total - usage.free, "free": usage.free}
        return {"version": __version__, "hostname": hostname, "ip": address, "storage": current["storage"],
                "discs": [{"name": name, "source": e["source"]} for name, e in sorted(state["discs"].items())],
                "nas": [{"name": name, **{k: e[k] for k in ("host", "share", "user", "writable", "folders")},
                         "connected": self.system.unit_state(f"{e['unit']}.mount") == "active"}
                        for name, e in sorted(state["nas"].items())],
                "shares": [vars(share) for share in self.shares(state)],
                "misters": [{"name": name, **entry} for name, entry in sorted(state["misters"].items())],
                "logs_cleared": state["logs_cleared"], "update_check": state["update_check"],
                "machine_folders": state["machine_folders"], "places": state["places"], "own_folder": sorted(OWN_FOLDER),
                "user": current["user"], "web_user": state["web_user"], "disk": disk, **self.sign_ins(current, state),
                "services": services, "layouts": layouts,
                "share_password_set": state["share_password_set"] and (
                    "samba" not in state["services"] or self.samba_has_password())}

    def renew_units(self, names):
        """After an update: the units of RetroLink's own services, as this version writes them."""
        state = config.load_state(self.system)
        for name in names:
            if name in state["services"] and name in SERVICES:
                service, entry = SERVICES[name], state["services"][name]
                ctx = self.context(self.saved_settings(service, entry), state)
                for path, content in service.files(ctx).items():
                    if path.endswith(".service") and path in entry["files"] and self.system.read(path) != content.encode():
                        self.system.write(path, content)

    def wanted_units(self, current, state):
        """The systemd units each installed service should have running."""
        found = {}
        for service_id, entry in state["services"].items():
            service = SERVICES[service_id]
            ctx = Context(current["storage"], current["user"], "", self.saved_settings(service, entry))
            found[service_id] = [unit for unit, wanted in service.units(ctx).items() if wanted]
        return found

    @staticmethod
    def status(states):
        # The shared avahi-daemon keeps running when a service is stopped, so look for any that isn't
        states = set(states)
        return "running" if states == {"active"} else "unknown" if "unknown" in states else \
            "failed" if "failed" in states else "starting" if "activating" in states else "stopped"

    def statuses(self):
        """Just the state of each installed service, for frequent updates."""
        wanted = self.wanted_units(config.load_config(self.system), config.load_state(self.system))
        active = self.system.unit_states(sorted({u for units in wanted.values() for u in units}))
        return {service: self.status(active[u] for u in units) for service, units in wanted.items()}

    @staticmethod
    def saved_settings(service, entry):
        saved = entry["settings"] if entry else {}
        return {s.key: saved.get(s.key, s.default) for s in service.settings}

    def logs(self, service_id, lines=200):
        if service_id == "retrolink":
            return self.system.run("journalctl", "-u", "retrolink", "-u", "retrolink-web", "-n", str(lines),
                                   "--no-pager", "-o", "short", check=False, quiet=True)[1]
        service = self.service(service_id)
        entry = config.load_state(self.system)["services"].get(service_id)
        if not entry:
            raise RetroLinkError(f"{service.name} is not installed")
        if not self.system.has_systemd():
            return "systemd is not running, so there are no logs"
        units = service.units(self.context(self.saved_settings(service, entry)))
        arguments = [part for unit in units for part in ("-u", unit)]
        return self.system.run("journalctl", *arguments, "-n", str(lines), "--no-pager",
                               "-o", "short", check=False, quiet=True)[1]


def ip_address():
    """The address other devices would use. Sends no traffic."""
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        try:
            probe.connect(("192.0.2.1", 9))
            return probe.getsockname()[0]
        except OSError:
            return "127.0.0.1"
