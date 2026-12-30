"""Installs, changes and removes services. All of it runs as root."""

import contextlib
import fcntl
import os
import pwd
import shutil
import socket
import sys
import tempfile
import time
from pathlib import Path

from . import auth, config
from .layouts import LAYOUTS
from .services import SERVICES
from .services.base import Context, interfaces
from .system import RetroLinkError, System

LOCK = "/run/lock/retrolink.lock"
POLICY = "/usr/sbin/policy-rc.d"


class Engine:
    def __init__(self, system=None):
        self.system = system or System()

    @property
    def log(self):
        return self.system.log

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

    def context(self, settings, layouts):
        current = config.load_config(self.system)
        return Context(current["storage"], current["user"], socket.gethostname().split(".")[0],
                       settings, tuple(sorted(layouts)))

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
            ctx = self.context(clean, layouts)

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
                for unit, wanted in service.units(ctx).items():
                    if saved and wanted:
                        self.system.systemctl("restart", unit, check=False)
                    elif not saved:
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
            ctx = self.context(self.clean(service, {}, entry["settings"]), state["layouts"])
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
                self.context(self.clean(service, {}, entry["settings"]), ())).items() if wanted]
            for unit in units:
                if unit != "avahi-daemon.service":
                    self.system.systemctl(action, unit)
            if action != "stop":
                self.confirm_running(units)

    def refresh_shares(self, state):
        """Rewrite the Samba shares after the layouts change."""
        entry = state["services"].get("samba")
        if not entry:
            return
        samba = self.service("samba")
        ctx = self.context(self.clean(samba, {}, entry["settings"]), state["layouts"])
        undo = self.put_files(samba.files(ctx), state)
        try:
            samba.check(self.system, ctx)
            self.system.systemctl("reload-or-restart", "smbd.service")
        except RetroLinkError:
            self.undo_files(undo)
            raise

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

    # -- passwords -----------------------------------------------------------

    def samba_has_password(self):
        if not self.system.has("pdbedit"):
            return False
        user = config.load_config(self.system)["user"]
        return self.system.run("pdbedit", "-u", user, check=False, quiet=True)[0] == 0

    def set_share_password(self, password):
        """Used by SMB, AFP and FTP. Never stored by RetroLink itself."""
        if not isinstance(password, str) or not 6 <= len(password) <= 64 or not password.isascii() \
                or not password.isprintable() or ":" in password:
            raise RetroLinkError("Use 6 to 64 plain letters, digits and symbols, without ':'")
        with self.changing():
            state = config.load_state(self.system)
            if auth.verify(password, state["web_password"]):
                raise RetroLinkError("Use a different password from the web app: "
                                     "old devices send this one unprotected")
            user = config.load_config(self.system)["user"]
            self.system.run("chpasswd", input=f"{user}:{password}\n", quiet=True)
            if self.system.has("smbpasswd"):
                self.system.run("smbpasswd", "-s", "-a", user,
                                input=f"{password}\n{password}\n", quiet=True)
            state["share_password_set"] = True
            config.save_state(self.system, state)
            self.log("Share password changed")

    def set_web_password(self, password):
        if not isinstance(password, str) or not 10 <= len(password) <= 128:
            raise RetroLinkError("The web password must have 10 to 128 characters")
        with self.changing():
            state = config.load_state(self.system)
            state["web_password"] = auth.hash_password(password)
            config.save_state(self.system, state)

    # -- information ---------------------------------------------------------

    def overview(self):
        current, state = config.load_config(self.system), config.load_state(self.system)
        address = ip_address()
        hostname = socket.gethostname().split(".")[0]
        words = {"host": hostname, "ip": address, "user": current["user"]}
        services = []
        for service in SERVICES.values():
            entry = state["services"].get(service.id)
            settings = self.saved_settings(service, entry)
            units = {}
            if entry:
                ctx = Context(current["storage"], current["user"], hostname, settings)
                units = {unit: self.system.unit_state(unit)
                         for unit, wanted in service.units(ctx).items() if wanted}
            states = set(units.values())
            services.append({
                "id": service.id, "name": service.name, "summary": service.summary,
                "group": service.group, "ports": list(service.ports), "insecure": service.insecure,
                "help": service.help.format(**words), "installed": bool(entry), "units": units,
                "status": "not installed" if not entry else
                          "running" if states == {"active"} else
                          "unknown" if "unknown" in states else
                          "failed" if "failed" in states else "stopped",
                "layouts": list(service.layouts),
                "settings": [{"key": s.key, "label": s.label, "type": s.type, "help": s.help,
                              "choices": list(interfaces() if s.type == "interface" else s.choices), "value": settings[s.key]}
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
        return {"hostname": hostname, "ip": address, "storage": current["storage"],
                "user": current["user"], "disk": disk, "services": services, "layouts": layouts,
                "share_password_set": state["share_password_set"] and (
                    "samba" not in state["services"] or self.samba_has_password())}

    @staticmethod
    def saved_settings(service, entry):
        saved = entry["settings"] if entry else {}
        return {s.key: saved.get(s.key, s.default) for s in service.settings}

    def logs(self, service_id, lines=100):
        service = self.service(service_id)
        entry = config.load_state(self.system)["services"].get(service_id)
        if not entry:
            raise RetroLinkError(f"{service.name} is not installed")
        if not self.system.has_systemd():
            return "systemd is not running, so there are no logs"
        units = service.units(self.context(self.saved_settings(service, entry), ()))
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
