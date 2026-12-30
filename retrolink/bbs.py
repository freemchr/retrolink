"""A small BBS over telnet: look through the storage folder with a terminal program, and download with X, Y or ZMODEM.

    python3 -m retrolink.bbs PORT FOLDER NAME [uploads]

The transfers themselves are done by Debian's lrzsz.
"""

import contextlib
import json
import os
import re
import select
import shutil
import signal
import socket
import socketserver
import subprocess
import sys
import tempfile
import textwrap
import threading
import time

from .dialup import BINARY, DO, ECHO, GO_AHEAD, IAC, WILL, Telnet

NODES = 16
IDLE, LIMIT, PAGE, LARGEST = 600, 5000, 16, 256 << 20
TEXT = (".txt", ".nfo", ".diz", ".me", ".asc", ".doc", ".1st")
SEND = {"Z": ("ZMODEM", ("sz", "-b")), "Y": ("YMODEM", ("sb", "-b")), "K": ("XMODEM-1K", ("sx", "-b", "-k")), "X": ("XMODEM", ("sx", "-b"))}
RECEIVE = {"Z": ("ZMODEM", ("rz", "-b")), "Y": ("YMODEM", ("rb", "-b")), "X": ("XMODEM", ("rx", "-b"))}
UNSAFE = set('/\\:*?"<>|')

# Colours are marked inside the text and become codes for the caller's screen, or nothing. File names can't contain the mark
MARK = re.compile("\x01(.)")
GREY, WHITE, RED, GREEN, YELLOW, BLUE, CYAN, TEAL, SOLID, HOLLOW = (f"\x01{letter}" for letter in "awrgybctSH")
ANSI = {"a": b"0;37", "w": b"1;37", "r": b"1;31", "g": b"1;32", "y": b"1;33", "b": b"1;34", "c": b"1;36", "t": b"0;36"}
PETSCII = {"a": 155, "w": 5, "r": 150, "g": 153, "y": 158, "b": 154, "c": 159, "t": 154, "S": 18, "H": 146}

# Frames and shading for screens that have them: DOS and SyncTERM in their own code page, today's terminals in UTF-8
SIMPLE = str.maketrans("╔╗╚╝═║╡╞░▒▓█", "++++-|[]:=##")
PETSCII_FRAME = dict(zip("╔╗╚╝═║╡╞░▒▓█|_", (176, 174, 173, 189, 192, 221, 32, 32, 166, 166, 166, 166, 221, 45), strict=True))
SHADOW = """
██████╗ ███████╗████████╗██████╗  ██████╗ ██╗     ██╗███╗   ██╗██╗  ██╗
██╔══██╗██╔════╝╚══██╔══╝██╔══██╗██╔═══██╗██║     ██║████╗  ██║██║ ██╔╝
██████╔╝█████╗     ██║   ██████╔╝██║   ██║██║     ██║██╔██╗ ██║█████╔╝
██╔══██╗██╔══╝     ██║   ██╔══██╗██║   ██║██║     ██║██║╚██╗██║██╔═██╗
██║  ██║███████╗   ██║   ██║  ██║╚██████╔╝███████╗██║██║ ╚████║██║  ██╗
╚═╝  ╚═╝╚══════╝   ╚═╝   ╚═╝  ╚═╝ ╚═════╝ ╚══════╝╚═╝╚═╝  ╚═══╝╚═╝  ╚═╝""".splitlines()[1:]
WIDE = r"""
    ____       __             __    _       __
   / __ \___  / /__________  / /   (_)___  / /__
  / /_/ / _ \/ __/ ___/ __ \/ /   / / __ \/ //_/
 / _, _/  __/ /_/ /  / /_/ / /___/ / / / / ,<
/_/ |_|\___/\__/_/   \____/_____/_/_/ /_/_/|_|""".splitlines()[1:]
NARROW = r"""
 ___     _           _    _      _
| _ \___| |_ _ _ ___| |  (_)_ _ | |__
|   / -_)  _| '_/ _ \ |__| | ' \| / /
|_|_\___|\__|_| \___/____|_|_||_|_\_\
""".splitlines()[1:]
BLOCKS = """
### ### ### ### ### #   ### #  # # #
# # #    #  # # # # #    #  ## # # #
##  ##   #  ##  # # #    #  # ## ##
# # #    #  # # # # #    #  #  # # #
# # ###  #  # # ### ### ### #  # # #""".splitlines()[1:]


class HungUp(Exception):
    pass


def size(count):
    for unit in ("B", "K", "M"):
        if count < 1000:
            return f"{count:.0f}{unit}"
        count /= 1024
    return f"{count:.1f}G"


def stamp(when):
    return time.strftime("%d %b %Y %H:%M", time.localtime(when))


class Callers:
    """Who called, how often and when. Kept in a file if there is a place for it."""

    def __init__(self, folder=None):
        self.path, self.lock = folder and os.path.join(folder, "callers.json"), threading.Lock()
        self.total, self.known = 0, {}
        with contextlib.suppress(OSError, ValueError, KeyError, TypeError, AttributeError):
            with open(self.path or os.devnull) as source:
                saved = json.load(source)
            self.known = {key: (str(name), int(calls), int(when)) for key, (name, calls, when) in saved["known"].items()}
            self.total = int(saved["total"])

    def called(self, name):
        """Notes a call. Returns how many there were, when the last one was, and the other callers."""
        with self.lock:
            others = self.recent(1, name.lower())
            _, calls, last = self.known.get(name.lower(), (name, 0, 0))
            self.known[name.lower()] = (name, calls + 1, int(time.time()))
            self.total += 1
            for key in sorted(self.known, key=lambda key: self.known[key][2])[:-200]:
                del self.known[key]
            if self.path:
                with contextlib.suppress(OSError):
                    with open(self.path + ".new", "w") as target:
                        json.dump({"total": self.total, "known": self.known}, target)
                    os.replace(self.path + ".new", self.path)
            return calls + 1, last, others

    def recent(self, count, leave_out=None):
        found = [(name, when) for key, (name, _, when) in self.known.items() if key != leave_out]
        return sorted(found, key=lambda item: -item[1])[:count]

    def latest(self, count):
        with self.lock:
            return self.recent(count)


class Caller(socketserver.BaseRequestHandler):
    width, petscii, ansi, charset = 80, False, False, "ascii"

    # -- the line ------------------------------------------------------------

    def send(self, data):
        self.request.sendall(self.telnet.send(data))

    def read(self, patience=IDLE):
        """What was typed, or b"" when nothing was in time."""
        end = time.monotonic() + patience
        while (left := end - time.monotonic()) > 0:
            if not select.select([self.request], [], [], left)[0]:
                break
            data = self.request.recv(4096)
            if not data:
                raise HungUp
            text, answer = self.telnet.receive(data)
            if answer:
                self.request.sendall(answer)
            if text:
                return text
        return b""

    def say(self, text="", end="\n"):
        """Text with colour marks, in the caller's own codes."""
        for number, part in enumerate(MARK.split(text + end)):
            if number % 2 == 0:
                self.plain(part, "")
            elif self.petscii:
                self.send(bytes([PETSCII[part]]))
            elif self.ansi and part in ANSI:
                self.send(b"\x1b[" + ANSI[part] + b"m")

    def plain(self, text, end="\n"):
        text = (text + end) if self.petscii or self.charset != "ascii" else (text + end).translate(SIMPLE)
        if self.petscii:        # small and capital letters are the other way round, and lines end with a return only
            self.send(bytes(ord(c) - 32 if "a" <= c <= "z" else ord(c) + 128 if "A" <= c <= "Z" else 13 if c == "\n"
                            else PETSCII_FRAME.get(c) or (ord(c) if c.isascii() else 63) for c in text))
        else:
            self.send(text.replace("\n", "\r\n").encode(self.charset, "replace"))

    def wrap(self, text):
        for line in textwrap.wrap(text, self.width - 1):
            self.say(line)

    def clear(self):
        self.send(b"\x93\x0e" if self.petscii else b"\x1b[2J\x1b[H" if self.ansi else b"\r\n\r\n")

    def ask(self, question, longest=60):
        self.say(question, " ")
        typed = ""
        while True:
            if not self.waiting:
                self.waiting = self.read()
                if not self.waiting:
                    self.say("\nNobody there? Goodbye.")
                    raise HungUp
            code, self.waiting = self.waiting[0], self.waiting[1:]
            if code == 13:
                self.say()
                return typed.strip()
            if code in (8, 20, 127):
                if typed:
                    typed = typed[:-1]
                    self.send(b"\x14" if self.petscii else b"\x08 \x08")
                continue
            if self.petscii:
                code = code + 32 if 65 <= code <= 90 else code - 128 if 193 <= code <= 218 else code
            if 32 <= code < 127 and len(typed) < longest:
                typed += chr(code)
                self.say(chr(code), "")

    # -- a call --------------------------------------------------------------

    def handle(self):
        self.node = self.server.enter()
        if not self.node:
            self.request.sendall(b"\r\nAll lines are busy. Try again later.\r\n")
            return
        try:
            self.request.settimeout(120)
            self.request.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)
            offered = (ECHO, GO_AHEAD, BINARY)
            self.telnet, self.waiting = Telnet(offered), b""
            self.request.sendall(bytes(code for option in offered for code in (IAC, WILL, option)) + bytes((IAC, DO, BINARY)))
            self.welcome()
            self.menu()
        except (HungUp, OSError):
            pass
        finally:
            self.server.nodes.pop(self.node, None)

    def welcome(self):
        self.send(b"\r\n" + self.server.name.upper().encode("ascii", "replace") + b" BBS\r\n\r\nPRESS BACKSPACE OR DELETE: ")
        key = b""
        while not key:
            typed = self.read(60)
            if not typed:
                raise HungUp
            key = typed.lstrip(b"\r\n\0")
        self.petscii, self.waiting = key[:1] == b"\x14", key[1:]
        if self.petscii:
            self.width = 40
        else:
            answer = self.ask("\n\n 1  Colour (ANSI), 80 columns\n 2  Plain text, 80 columns\n 3  Plain text, 40 columns\n\nYour screen [1]:")
            self.width, self.ansi = 40 if answer in ("3", "40") else 80, answer not in ("2", "3", "40")
            if self.ansi:
                self.charset = self.detect()
        self.clear()
        self.logo()
        self.box("", [f"{WHITE}{self.server.name[:20]} BBS{GREY}, open day and night",
                      f"Node  {WHITE}{self.node}{GREY} of {NODES}    Calls so far  {WHITE}{self.server.callers.total}",
                      f"Time  {WHITE}{time.strftime('%d %b %Y  %H:%M')}"])
        with contextlib.suppress(OSError), open(os.path.join(self.server.root, "bbs", "welcome.txt"), "rb") as source:
            self.say()
            for line in source.read(4000).decode("utf-8", "replace").splitlines()[:15]:
                self.wrap("".join(c for c in line if c.isprintable()))
        self.login()

    def detect(self):
        """Sends one UTF-8 character and asks where the cursor is. It moves one place, or three where each byte is a character."""
        self.send(b"\r\xe2\x96\x91\x1b[6n")
        heard, end = b"", time.monotonic() + 1.5
        while (left := end - time.monotonic()) > 0:
            heard += self.read(left)
            if place := re.search(rb"\x1b\[\d+;(\d+)R", heard):
                self.waiting += heard[:place.start()] + heard[place.end():]
                return "utf-8" if place[1] == b"2" else "cp437"
        self.waiting += heard
        return "ascii"

    def logo(self):
        self.say()
        if self.petscii:            # solid blocks, one colour for each line
            for colour, line in zip((CYAN, CYAN, GREEN, YELLOW, RED), BLOCKS, strict=True):
                self.say(f"  {colour}" + "".join(f"{SOLID} {HOLLOW}" if c == "#" else " " for c in line))
        elif self.charset != "ascii":
            for colour, line in zip((WHITE, CYAN, CYAN, TEAL, BLUE, BLUE), SHADOW, strict=True):
                self.say(f"    {colour}{line}")
            self.say(f"    {BLUE}{'░' * 11}{'▒' * 11}{TEAL}{'▓' * 11}{CYAN}{'█' * 5}{TEAL}{'▓' * 11}{BLUE}{'▒' * 11}{'░' * 11}")
        else:
            for colour, line in zip((CYAN, CYAN, GREEN, GREEN, YELLOW), WIDE if self.width == 80 else NARROW, strict=False):
                self.say(f"{' ' * (14 if self.width == 80 else 1)}{colour}{line}")
        self.say(GREY)

    def login(self):
        """A name for the caller list. There is no password, so it opens nothing and proves nothing."""
        self.say(f"\n{GREY}Any name will do. There is no password.")
        for _ in range(3):
            self.caller = " ".join("".join(c for c in self.ask(f"{CYAN}Enter your handle:{WHITE}", 16) if c.isalnum() or c in " -.'").split())
            if self.caller:
                break
        else:
            self.caller = "Guest"
        calls, last, others = self.server.callers.called(self.caller)
        self.server.nodes[self.node] = self.caller
        self.say(f"\n{GREEN}Welcome back, {self.caller}!{GREY} This is call {calls}.\nYour last call: {stamp(last)}" if last else
                 f"\n{GREEN}Welcome aboard, {self.caller}!{GREY} This is your first call.")
        if others:
            self.say(f"{GREY}The last caller was {WHITE}{others[0][0]}{GREY},\n{stamp(others[0][1])}.")

    def box(self, title, lines):
        """A frame that fits both widths."""
        inside = min(self.width - 5, 62)
        margin = " " * ((self.width - inside - 4) // 2) if self.width == 80 else ""
        top = f"╡ {title} ╞" if title else ""
        side = (inside + 2 - len(top)) // 2
        self.say(f"{margin}{BLUE}╔{'═' * side}{YELLOW}{top}{BLUE}{'═' * (inside + 2 - len(top) - side)}╗")
        for line in lines:
            self.say(f"{margin}{BLUE}║ {GREY}{line}{' ' * (inside - len(MARK.sub('', line)))} {BLUE}║")
        self.say(f"{margin}{BLUE}╚{'═' * (inside + 2)}╝{GREY}")

    def menu(self):
        choices = [("F", "Files"), ("S", "Search"), *([("U", "Upload a file")] if self.server.uploads else []),
                   ("L", "Last callers"), ("W", "Who is online"), ("I", "Information"), ("G", "Goodbye")]
        while True:
            items = [f"{YELLOW}[{WHITE}{key}{YELLOW}] {GREY}{text}" for key, text in choices]
            if self.width == 80:
                half = (len(items) + 1) // 2
                items = [left + " " * (32 - len(MARK.sub("", left))) + right for left, right in zip(items[:half], [*items[half:], ""], strict=False)]
            self.say()
            self.box("MAIN MENU", items)
            choice = self.ask(f"\n{CYAN}{self.caller}{GREY}, your choice:{WHITE}").upper()
            self.say(GREY, "")
            if choice == "F":
                self.browse()
            elif choice == "S":
                self.search()
            elif choice == "U" and self.server.uploads:
                self.upload()
            elif choice == "L":
                self.say()
                self.box("LAST CALLERS", [f"{WHITE}{name:<17}{GREY}{stamp(when)}" for name, when in self.server.callers.latest(10)])
            elif choice == "W":
                self.say()
                self.box("WHO IS ONLINE", [f"Node {node:<4}{WHITE}{name}" for node, name in sorted(self.server.nodes.copy().items())])
            elif choice == "I":
                self.information()
            elif choice in ("G", "Q"):
                self.say(f"\n{GREEN}Goodbye {self.caller}, and thanks for calling!\n\n{RED}NO CARRIER{GREY}")
                return

    def information(self):
        disk = shutil.disk_usage(self.server.root)
        self.say()
        self.box("INFORMATION", [f"Board  {WHITE}{self.server.name[:20]}, running RetroLink", f"Time   {WHITE}{time.strftime('%d %b %Y %H:%M')}",
                                 f"Space  {WHITE}{size(disk.free)} free of {size(disk.total)}"])
        self.wrap("Downloads: ZMODEM is fastest and continues where it stopped. YMODEM keeps the file name and size. "
                  "XMODEM works nearly everywhere, but may add a few bytes at the end of a file.")

    # -- files ---------------------------------------------------------------

    def real(self, parts):
        """The real place of a file or folder, or None if it is outside the storage folder."""
        path = os.path.realpath(os.path.join(self.server.root, *parts))
        return path if path == self.server.root or path.startswith(self.server.root + "/") else None

    def listing(self, parts):
        folders, files = [], []
        with contextlib.suppress(OSError), os.scandir(self.real(parts) or os.devnull) as entries:
            for entry in entries:
                if entry.name.startswith(".") or not entry.name.isprintable() or not self.real([*parts, entry.name]):
                    continue
                with contextlib.suppress(OSError):
                    if entry.is_dir():
                        folders.append(([*parts, entry.name], None))
                    elif entry.is_file():
                        files.append(([*parts, entry.name], entry.stat().st_size))
        return [*sorted(folders, key=lambda f: f[0][-1].lower()), *sorted(files, key=lambda f: f[0][-1].lower())][:LIMIT]

    def browse(self, parts=()):
        parts, page = list(parts), 0
        found = self.listing(parts)
        while True:
            answer, page = self.choose("/" + "/".join(parts), found, page)
            if answer == "Q" or (answer == "U" and not parts):
                return
            if answer == "U":
                parts, page = parts[:-1], 0
                found = self.listing(parts)
            elif not isinstance(answer, str):
                if answer[1] is None:
                    parts, page = answer[0], 0
                    found = self.listing(parts)
                else:
                    self.file(answer[0])

    def choose(self, title, found, page):
        pages = max(1, (len(found) + PAGE - 1) // PAGE)
        self.clear()
        self.say(f"{YELLOW}{title[-(self.width - 1):]}")
        self.say(f"{BLUE}{'═' * (self.width - 1)}{GREY}")
        for number, (parts, count) in enumerate(found[page * PAGE:(page + 1) * PAGE], page * PAGE + 1):
            room = self.width - 13
            name = parts[-1] if len(parts[-1]) <= room else parts[-1][:room - 2] + ".."
            self.say(f"{WHITE}{number:4} {CYAN if count is None else GREY}{name:<{room}} {'DIR' if count is None else size(count):>5}{GREY}")
        if not found:
            self.say(" Nothing here")
        self.say(f"\nPage {page + 1} of {pages}. Number, Next, Previous,\nUp or Quit" if self.width == 40 else
                 f"\nPage {page + 1} of {pages}. Type a number, or N next, P previous, U up, Q quit")
        while True:
            answer = self.ask(f"{CYAN}>{WHITE}").upper()
            self.say(GREY, "")
            if answer.isdigit() and 0 < int(answer) <= len(found):
                return found[int(answer) - 1], page
            if answer in ("", "N"):
                return "", min(page + 1, pages - 1)
            if answer == "P":
                return "", max(page - 1, 0)
            if answer in ("U", "Q"):
                return answer, page

    def search(self):
        wanted = self.ask("Part of the name:").lower()
        if len(wanted) < 2:
            return
        self.say("Searching...")
        found, end = [], time.monotonic() + 20
        for folder, folders, names in os.walk(self.server.root):
            # What is on this server first: a NAS can take far longer than anyone wants to wait
            folders[:] = sorted((name for name in folders if not name.startswith(".")), key=lambda name: (name == "nas", name))
            parts = [part for part in os.path.relpath(folder, self.server.root).split("/") if part != "."]
            for name in sorted(names):
                if wanted in name.lower() and not name.startswith(".") and name.isprintable() and self.real([*parts, name]):
                    with contextlib.suppress(OSError):
                        found.append(([*parts, name], os.stat(os.path.join(folder, name)).st_size))
            if len(found) >= 200 or time.monotonic() > end:
                break
        page = 0
        while True:
            answer, page = self.choose(f"Found {len(found)}", found, page)
            if answer in ("U", "Q"):
                return
            if not isinstance(answer, str):
                self.file(answer[0])

    def file(self, parts):
        path = self.real(parts)
        if not path or not os.path.isfile(path):
            return self.say("That file has gone.")
        self.say(f"\n{parts[-1]}\n{os.path.getsize(path)} bytes")
        reads = path.lower().endswith(TEXT)
        answer = self.ask(("V view, " if reads else "") + "Z ZMODEM, Y YMODEM,\nX XMODEM, K XMODEM-1K, or Return:").upper()
        if answer == "V" and reads:
            return self.view(path)
        if answer not in SEND:
            return None
        name, command = SEND[answer]
        self.say(f"Start your {name} download now.")
        good = self.transfer([*command, "--", path])
        return self.done(good)

    def done(self, good):
        time.sleep(1)
        self.say("\nTransfer complete." if good else "\nThe transfer stopped.")
        self.ask("Press Return")

    def view(self, path):
        self.clear()
        with open(path, "rb") as source:
            text = source.read(200_000).split(b"\x1a")[0].decode("utf-8", "replace")
        lines = [part for line in text.splitlines() for part in textwrap.wrap(line, self.width - 1, drop_whitespace=False) or [""]]
        for at in range(0, len(lines), 20):
            for line in lines[at:at + 20]:
                self.say("".join(c if c.isprintable() else " " for c in line))
            if self.ask("Return for more, Q to stop:" if at + 20 < len(lines) else "Press Return").upper() == "Q":
                return

    # -- transfers -----------------------------------------------------------

    def transfer(self, command, folder="/"):
        """Joins the caller to an lrzsz program until it is done."""
        ours, theirs = socket.socketpair()
        with ours:
            with theirs:
                process = subprocess.Popen(command, cwd=folder, stdin=theirs, stdout=theirs, stderr=subprocess.DEVNULL,
                                           env={"PATH": "/usr/bin:/bin", "LC_ALL": "C"}, start_new_session=True)
            try:
                ours.settimeout(60)
                quiet = time.monotonic()
                while time.monotonic() - quiet < 90:
                    ready = select.select([ours, self.request], [], [], 1)[0]
                    if ours in ready:
                        data = ours.recv(4096)
                        if not data:
                            break
                        self.send(data)
                        quiet = time.monotonic()
                    if self.request in ready:
                        data = self.request.recv(4096)
                        if not data:
                            raise HungUp
                        text, answer = self.telnet.receive(data)
                        if answer:
                            self.request.sendall(answer)
                        if text:
                            quiet = time.monotonic()
                            with contextlib.suppress(BrokenPipeError, ConnectionResetError):
                                ours.sendall(text)
                with contextlib.suppress(subprocess.TimeoutExpired):
                    return process.wait(5) == 0
                return False
            finally:
                with contextlib.suppress(ProcessLookupError):
                    os.killpg(process.pid, signal.SIGKILL)
                process.wait()

    def upload(self):
        self.wrap("Files you send go to the 'uploads' folder. Nothing is ever replaced.")
        answer = self.ask("Z ZMODEM, Y YMODEM, X XMODEM, or Return:").upper()
        if answer not in RECEIVE:
            return
        name, command = RECEIVE[answer]
        extra = []
        if answer == "X":       # it doesn't send the name
            extra = [self.ask("Name of the file:")]
            if not extra[0] or extra[0].startswith((".", "-")) or UNSAFE & set(extra[0]):
                return self.say("That name can't be used.")
        folder = os.path.join(self.server.root, "uploads")
        with tempfile.TemporaryDirectory(prefix=".part-", dir=folder) as work:
            self.say(f"Start your {name} upload now.")
            # The shell only sets the largest file size, so that nobody can fill the disk with one file
            good = self.transfer(["sh", "-c", f'ulimit -f {LARGEST // 512}; exec "$@"', "sh", *command, *extra], work)
            kept = []
            if good:
                kept = [keep(entry.path, folder) for entry in os.scandir(work) if entry.is_file(follow_symlinks=False)]
        self.done(good)
        for new in filter(None, kept):
            self.say(f"Saved as {new}")


def keep(path, folder):
    """Moves an upload into place under a name that is free."""
    name = os.path.basename(path)
    if name.startswith(".") or not name.isprintable():
        return None
    stem, ending = os.path.splitext(name)
    for number in range(1, 1000):
        new = name if number == 1 else f"{stem}-{number}{ending}"
        with contextlib.suppress(FileExistsError):
            os.link(path, os.path.join(folder, new))
            return new
    return None


class Server(socketserver.ThreadingTCPServer):
    daemon_threads = allow_reuse_address = True

    def __init__(self, address, root, name="RetroLink", uploads=False, folder=None):
        self.root, self.name, self.uploads = os.path.realpath(root), name, uploads
        self.callers, self.nodes, self.door = Callers(folder), {}, threading.Lock()
        super().__init__(address, Caller)

    def enter(self):
        """The first free line, or None when all are busy."""
        with self.door:
            free = next((node for node in range(1, NODES + 1) if node not in self.nodes), None)
            if free:
                self.nodes[free] = "(logging in)"
            return free

    def handle_error(self, request, client_address):
        pass


if __name__ == "__main__":
    Server(("", int(sys.argv[1])), sys.argv[2], sys.argv[3], "uploads" in sys.argv[4:],
           os.environ.get("STATE_DIRECTORY")).serve_forever()
