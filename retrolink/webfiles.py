"""Read-only web pages of the storage folder, plain enough for the oldest web browsers.

No scripts, styles or encryption, and HTTP/1.0. Runs as the share user and never writes anything.
"""

import html
import mimetypes
import os
import socket
import sys
import threading
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BUSY = threading.BoundedSemaphore(32)
LIMIT = 5000        # entries on one page


def size(count):
    for unit in ("bytes", "KB", "MB"):
        if count < 1000:
            return f"{count:.0f} {unit}"
        count /= 1000
    return f"{count:.1f} GB"


class Handler(BaseHTTPRequestHandler):
    server_version, sys_version, timeout = "RetroLink", "", 60

    def do_GET(self):
        self.answer(True)

    def do_HEAD(self):
        self.answer(False)

    def find(self):
        """The real path that was asked for, or None. Hidden files and anything outside are never found."""
        asked = urllib.parse.unquote(urllib.parse.urlsplit(self.path).path, errors="surrogateescape")
        parts = [part for part in asked.split("/") if part]
        if "\0" in asked or any(part.startswith(".") for part in parts):
            return None, parts
        real, root = os.path.realpath(os.path.join(self.server.root, *parts)), self.server.root
        return (real if real == root or real.startswith(root + "/") else None), parts

    def answer(self, body):
        if not BUSY.acquire(timeout=20):
            self.send_error(503)
            return
        try:
            path, parts = self.find()
            if path and os.path.isdir(path):
                self.folder(path, parts, body)
            elif path and os.path.isfile(path):
                self.file(path, body)
            else:
                self.send_error(404, "There is no such file")
        except (ConnectionError, TimeoutError):
            self.close_connection = True
        except OSError:
            self.send_error(404, "That file can't be read")
        finally:
            BUSY.release()

    def file(self, path, body):
        with open(path, "rb") as source:
            length = os.fstat(source.fileno()).st_size
            self.send_response(200)
            kind = mimetypes.guess_type(path)[0] or "application/octet-stream"
            # Pages and scripts someone put in the folder are offered as downloads, not run
            safe = kind.startswith(("image/", "audio/")) and "svg" not in kind or kind == "text/plain"
            self.send_header("Content-Type", kind if safe else "application/octet-stream")
            self.send_header("Content-Length", str(length))
            self.end_headers()
            if body and length:
                self.connection.sendfile(source, count=length)

    def folder(self, path, parts, body):
        folders, files = [], []
        with os.scandir(path) as entries:
            for entry in entries:
                if entry.name.startswith("."):
                    continue
                try:
                    if entry.is_dir():
                        folders.append((entry.name, None))
                    elif entry.is_file():
                        files.append((entry.name, entry.stat().st_size))
                except OSError:
                    continue
        rows = sorted(folders, key=lambda x: x[0].lower()) + sorted(files, key=lambda x: x[0].lower())
        base = "/" + "".join(urllib.parse.quote(p, errors="surrogateescape") + "/" for p in parts)
        title = html.escape("RetroLink" if not parts else "/".join(parts))
        lines = [f"<html><head><title>{title}</title></head><body><h1>{title}</h1><hr>"]
        if parts:
            up = "/" + "".join(urllib.parse.quote(p, errors="surrogateescape") + "/" for p in parts[:-1])
            lines.append(f'<p><a href="{up}">Back</a></p>')
        lines.append("<ul>")
        for name, length in rows[:LIMIT]:
            link = base + urllib.parse.quote(name, errors="surrogateescape") + ("/" if length is None else "")
            note = "/" if length is None else f" ({size(length)})"
            lines.append(f'<li><a href="{link}">{html.escape(name)}</a>{note}</li>')
        lines.append("</ul>")
        if not rows:
            lines.append("<p>This folder is empty.</p>")
        if len(rows) > LIMIT:
            lines.append(f"<p>Only the first {LIMIT} are shown.</p>")
        lines.append("<hr></body></html>\n")
        page = "\n".join(lines).encode("utf-8", "replace").decode().encode("ascii", "xmlcharrefreplace")
        self.send_response(200)
        self.send_header("Content-Type", "text/html")
        self.send_header("Content-Length", str(len(page)))
        self.end_headers()
        if body:
            self.wfile.write(page)

    def log_message(self, text, *values):
        print(self.client_address[0], (text % values).encode("ascii", "backslashreplace").decode(), flush=True)


class Server(ThreadingHTTPServer):
    daemon_threads = True

    def __init__(self, address, root):
        self.root = os.path.realpath(root)
        super().__init__(address, Handler)

    def handle_error(self, request, client_address):
        pass        # old browsers often hang up early


def main():
    port, root = int(sys.argv[1]), sys.argv[2]
    Server.address_family = socket.AF_INET
    Server(("", port), root).serve_forever()


if __name__ == "__main__":
    main()
