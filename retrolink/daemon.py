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

from . import auth, config, dosdisk, nas
from .engine import Engine
from .layouts import systems
from .system import RetroLinkError, System

SOCKET = "/run/retrolink/api.sock"
WEB_GROUP = "retrolink-web"
MAX_REQUEST = 64 * 1024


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
        self.sessions = auth.Sessions()
        self.job, self.lock = None, threading.Lock()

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
        threading.Thread(target=work, daemon=True).start()
        return job.describe()

    def call(self, method, params, token):
        if not isinstance(params, dict):
            raise RetroLinkError("Bad request")
        if method == "login":
            stored = config.load_state(self.engine.system)["web_password"]
            found = self.sessions.login(params.get("password"), stored)
            if not found:
                raise RetroLinkError("Wrong password, or too many attempts. Wait a moment and try again.")
            return {"token": found}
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
        return self.engine.overview()

    def do_job(self, token):
        return self.job.describe() if self.job else None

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

    def do_nas_add(self, token, name, host, share, user, password, writable):
        return self.start("Connecting the NAS",
                          lambda engine: engine.nas_add(name, host, share, user, password, writable is True))

    def do_nas_refresh(self, token, name):
        return self.start("Looking for games", lambda engine: engine.nas_refresh(name))

    def do_nas_remove(self, token, name):
        return self.start("Disconnecting the NAS", lambda engine: engine.nas_remove(name))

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

    def do_web_password(self, token, current, password):
        if not auth.verify(current, config.load_state(self.engine.system)["web_password"]):
            raise RetroLinkError("The current password is wrong")
        self.engine.set_web_password(password)
        self.sessions.logout()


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

    def __init__(self, path, api, group=WEB_GROUP):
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
    Server(SOCKET, Api()).serve_forever()
