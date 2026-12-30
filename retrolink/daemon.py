"""The root half of the web app.

Listens on a Unix socket that only the web process can open, and only answers
the fixed list of methods below. Everything but 'login' needs a session token,
so a break-in to the web process alone does not give control of the machine.
"""

import base64
import json
import os
import shutil
import socketserver
import threading
import time

from . import auth, config, dosdisk, manage, nas, sync
from .engine import Engine
from .layouts import systems
from .monitor import Monitor, record
from .system import RetroLinkError, System

SOCKET = "/run/retrolink/api.sock"
MAX_REQUEST = 8 * 1024 * 1024       # an upload arrives in parts of 2 MiB


class Job:
    """One long-running change. Its log is kept until the next one starts."""

    def __init__(self, title):
        self.title, self.lines, self.status, self.error = title, [], "running", ""
        self.result = None
        self.id = time.time_ns()

    def log(self, line):
        self.lines.append(str(line))
        del self.lines[:-2000]

    def describe(self):
        return {"id": str(self.id), "title": self.title, "status": self.status,
                "error": self.error, "result": self.result, "log": "\n".join(self.lines)}


class Api:
    def __init__(self, engine_for=lambda log: Engine(System(log=log))):
        self.engine_for = engine_for
        self.engine = engine_for(lambda line: None)
        self.sessions = auth.Sessions(system=self.engine.system,
                                      accounts=Engine.web_accounts(config.load_state(self.engine.system)))
        self.job, self.lock = None, threading.Lock()
        self.monitor = Monitor(self.engine.system)

    def start(self, title, action):
        with self.lock:
            if self.job and self.job.status == "running":
                raise RetroLinkError(f"Still busy: {self.job.title}")
            job = self.job = Job(title)

        def work():
            try:
                job.result = action(self.engine_for(job.log))
                job.status = "done"
            except RetroLinkError as exc:
                job.error, job.status = str(exc), "failed"
            except Exception as exc:    # keep the service alive, but show the cause
                job.error, job.status = f"Unexpected problem: {exc!r}", "failed"
            if job.status == "failed":
                record(self.engine.system, f"{title}: {job.error}", "bad")
        threading.Thread(target=work, daemon=True).start()
        return job.describe()

    def call(self, method, params, token):
        if not isinstance(params, dict):
            raise RetroLinkError("Bad request")
        if method == "login":
            state = config.load_state(self.engine.system)
            remember = params.get("remember") is True
            found = self.sessions.login(params.get("user"), params.get("password"),
                                        Engine.web_accounts(state), remember)
            if not found:
                raise RetroLinkError("Wrong user name or password, or too many attempts. Wait a moment and try again.")
            return {"token": found, "remember": remember}
        if not self.sessions.valid(token):
            raise PermissionError
        handler = getattr(self, f"do_{method}", None) if isinstance(method, str) else None
        if handler is None:
            raise RetroLinkError("Unknown request")
        try:
            return handler(token=token, **params)
        except TypeError:
            raise RetroLinkError("Bad request") from None

    # -- methods the web app can use -------------------------------------------

    def do_logout(self, token):
        self.sessions.logout(token)

    def do_overview(self, token):
        return {**self.engine.overview(), "signed_in": self.sessions.user(token)}

    def do_live(self, token):
        return {**self.monitor.describe(), "statuses": self.engine.statuses()}

    def do_usage(self, token):
        return self.monitor.daily()

    def do_device_save(self, token, key, name, kind):
        self.monitor.name_device(key, name, kind)

    def do_device_add(self, token, address, name, kind):
        self.monitor.add_device(address, name, kind)

    def do_storage(self, token):
        return {**self.monitor.storage(), "connections": self.engine.connections(), "free": self.engine.drives_free()}

    def do_drive_add(self, token, device, name, writable, prepare):
        return self.start("Preparing the disk" if prepare is True else "Connecting the drive",
                          lambda engine: engine.drive_add(device, name, writable is True, prepare is True))

    def do_folder_move(self, token, games, drive):
        return self.start("Moving the games" if games is True else "Moving the main folder",
                          lambda engine: engine.folder_move(games is True, drive))

    def do_drive_remove(self, token, name):
        return self.start("Disconnecting the drive", lambda engine: engine.drive_remove(name))

    def do_measure(self, token):
        self.monitor.look_again.set()

    def do_check_drives(self, token):
        def work(engine):
            with engine.changing():
                engine.install_packages(("smartmontools",))
            self.monitor.drives = self.monitor.read_drives()
        return self.start("Turning on drive health checks", work)

    def do_system(self, token):
        return manage.information(self.engine.system)

    def do_timezones(self, token):
        return manage.timezones()

    def do_system_save(self, token, hostname, timezone, port):
        return self.start("Saving settings", lambda engine: manage.save(engine, hostname, timezone, port))

    def do_restart(self, token):
        return self.start("Restarting the server", manage.restart)

    def do_updates(self, token):
        return self.start("Checking for updates", manage.updates)

    def do_updates_install(self, token):
        return self.start("Installing updates", manage.install_updates)

    def do_backup(self, token):
        return manage.backup(self.engine, self.monitor.devices)

    def do_restore(self, token, backup):
        return self.start("Restoring settings", lambda engine: manage.restore(engine, self.monitor, backup))

    def do_network(self, token):
        return {**manage.network(self.engine.system), "stopped": self.engine.why_stopped()}

    def do_diagnose(self, token):
        return self.start("Running diagnostics", manage.diagnose)

    def do_log_entries(self, token, hours):
        return manage.log_entries(self.engine, hours)

    def do_update_check(self, token):
        self.monitor.updates.check()
        return self.monitor.updates.describe()

    def do_update_watch(self, token, wanted):
        self.engine.watch_updates(wanted)
        if wanted is not True:
            self.monitor.updates.latest = ""

    def do_log_clear(self, token, cleared):
        self.engine.clear_logs(cleared is True)

    def do_sign_out_everyone(self, token):
        self.sessions.logout()

    def do_files(self, token):
        return self.monitor.files()

    def do_share_folders(self, token):
        return self.engine.share_folders()

    def do_share_add(self, token, name, folder, smb, afp, read_only):
        return self.start("Creating the share", lambda engine: engine.share_add(name, folder, smb, afp, read_only))

    def do_machine_folder(self, token, machine, folders, writable):
        return self.start("Changing the folders", lambda engine: engine.machine_folder(machine, folders, writable))

    def do_share_change(self, token, name, smb, afp, read_only):
        return self.start("Changing the share", lambda engine: engine.share_change(name, smb, afp, read_only))

    def do_share_remove(self, token, name):
        return self.start("Removing the share", lambda engine: engine.share_remove(name))

    def do_device_forget(self, token, key):
        self.monitor.forget_device(key)

    def do_job(self, token):
        return self.job.describe() if self.job else None

    def do_browse(self, token, path):
        return self.engine.browse(path)

    def do_folder(self, token, path):
        return self.engine.files(path)

    def do_sync_status(self, token):
        return sync.status(self.engine.system)

    def do_sync_code(self, token):
        return sync.picture(self.engine.system)

    def do_sync_add(self, token, device, name):
        self.engine.sync_add(device, name)

    def do_sync_remove(self, token, device):
        self.engine.sync_remove(device)

    def do_netdrive_disk(self, token, name, size):
        self.engine.netdrive_disk(name, size)

    def do_rom_check(self, token, action, folder):
        title = {"rename": "Renaming games", "import": "Sorting games"}.get(action, "Checking games")
        return self.start(title, lambda engine: engine.rom_check(action, folder))

    def do_rom_report(self, token):
        return self.engine.rom_report()

    def do_unpack(self, token, path):
        return self.start("Unpacking", lambda engine: engine.unpack(path))

    def do_squeeze(self, token, path):
        return self.start("Converting to CHD", lambda engine: engine.squeeze(path))

    def do_folder_make(self, token, path):
        self.engine.folder_make(path)

    def do_upload(self, token, path, offset, size, data):
        self.engine.upload(path, offset, size, data)

    def do_upload_stop(self, token, path):
        self.engine.upload_stop(path)

    def do_old_protocols_off(self, token):
        return self.start("Turning off old protocols", lambda engine: engine.old_protocols_off())

    def do_browse_discs(self, token, path):
        return self.engine.browse_discs(path)

    def do_disc_mount(self, token, path, name):
        return self.start("Mounting the disc", lambda engine: engine.disc_mount(path, name))

    def do_disc_eject(self, token, name):
        return self.start("Ejecting the disc", lambda engine: engine.disc_eject(name))

    def do_shortcuts(self, token):
        return self.engine.shortcuts(config.load_state(self.engine.system))

    def do_shortcut_add(self, token, target, folder, name):
        return self.start("Adding the shortcut", lambda engine: engine.shortcut_add(target, folder, name))

    def do_shortcut_remove(self, token, path):
        return self.start("Removing the shortcut", lambda engine: engine.shortcut_remove(path))

    def do_quick_setup(self, token, devices, password, keep=(), remove=()):
        return self.start("Setting everything up", lambda engine: engine.quick_setup(devices, password, keep, remove))

    def do_install(self, token, service, settings):
        if not isinstance(settings, dict):
            raise RetroLinkError("Bad request")
        name = self.engine.service(service).name
        return self.start(f"Setting up {name}", lambda engine: engine.install(service, settings))

    def do_remove(self, token, service):
        name = self.engine.service(service).name
        return self.start(f"Removing {name}", lambda engine: engine.remove(service))

    def do_control(self, token, service, action):
        name = self.engine.service(service).name
        return self.start(f"{str(action).title()} {name}", lambda engine: engine.control(service, action))

    def do_layout(self, token, layout, enabled):
        name = self.engine.layout(layout).name
        return self.start(f"Updating folders for {name}",
                          lambda engine: engine.set_layout(layout, enabled is True))

    def do_nas_find(self, token):
        return nas.find()

    def do_nas_shares(self, token, host, user, password):
        return self.start("Looking at the NAS", lambda engine: engine.nas_shares(host, user, password))

    def do_mister_add(self, token, name, host, user, password):
        return self.start("Backing up the MiSTer", lambda engine: engine.mister_add(name, host, user, password))

    def do_mister_backup(self, token, name):
        return self.start("Backing up the MiSTer", lambda engine: engine.mister_backup(name))

    def do_mister_remove(self, token, name):
        return self.start("Removing the MiSTer", lambda engine: engine.mister_remove(name))

    def do_nas_add(self, token, name, host, share, user, password, writable):
        return self.start("Connecting the NAS",
                          lambda engine: engine.nas_add(name, host, share, user, password, writable is True))

    def do_nas_refresh(self, token, name):
        return self.start("Looking for games", lambda engine: engine.nas_refresh(name))

    def do_nas_remove(self, token, name):
        return self.start("Disconnecting the NAS", lambda engine: engine.nas_remove(name))

    def do_nas_change(self, token, name, writable):
        return self.start("Changing the NAS", lambda engine: engine.nas_change(name, writable is True))

    def do_nas_assign(self, token, name, folder, system):
        self.engine.nas_assign(name, folder, system)

    def do_systems(self, token):
        return {key: info["name"] for key, info in systems().items()}

    def do_dos_cards(self, token):
        return [{"id": key, "name": name, "asks": "{irq}" in arguments}
                for key, (name, _, arguments) in dosdisk.CARDS.items()]

    def do_dos_disk(self, token, card, drive, size, irq, io):
        image = self.engine.dos_disk(card=card, drive=drive, size=size, irq=irq, io=io)
        return base64.b64encode(image).decode()

    def do_logs(self, token, service):
        return self.engine.logs(service)

    def do_share_password(self, token, password):
        self.engine.set_share_password(password)

    def do_share_login(self, token, user, password):
        return self.start("Changing the share sign-in", lambda engine: engine.set_share_login(user, password))

    def do_web_login(self, token, current, user, password):
        """Change how to sign in here. An empty password keeps the one there is."""
        name = self.confirm_it_is_you(token, current)
        self.engine.web_user_change(name, user, password)
        self.sessions.logout_user(name)

    def confirm_it_is_you(self, token, current):
        name = self.sessions.user(token)
        if not auth.verify(current, Engine.web_accounts(config.load_state(self.engine.system)).get(name)):
            raise RetroLinkError("Your current password is wrong")
        return name

    def do_web_user_add(self, token, current, user, password):
        self.confirm_it_is_you(token, current)
        self.engine.web_user_add(user, password)

    def do_web_user_password(self, token, current, user, password):
        """Give someone else a new password, when they forgot theirs."""
        if user == self.confirm_it_is_you(token, current) or not password:
            raise RetroLinkError("Enter a new password for someone else")
        self.engine.web_user_change(user, user, password)
        self.sessions.logout_user(user)

    def do_web_user_remove(self, token, user):
        if user == self.sessions.user(token):
            raise RetroLinkError("You can't remove yourself")
        self.engine.web_user_remove(user)
        self.sessions.logout_user(user)

    def do_share_user_save(self, token, user, password, writable):
        self.engine.share_user_save(user, password, writable)

    def do_share_user_remove(self, token, user):
        return self.start(f"Removing {str(user)[:32]}", lambda engine: engine.share_user_remove(user))


class Handler(socketserver.StreamRequestHandler):
    timeout = 30

    def handle(self):
        try:
            line = self.rfile.readline(MAX_REQUEST + 1)
            request = json.loads(line) if len(line) <= MAX_REQUEST else None
            if not isinstance(request, dict):
                raise RetroLinkError("Bad request")
            result = self.server.api.call(request.get("method"), request.get("params") or {},
                                          request.get("token"))
            reply = {"result": result}
        except PermissionError:
            reply = {"error": "Please sign in", "signed_out": True}
        except RetroLinkError as exc:
            reply = {"error": str(exc)}
        except (ValueError, TimeoutError):
            reply = {"error": "Bad request"}
        except Exception as exc:
            print(f"Unexpected problem: {exc!r}", flush=True)
            reply = {"error": "Something went wrong, see 'journalctl -u retrolink'"}
        self.wfile.write(json.dumps(reply).encode() + b"\n")


class Server(socketserver.ThreadingUnixStreamServer):
    daemon_threads = True

    def __init__(self, path, api, group=config.WEB_GROUP):
        self.api = api
        if os.path.exists(path):
            os.unlink(path)
        old = os.umask(0o177)
        try:
            super().__init__(path, Handler)
        finally:
            os.umask(old)
        if group:
            shutil.chown(path, group=group)
            os.chmod(path, 0o660)


def main():
    api = Api()
    for work in (api.monitor.run, api.monitor.run_slowly, api.monitor.listen):
        threading.Thread(target=work, daemon=True).start()
    Server(SOCKET, api).serve_forever()
