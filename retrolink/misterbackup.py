"""Copies saves and settings from a MiSTer over FTP. Only ever reads from the MiSTer.

Runs as the share user:  python3 -m retrolink.misterbackup FOLDER  with {"host", "user", "password"} on standard input.
Each backup is a dated folder. Files that didn't change are hard links to the backup before, so they take no space.
"""

import contextlib
import ftplib
import json
import os
import re
import shutil
import sys
import time

CARD = "/media/fat"
FOLDERS = ("saves", "savestates", "config")     # never 'linux' or 'Scripts': those hold Wi-Fi and NAS passwords
SETTINGS = re.compile(r"MiSTer(_[\w -]+)?\.ini", re.IGNORECASE)
STAMP = re.compile(r"\d{4}-\d\d-\d\d_\d{6}")
KEPT, MOST_FILES, LARGEST = 30, 50000, 256 << 20


class Problem(Exception):
    pass


def entries(ftp, folder):
    """(name, facts) of what is in a folder, without anything that could lead outside it."""
    try:
        found = list(ftp.mlsd(folder, ["type", "size", "modify"]))
    except ftplib.error_perm as exc:
        if str(exc).startswith("550"):      # there is no such folder
            return []
        raise Problem("The MiSTer's FTP server is too old for this") from None
    return [(name, facts) for name, facts in found
            if name not in ("", ".", "..") and "/" not in name and name.isprintable() and len(name.encode()) < 250]


def listing(ftp):
    """{path: (size, time)} of everything to copy."""
    found = {}

    def walk(folder, depth):
        for name, facts in entries(ftp, f"{CARD}/{folder}"):
            path, kind = f"{folder}/{name}", facts.get("type", "").lower()
            if kind == "dir" and depth < 8:
                walk(path, depth + 1)
            elif kind == "file":
                keep(path, facts)

    def keep(path, facts):
        size, moment = int(facts.get("size", 0)), facts.get("modify", "")[:14]
        if size <= LARGEST:
            try:
                found[path] = size, int(time.mktime(time.strptime(moment, "%Y%m%d%H%M%S")))
            except ValueError:
                found[path] = size, 0
        if len(found) > MOST_FILES:
            raise Problem("There are far more files than expected")

    for name, facts in entries(ftp, CARD):
        if facts.get("type", "").lower() == "file" and SETTINGS.fullmatch(name):
            keep(name, facts)
    for folder in FOLDERS:
        walk(folder, 0)
    return found


def fetch(ftp, path, target, size):
    for _ in range(2):      # again if a game saved in the middle of it
        with open(target, "wb") as out:
            ftp.retrbinary(f"RETR {CARD}/{path}", out.write)
        if os.path.getsize(target) == size:
            return
        size = ftp.size(f"{CARD}/{path}") or 0
    raise Problem(f"{path} keeps changing. Try again when no game is running")


def backup(folder, host, user, password, port=21):
    os.makedirs(folder, exist_ok=True)
    before = sorted(name for name in os.listdir(folder) if STAMP.fullmatch(name))
    last = f"{folder}/{before[-1]}" if before else None
    part = f"{folder}/.part"
    shutil.rmtree(part, ignore_errors=True)
    copied, same = 0, 0
    try:
        with ftplib.FTP(timeout=20, encoding="utf-8") as ftp:
            ftp.connect(host, port)
            ftp.login(user, password)
            ftp.voidcmd("TYPE I")
            wanted = listing(ftp)
            if not wanted:
                raise Problem("No saves or settings were found. Is this really a MiSTer?")
            if sum(size for size, _ in wanted.values()) > shutil.disk_usage(folder).free * 0.9:
                raise Problem("There isn't enough free space for a backup")
            for path, (size, moment) in sorted(wanted.items()):
                target, old = f"{part}/{path}", f"{last}/{path}" if last else ""
                os.makedirs(os.path.dirname(target), exist_ok=True)
                with contextlib.suppress(OSError):
                    info = os.lstat(old)
                    if moment and (info.st_size, int(info.st_mtime)) == (size, moment):
                        os.link(old, target)
                        same += 1
                        continue
                fetch(ftp, path, target, size)
                os.utime(target, (moment, moment))
                os.chmod(target, 0o444)     # backups share files, so changing one would change them all
                copied += 1
    except ftplib.error_perm as exc:
        raise Problem("The MiSTer didn't accept that user name and password" if str(exc).startswith("530") else
                      f"The MiSTer refused: {exc}") from None
    except (OSError, EOFError, ftplib.Error) as exc:
        raise Problem(f"The MiSTer didn't answer, or the copy stopped ({exc})") from None
    finally:
        if sys.exc_info()[0]:
            shutil.rmtree(part, ignore_errors=True)
    total = 0
    if last:
        total = sum(len(names) for _, _, names in os.walk(last))
    if last and not copied and same == total:
        shutil.rmtree(part)
        return {"new": False, "files": same, "copied": 0, "folder": before[-1]}
    stamp = time.strftime("%Y-%m-%d_%H%M%S")
    os.rename(part, f"{folder}/{stamp}")
    for name in [*before, stamp][:-KEPT]:
        shutil.rmtree(f"{folder}/{name}", ignore_errors=True)
    return {"new": True, "files": copied + same, "copied": copied, "folder": stamp}


def main():
    os.umask(0o022)
    try:
        print(json.dumps(backup(sys.argv[1], **json.load(sys.stdin))))
    except Problem as exc:
        print(json.dumps({"error": str(exc)}))


if __name__ == "__main__":
    main()
