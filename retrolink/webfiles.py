"""Read-only web pages of the storage folder, plain enough for the oldest web browsers.

No scripts, styles or encryption, and HTTP/1.0. Runs as the share user and never writes anything.
"""

import csv
import html
import io
import json
import mimetypes
import os
import re
import socket
import sys
import threading
import time
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

BUSY = threading.BoundedSemaphore(32)
LIMIT = 5000        # entries on one page


# SidecarTridge, a cartridge for the Atari ST, reads its catalogs from /sidecart
CARTS, FLOPPIES = "roms/atari/st/cart", "roms/atari/st/flop"
CART_KB, CART_LIMIT = 129, 4096     # the cartridge's own limits
_catalogs = {}


def _files(root, folder, endings):
    """(path inside the folder, size, age) of the files with these endings. Links may lead to a NAS."""
    start, seen, found = f"{root}/{folder}", set(), []
    for here, folders, names in os.walk(start, followlinks=True):
        real = os.path.realpath(here)
        if real in seen or not f"{real}/".startswith(f"{root}/") or len(found) > 50000:
            folders.clear()
            continue
        seen.add(real)
        folders[:] = sorted(name for name in folders if name[0] not in ".@#")
        for name in sorted(names, key=str.lower):
            if name[0] != "." and name.lower().endswith(endings) and name.isprintable():
                try:
                    info = os.stat(f"{here}/{name}")
                except OSError:
                    continue
                found.append((os.path.relpath(f"{here}/{name}", start), info.st_size, info.st_mtime))
    return found


def catalog(root, name):
    """roms.csv, roms.json or db/<letter>.csv, made from the files that are there. None for anything else."""
    letter = re.fullmatch(r"db/([a-z0-9_])\.csv", name)
    if name not in ("roms.csv", "roms.json") and not letter:
        return None
    kind = FLOPPIES if letter else CARTS
    made, files = _catalogs.get((root, kind), (0, []))
    if not made or time.monotonic() - made > 30:
        files = _files(root, kind, (".st", ".msa", ".stx") if letter else (".img", ".rom", ".stc", ".bin"))
        _catalogs[root, kind] = (time.monotonic(), files)
    out = io.StringIO()
    if letter:
        rows = sorted(files, key=lambda file: -file[2])[:50] if letter[1] == "_" else [
            file for file in files if os.path.basename(file[0])[0].lower() == letter[1]]
        write = csv.writer(out, delimiter=";", quoting=csv.QUOTE_ALL, lineterminator="\n")
        for path, _, _ in rows:
            title = os.path.splitext(os.path.basename(path))[0].replace(";", ",").replace('"', "'")
            write.writerow([title, "0", "", "", "RetroLink", f"floppies/{urllib.parse.quote(path)}"])
        return out.getvalue()
    rows = []
    for path, length, _ in files:
        link, kilobytes = f"carts/{urllib.parse.quote(path)}", -(-length // 1024)
        if 0 < kilobytes <= CART_KB and len(f"carts/{path}".encode()) < 128:
            rows.append((link, os.path.splitext(os.path.basename(path))[0], os.path.dirname(path), "", kilobytes))
    if name == "roms.json":
        return json.dumps([dict(zip(("url", "name", "description", "tags", "size_kb"), row, strict=True))
                           for row in rows[:CART_LIMIT]])
    write = csv.writer(out, quoting=csv.QUOTE_ALL, lineterminator="\n")
    write.writerow(["URL", "Name", "Description", "Tags", "Size (KB)"])
    write.writerows(rows[:CART_LIMIT])
    return out.getvalue()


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
            if parts[:1] == ["sidecart"]:
                if (text := catalog(self.server.root, "/".join(parts[1:]))) is not None:
                    self.text(text, "application/json" if parts[-1].endswith("json") else "text/csv", body)
                    return
                place = {"carts": CARTS, "floppies": FLOPPIES}.get(parts[1] if len(parts) > 2 else "")
                path = os.path.realpath(os.path.join(self.server.root, place, *parts[2:])) if path and place else None
                if path and not path.startswith(self.server.root + "/"):
                    path = None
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

    def text(self, text, kind, body):
        content = text.encode("utf-8", "replace")
        self.send_response(200)
        self.send_header("Content-Type", kind)
        self.send_header("Content-Length", str(len(content)))
        self.end_headers()
        if body:
            self.wfile.write(content)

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
