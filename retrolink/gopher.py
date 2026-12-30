"""A read-only Gopher server for the storage folder, for computers from before the web."""

import os
import socket
import socketserver
import sys
import threading

BUSY = threading.BoundedSemaphore(32)
LIMIT = 5000
KINDS = {".txt": "0", ".nfo": "0", ".diz": "0", ".me": "0", ".gif": "g", ".hqx": "4", ".jpg": "I", ".jpeg": "I",
         ".png": "I", ".bmp": "I"}


def kind(name):
    return KINDS.get(os.path.splitext(name)[1].lower(), "9")


class Handler(socketserver.StreamRequestHandler):
    timeout = 30

    def handle(self):
        if not BUSY.acquire(timeout=20):
            return
        try:
            asked = self.rfile.readline(1024).split(b"\t")[0].strip(b"\r\n")
            self.answer(asked.decode("utf-8", "surrogateescape"))
        except OSError:
            pass        # the visitor hung up, or a file can't be read
        finally:
            BUSY.release()

    def answer(self, asked):
        parts, root = [part for part in asked.split("/") if part], self.server.root
        if "\0" in asked or any(part.startswith(".") for part in parts):
            return self.missing()
        real = os.path.realpath(os.path.join(root, *parts))
        if real != root and not real.startswith(root + "/"):
            return self.missing()
        if os.path.isdir(real):
            return self.folder(real, parts)
        if not os.path.isfile(real):
            return self.missing()
        with open(real, "rb") as source:
            if kind(real) == "0":
                for line in source:
                    line = line.rstrip(b"\r\n")
                    self.wfile.write((b"." if line.startswith(b".") else b"") + line + b"\r\n")
                self.wfile.write(b".\r\n")
            else:
                self.connection.sendfile(source)

    def missing(self):
        self.wfile.write(b"3There is no such file\t\tnone\t0\r\n.\r\n")

    def folder(self, path, parts):
        host, port = self.connection.getsockname()[:2]
        folders, files = [], []
        with os.scandir(path) as entries:
            for entry in entries:
                if entry.name.startswith(".") or not entry.name.isprintable():
                    continue
                try:
                    (folders if entry.is_dir() else files).append(entry.name)
                except OSError:
                    continue
        lines = [f"i{'/'.join(parts) or 'RetroLink'}\t\tnone\t0", "i\t\tnone\t0"]
        base = "/" + "".join(part + "/" for part in parts)
        for name, letter in ([(name, "1") for name in sorted(folders, key=str.lower)]
                             + [(name, kind(name)) for name in sorted(files, key=str.lower)])[:LIMIT]:
            lines.append(f"{letter}{name}\t{base}{name}\t{host}\t{port}")
        self.wfile.write("".join(line + "\r\n" for line in [*lines, "."]).encode("utf-8", "surrogateescape"))


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = allow_reuse_address = True
    address_family = socket.AF_INET

    def __init__(self, address, root):
        self.root = os.path.realpath(root)
        super().__init__(address, Handler)

    def handle_error(self, request, client_address):
        pass


if __name__ == "__main__":
    Server(("", int(sys.argv[1])), sys.argv[2]).serve_forever()
