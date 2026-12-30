"""An EtherDFS server: a network drive for DOS PCs over plain Ethernet.

Speaks protocol version 2, as used by Mateusz Viste's EtherDFS client for DOS. A request is one
Ethernet frame and so is its answer:

    0  destination, source, type (EDF5)     54  checksum of everything from 56 on
    52 length of the frame                  56  version, and top bit set if there is a checksum
    57 sequence number                      58  drive (request) or DOS error, 16 bits (answer)
    59 what to do (request)                 60  data
"""

import json
import os
import re
import shutil
import socket
import stat
import struct
import sys
import time
from collections import OrderedDict
from pathlib import Path

ETHERTYPE = 0xEDF5
HEADER = 60
MAX_DATA = 1514 - HEADER
BROADCAST = b"\xff" * 6

READ_ONLY, HIDDEN, VOLUME, FOLDER, ARCHIVE = 1, 2, 8, 16, 32
NOT_FOUND, NO_PATH, DENIED, NO_MORE = 2, 3, 5, 0x12
VALID = re.compile(r"[A-Z0-9 !#$%&'()@^_`{}~\-\x80-\U0010ffff]+")


class DosError(Exception):
    def __init__(self, code):
        super().__init__(code)
        self.code = code


def checksum(data):
    total = 0
    for byte in data:
        total = ((total >> 1 | total << 15) + byte) & 0xFFFF
    return total


def dos_time(seconds):
    t = time.localtime(seconds)
    if t.tm_year < 1980:
        return 1 << 21 | 1 << 16
    return (min(t.tm_year, 2107) - 1980) << 25 | t.tm_mon << 21 | t.tm_mday << 16 \
        | t.tm_hour << 11 | t.tm_min << 5 | min(t.tm_sec, 59) // 2


def to_dos(text):
    """The DOS character set, in capitals, with _ for anything it does not have."""
    return "".join(c if len(c.encode("cp437", "ignore")) == 1 else "_"
                   for c in (c.upper() if len(c.upper()) == 1 else c for c in text))


def is_83(name):
    stem, dot, extension = name.partition(".")
    return (len(stem) <= 8 and len(extension) <= 3 and bool(VALID.fullmatch(stem))
            and stem == stem.strip() and (not dot or bool(VALID.fullmatch(extension)))
            and extension == extension.strip())


def fcb(name):
    """FILE.TXT as DOS stores it: 11 bytes, padded with spaces."""
    if name in (".", ".."):
        return name.encode().ljust(11)
    stem, _, extension = name.partition(".")

    def part(text, size):
        text = text[:text.index("*")].ljust(size, "?") if "*" in text else text
        return text.encode("cp437", "replace")[:size].ljust(size)
    return part(stem, 8) + part(extension, 3)


def matches(mask, name):
    return all(m in (n, 0x3F) for m, n in zip(mask, name, strict=True))


class Folder:
    """The short names DOS sees for one folder. A name keeps its short form while the server runs."""

    def __init__(self):
        self.stamp = None
        self.short = {}     # real name: short name
        self.real = {}      # short name: real name

    def refresh(self, path):
        info = os.stat(path)
        # A folder changed within the last moments could change again without a new time stamp
        if self.stamp == info.st_mtime_ns and time.time_ns() - info.st_mtime_ns > 2_000_000_000:
            return
        names = sorted(n for n in os.listdir(path) if n.isprintable())
        present = set(names)
        self.short = {n: s for n, s in self.short.items() if n in present}
        self.real = {s: n for n, s in self.short.items()}
        # Names that already suit DOS come first, so that they are never the ones that change
        for name in sorted(names, key=lambda n: not is_83(to_dos(n))):
            short = to_dos(name)
            if name in self.short:
                continue
            if not is_83(short) or short in self.real:
                short = self.shorten(short)
            self.short[name], self.real[short] = short, name
        self.stamp = info.st_mtime_ns

    def shorten(self, name):
        stem, dot, extension = name.lstrip(". ").rpartition(".")
        if not dot:
            stem, extension = extension, ""
        stem = "".join(c if VALID.fullmatch(c) else "_" for c in stem if c not in ". ") or "_"
        extension = "".join(c if VALID.fullmatch(c) else "_" for c in extension if c != " ")[:3]
        number = 1
        while True:
            tail = f"~{number}"
            short = stem[:8 - len(tail)] + tail + (f".{extension}" if extension else "")
            if short not in self.real:
                return short
            number += 1


class Drive:
    def __init__(self, root, limit=None):
        self.root = os.path.realpath(root)
        self.limit = os.path.realpath(limit or root)
        self.folders = OrderedDict()

    def folder(self, path):
        folder = self.folders.setdefault(path, Folder())
        self.folders.move_to_end(path)
        if len(self.folders) > 2000:
            self.folders.popitem(last=False)
        try:
            folder.refresh(path)
        except OSError:
            raise DosError(NO_PATH) from None
        return folder

    def inside(self, path):
        real = os.path.realpath(path)
        return real == self.limit or real.startswith(self.limit.rstrip("/") + "/")

    def find(self, raw):
        """(real folder, DOS name, real name or None) for a path sent by DOS."""
        text = raw.split(b"\0")[0].decode("cp437")
        if text[1:2] == ":":
            text = text[2:]
        parts = [p for p in re.split(r"[\\/]", to_dos(text)) if p not in ("", ".")]
        if any(ord(c) < 32 for c in text) or ".." in parts or len(parts) > 64:
            raise DosError(NO_PATH)
        if not parts:
            return self.root, "", ""
        folder = self.root
        for part in parts[:-1]:
            name = self.folder(folder).real.get(part.rstrip("."))
            if name is None:
                raise DosError(NO_PATH)
            folder = os.path.join(folder, name)
            if not self.inside(folder) or not os.path.isdir(folder):
                raise DosError(NO_PATH)
        last = parts[-1].rstrip(".")
        name = self.folder(folder).real.get(last)
        if name is not None and not self.inside(os.path.join(folder, name)):
            name = None
        return folder, last, name

    def existing(self, raw, error=NOT_FOUND):
        folder, _, name = self.find(raw)
        if name is None:
            raise DosError(error)
        return os.path.join(folder, name) if name else folder

    def new(self, raw):
        """The path for something that does not exist yet."""
        folder, short, name = self.find(raw)
        if name is not None or not is_83(short) or os.path.lexists(os.path.join(folder, short)):
            raise DosError(DENIED)
        return os.path.join(folder, short)


def describe(path, short):
    """Attributes, name, time and size of a file, the way DOS wants them."""
    info = os.stat(path)
    attributes = FOLDER if stat.S_ISDIR(info.st_mode) else ARCHIVE
    if attributes == ARCHIVE and not info.st_mode & 0o200:
        attributes |= READ_ONLY
    if os.path.basename(path).startswith(".") and short not in (".", ".."):
        attributes |= HIDDEN
    size = 0 if attributes & FOLDER else min(info.st_size, 0xFFFFFFFF)
    return attributes, struct.pack("<B11sII", attributes, fcb(short), dos_time(info.st_mtime), size)


class Server:
    """Turns request frames into answer frames. Knows nothing about sockets."""

    def __init__(self, mac, roots, log=print, limit=None, read_only=False):
        self.mac = mac
        self.read_only = read_only
        self.drives = {number: Drive(root, limit) for number, root in enumerate(roots, 2)}     # C: is 2
        self.log = log
        self.answers = OrderedDict()    # client: (time, request, answer)
        self.files = OrderedDict()      # file number: path
        self.numbers = {}               # path: file number
        self.listings = OrderedDict()   # listing number: entries
        self.next_file = self.next_listing = 0
        self.seen = set()
        self.traffic = {}               # client: [bytes sent to it, bytes received]
        self.logged = {}                # (client, path, mode): time
        self.client = b""

    def reply(self, frame, now=None):
        """The answer to a frame, or None if it isn't a valid request for this server."""
        now = time.monotonic() if now is None else now
        if len(frame) < HEADER or frame[12:14] != b"\xed\xf5" or frame[:6] not in (self.mac, BROADCAST):
            return None
        length, received = struct.unpack_from("<HH", frame, 52)
        if length:
            if not HEADER <= length <= len(frame):
                return None
            frame = frame[:length]
        summed = frame[56] & 0x80
        if frame[56] & 0x7F != 2 or summed and checksum(frame[56:]) != received:
            return None
        client = frame[6:12]
        # DOS repeats a request when the answer got lost. It must not be carried out twice.
        last = self.answers.get(client)
        if last and last[1] == frame and now - last[0] < 10:
            return last[2]

        drive, data = self.drives.get(frame[58] & 31), frame[HEADER:]
        action = self.ACTIONS.get(frame[59])
        if drive is None or action is None:
            return None
        if client not in self.seen and len(self.seen) < 256:
            self.seen.add(client)
            self.log(f"DOS PC {client.hex(':')} connected")
        self.client = client
        code, result = 0, b""
        try:
            answer = action(self, drive, data)
            code, result = answer if isinstance(answer, tuple) else (0, answer or b"")
        except DosError as error:
            code = error.code
        except struct.error:
            return None
        except (FileNotFoundError, NotADirectoryError):
            code = NOT_FOUND
        except OSError as error:
            self.log(f"{client.hex(':')}: {error}")
            code = DENIED
        body = bytes([2 | summed, frame[57]]) + struct.pack("<H", code) + result
        head = struct.pack("<HH", len(body) + 56, checksum(body) if summed else 0)
        answer = client + self.mac + frame[12:52] + head + body
        self.answers[client] = (now, frame, answer)
        self.answers.move_to_end(client)
        if client in self.seen:
            count = self.traffic.setdefault(client, [0, 0])
            count[0] += len(answer)
            count[1] += len(frame)
        if len(self.answers) > 256:
            self.answers.popitem(last=False)
        return answer

    # Files. DOS refers to an open file by a number, which stays valid until it is needed again.
    def number(self, path):
        if path not in self.numbers:
            self.next_file = self.next_file % 0xFFF0 + 1
            self.numbers.pop(self.files.pop(self.next_file, None), None)
            self.files[self.next_file], self.numbers[path] = path, self.next_file
        return self.numbers[path]

    def path(self, number):
        if number not in self.files:
            raise DosError(DENIED)
        return self.files[number]

    def moved(self, old, new):
        """Keep open files working when they, or a folder above them, get a new name."""
        for number, path in list(self.files.items()):
            if path == old or path.startswith(old + "/"):
                del self.numbers[path]
                self.files[number] = new + path[len(old):]
                self.numbers[self.files[number]] = number

    def read(self, drive, data):
        offset, number, length = struct.unpack_from("<IHH", data)
        with open(self.path(number), "rb") as file:
            file.seek(offset)
            return file.read(min(length, MAX_DATA))

    def write(self, drive, data):
        offset, number = struct.unpack_from("<IH", data)
        path, content = self.path(number), data[6:]
        if not content:         # DOS sets the size of a file by writing nothing
            os.truncate(path, offset)
            return struct.pack("<H", 0)
        with open(path, "r+b", buffering=0) as file:
            file.seek(offset)
            try:
                written = file.write(content)
            except OSError as error:
                self.log(f"Could not write {path}: {error}")
                written = 0     # which DOS reports as a full disk
        return struct.pack("<H", written)

    def seek_end(self, drive, data):
        offset, number = struct.unpack_from("<iH", data)
        return struct.pack("<I", max(0, min(os.path.getsize(self.path(number)), 0xFFFFFFFF) + min(offset, 0)))

    def opened(self, path, short, result, mode):
        attributes, details = describe(path, short)
        if attributes & FOLDER:
            raise DosError(DENIED)
        if (attributes & READ_ONLY or self.read_only) and mode & 3 and result != 2:
            raise DosError(DENIED)
        self.note(path, "w" if mode & 3 or result > 1 else "r")
        return details + struct.pack("<HHB", self.number(path), result, mode & 0xFF)

    def note(self, path, mode):
        """Log a file being used, once a minute at most."""
        key, now = (self.client, path, mode), time.monotonic()
        if now - self.logged.get(key, -60) >= 60:
            if len(self.logged) > 1000:
                self.logged.clear()
            self.logged[key] = now
            self.log(f"file|{self.client.hex(':')}|{mode}|{path}")

    def create_file(self, drive, raw):
        if self.read_only:
            raise DosError(DENIED)
        folder, short, name = drive.find(raw)
        path = os.path.join(folder, name) if name else drive.new(raw)
        if name == "" or name and (os.path.isdir(path) or not os.stat(path).st_mode & 0o200):
            raise DosError(DENIED)
        with open(path, "wb"):
            return path, short

    def create(self, drive, data):
        struct.unpack_from("<HHH", data)
        return self.opened(*self.create_file(drive, data[6:]), 0, 2)

    def open(self, drive, data):
        mode, _, _ = struct.unpack_from("<HHH", data)
        return self.opened(drive.existing(data[6:]), drive.find(data[6:])[1], 0, mode)

    def open_or_create(self, drive, data):
        _, action, mode = struct.unpack_from("<HHH", data)
        folder, short, name = drive.find(data[6:])
        mode &= 0x7F
        if name is None:
            if action & 0xF0 != 0x10:
                raise DosError(NOT_FOUND)
            return self.opened(*self.create_file(drive, data[6:]), 2, mode)
        if action & 0x0F == 1:
            return self.opened(os.path.join(folder, name), short, 1, mode)
        if action & 0x0F == 2:
            return self.opened(*self.create_file(drive, data[6:]), 3, mode)
        raise DosError(NOT_FOUND)

    def delete(self, drive, data):
        folder, short, name = drive.find(data)
        if "?" not in short and "*" not in short:
            names = [name] if name else []
        else:
            mask = fcb(short)
            names = [real for s, real in drive.folder(folder).real.items() if matches(mask, fcb(s))]
        paths = [os.path.join(folder, n) for n in names]
        paths = [p for p in paths if drive.inside(p) and not os.path.isdir(p)]
        if not paths:
            raise DosError(NOT_FOUND)
        writable = [p for p in paths if os.path.islink(p) or os.stat(p).st_mode & 0o200]
        for path in writable:
            os.unlink(path)
        if not writable:
            raise DosError(DENIED)

    def rename(self, drive, data):
        length = data[0] if data else 0
        if not length or len(data) <= length + 1:
            raise DosError(NOT_FOUND)
        old, new = drive.existing(data[1:1 + length]), drive.new(data[1 + length:])
        if old == drive.root:
            raise DosError(DENIED)
        os.rename(old, new)
        self.moved(old, new)

    def get_attributes(self, drive, data):
        path = drive.existing(data)
        attributes, details = describe(path, "")
        return details[12:] + bytes([attributes])

    def set_attributes(self, drive, data):
        struct.unpack_from("<B", data)
        path = drive.existing(data[1:])
        if not os.path.isdir(path):
            mode = stat.S_IMODE(os.stat(path).st_mode)
            os.chmod(path, mode & ~0o222 if data[0] & READ_ONLY else mode | 0o220)

    # Folders
    def make_folder(self, drive, data):
        os.mkdir(drive.new(data))

    def remove_folder(self, drive, data):
        path = drive.existing(data, NO_PATH)
        if path == drive.root:
            raise DosError(DENIED)
        os.rmdir(path)

    def change_folder(self, drive, data):
        if not os.path.isdir(drive.existing(data, NO_PATH)):
            raise DosError(NO_PATH)

    def find_first(self, drive, data):
        struct.unpack_from("<B", data)
        path, _, mask = data[1:].split(b"\0")[0].replace(b"/", b"\\").rpartition(b"\\")
        folder = drive.existing(path, NO_MORE)
        if not os.path.isdir(folder):
            raise DosError(NO_MORE)
        entries = []
        if folder == drive.root:
            entries.append((VOLUME, struct.pack("<B11sII", VOLUME, b"RETROLINK  ", 0, 0)))
        else:
            entries += [describe(folder, "."), describe(folder, "..")]
        for name, short in sorted(drive.folder(folder).short.items(), key=lambda item: item[1]):
            entry = os.path.join(folder, name)
            try:
                if not os.path.islink(entry) or drive.inside(entry):
                    entries.append(describe(entry, short))
            except OSError:
                continue        # it was deleted a moment ago
        # Each search gets its own copy, so deleting files during a search doesn't skip any
        self.next_listing = self.next_listing % 0xFFF0 + 1
        self.listings[self.next_listing] = entries
        if len(self.listings) > 256:
            self.listings.popitem(last=False)
        return self.next_match(self.next_listing, 0, data[0], fcb(to_dos(mask.decode("cp437"))))

    def find_next(self, drive, data):
        number, position, wanted, mask = struct.unpack_from("<HHB11s", data)
        return self.next_match(number, position, wanted, mask.decode("cp437").upper().encode("cp437", "replace"))

    def next_match(self, number, position, wanted, mask):
        entries = self.listings.get(number, ())
        for index in range(position, len(entries)):
            attributes, details = entries[index]
            if wanted == VOLUME:
                suitable = attributes == VOLUME
            else:
                suitable = attributes != VOLUME and not attributes & (HIDDEN | FOLDER) & ~wanted
            if suitable and matches(mask, details[1:12]):
                return details + struct.pack("<HH", number, index + 1)
        raise DosError(NO_MORE)

    def space(self, drive, data):
        # DOS is confused by 2 GB or more. The odd "error" code is really the sectors per cluster.
        usage = shutil.disk_usage(drive.root)
        total, free = (min(n, 2 ** 31 - 1) >> 15 for n in (usage.total, usage.free))
        return 1, struct.pack("<HHH", total, 32768, free)

    def nothing(self, drive, data):
        """Closing, saving and locking need no work, as files are written right away."""

    ACTIONS = {0x01: remove_folder, 0x03: make_folder, 0x05: change_folder, 0x06: nothing, 0x07: nothing,
               0x08: read, 0x09: write, 0x0A: nothing, 0x0B: nothing, 0x0C: space, 0x0E: set_attributes,
               0x0F: get_attributes, 0x11: rename, 0x13: delete, 0x16: open, 0x17: create,
               0x1B: find_first, 0x1C: find_next, 0x21: seek_end, 0x2E: open_or_create}


def remember(server, folder):
    """Tell the dashboard when each DOS PC was last heard."""
    now, moment = time.time(), time.monotonic()
    clients = {mac.hex(":"): [int(now - (moment - last[0])), *server.traffic.get(mac, (0, 0))]
               for mac, last in server.answers.items()}
    temporary = Path(folder) / "clients.new"
    temporary.write_text(json.dumps(clients))
    temporary.replace(Path(folder) / "clients.json")


def main(arguments):
    if len(arguments) < 3:
        sys.exit("Usage: python3 -m retrolink.etherdfs INTERFACE STORAGE [FOLDER...]")
    # Links may lead anywhere inside the storage folder, such as to a NAS, but not out of it
    interface, storage, *roots = arguments
    for root in roots:
        if not Path(root).is_dir():
            sys.exit(f"There is no folder {root}")
    os.umask(0o002)
    with socket.socket(socket.AF_PACKET, socket.SOCK_RAW, socket.htons(ETHERTYPE)) as link:
        link.bind((interface, ETHERTYPE))
        mac = link.getsockname()[4]
        server = Server(mac, roots, lambda text: print(text, flush=True), storage,
                        bool(os.environ.get("RETROLINK_READ_ONLY")))
        print(f"Serving DOS PCs on {interface} ({mac.hex(':')})", flush=True)
        folder, written = os.environ.get("RUNTIME_DIRECTORY"), 0
        while True:
            try:
                answer = server.reply(link.recv(2048))
                if answer:
                    link.send(answer)
                    if folder and time.monotonic() - written > 10:
                        written = time.monotonic()
                        remember(server, folder)
            except OSError as error:        # such as an unplugged cable
                print(f"{interface}: {error}", flush=True)
                time.sleep(1)


if __name__ == "__main__":
    main(sys.argv[1:])
