"""The unprivileged half of the web app: static files and a relay to the daemon."""

import json
import socket
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path

from .auth import REMEMBERED
from .daemon import MAX_REQUEST, SOCKET

STATIC = Path(__file__).parent / "static"
PAGES = {"/": ("index.html", "text/html; charset=utf-8"),
         "/app.js": ("app.js", "text/javascript; charset=utf-8"),
         "/logo.svg": ("logo.svg", "image/svg+xml"),
         "/icons.js": ("icons.js", "text/javascript; charset=utf-8"),
         "/pixels.js": ("pixels.js", "text/javascript; charset=utf-8"),
         "/graphs.js": ("graphs.js", "text/javascript; charset=utf-8"),
         "/startup.js": ("startup.js", "text/javascript; charset=utf-8"),
         "/style.css": ("style.css", "text/css; charset=utf-8"),
         "/icon.svg": ("icon.svg", "image/svg+xml")}
PAGES |= {f"/img/{file.name}": (f"img/{file.name}", "image/webp") for file in (STATIC / "img").glob("*.webp")}
PAGES |= {f"/fonts/{file.name}": (f"fonts/{file.name}", "font/woff2") for file in (STATIC / "fonts").glob("*.woff2")}
COOKIE = "retrolink"


def ask(path, message):
    with socket.socket(socket.AF_UNIX, socket.SOCK_STREAM) as connection:
        connection.settimeout(60)
        connection.connect(path)
        connection.sendall(json.dumps(message).encode() + b"\n")
        with connection.makefile("rb") as reply:
            return json.loads(reply.readline())


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version = "RetroLink", ""
    timeout = 30

    def reply(self, status, body, kind="application/json", cookie=None):
        body = body if isinstance(body, bytes) else json.dumps(body).encode()
        self.send_response(status)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Cache-Control", "no-store")
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("X-Frame-Options", "DENY")
        self.send_header("Referrer-Policy", "no-referrer")
        self.send_header("Content-Security-Policy",
                         "default-src 'none'; script-src 'self'; style-src 'self'; img-src 'self'; font-src 'self'; "
                         "connect-src 'self'; base-uri 'none'; form-action 'none'; frame-ancestors 'none'")
        if cookie is not None:
            self.send_header("Set-Cookie", cookie)
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self):
        page = PAGES.get(self.path.split("?")[0])
        if not page:
            return self.reply(404, {"error": "Not found"})
        self.reply(200, (STATIC / page[0]).read_bytes(), page[1])

    def token(self):
        try:
            found = SimpleCookie(self.headers.get("Cookie", "")).get(COOKIE)
        except CookieError:
            return ""
        return found.value if found else ""

    def do_POST(self):
        # Only our own page may call the API: other sites can't send this content
        # type without permission, and a browser always reports the real origin.
        origin = self.headers.get("Origin")
        if self.path != "/api" or self.headers.get("Content-Type") != "application/json" \
                or (origin and origin.split("://")[-1] != self.headers.get("Host")):
            return self.reply(403, {"error": "Not allowed"})
        try:
            length = int(self.headers.get("Content-Length", ""))
            # Only uploads are large, and they need a session
            if not 0 < length < (MAX_REQUEST // 2 if self.token() else 32768):
                raise ValueError
            request = json.loads(self.rfile.read(length))
            message = {"method": request["method"], "params": request.get("params") or {},
                       "token": self.token()}
        except (ValueError, KeyError, TypeError, AttributeError):
            return self.reply(400, {"error": "Bad request"})
        try:
            answer = ask(self.server.socket_path, message)
        except (OSError, ValueError):
            return self.reply(502, {"error": "The RetroLink service is not running"})
        cookie = None
        if message["method"] == "login" and "result" in answer:
            token = answer["result"].pop("token")
            cookie = f"{COOKIE}={token}; HttpOnly; SameSite=Strict; Path=/"
            if answer["result"].pop("remember"):
                cookie += f"; Max-Age={REMEMBERED}"
        elif message["method"] == "logout":
            cookie = f"{COOKIE}=; HttpOnly; SameSite=Strict; Path=/; Max-Age=0"
        self.reply(401 if answer.get("signed_out") else 400 if "error" in answer else 200, answer,
                   cookie=cookie)

    def log_message(self, *args):
        pass


def serve(port, socket_path=SOCKET, host="0.0.0.0"):
    server = ThreadingHTTPServer((host, port), Handler)
    server.daemon_threads = True
    server.socket_path = socket_path
    return server
