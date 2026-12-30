"""Recognises games by their contents, using the checksum lists of the Hardware Target Game Database.

Runs as the share user:  python3 -m retrolink.romcheck check|rename|import STORAGE LISTS [FOLDER]
Prints a report as JSON. Never deletes or overwrites anything.
"""

import contextlib
import errno
import hashlib
import json
import os
import shutil
import sys
import zipfile

LARGEST = 160 << 20     # cartridges are far smaller, and everything is read completely
NOTHING = hashlib.sha256().hexdigest()
SHOWN = 300


def read_list(path):
    """{sha256: file name} and the file extensions in use, from one list."""
    known, endings = {}, set()
    with open(path, encoding="utf-8", errors="replace") as lines:
        for line in lines:
            parts = line.rstrip("\r\n").split("\t")
            if len(parts) < 2 or len(parts[0]) != 64 or parts[0] == NOTHING:
                continue
            name = parts[1].rsplit("/", 1)[-1]
            if name and name[0] != "." and name.isprintable() and "\\" not in name and len(name.encode()) < 250:
                known.setdefault(bytes.fromhex(parts[0]), name)     # the main folders come first in each list
                endings.add(os.path.splitext(name)[1].lower())
    return known, endings


def digest(source):
    found, size = hashlib.sha256(), 0
    while chunk := source.read(1 << 20):
        size += len(chunk)
        if size > LARGEST:
            return None
        found.update(chunk)
    return found.digest() if size else None


def look(path):
    """The checksum of a file, or of the only file inside a ZIP. None when there is no telling."""
    try:
        if path.lower().endswith(".zip"):
            with zipfile.ZipFile(path) as archive:
                inside = [item for item in archive.infolist() if not item.is_dir()]
                if len(inside) != 1:
                    return None
                with archive.open(inside[0]) as source:
                    return digest(source)
        if os.path.getsize(path) > LARGEST:
            return None
        with open(path, "rb") as source:
            return digest(source)
    except (OSError, zipfile.BadZipFile, NotImplementedError, RuntimeError, EOFError, ValueError, zipfile.zlib.error):
        return None


def games(root, storage, endings=None):
    """Files below a folder. Follows links, but never out of the storage folder or in circles."""
    seen = set()
    for folder, folders, names in os.walk(root, followlinks=True):
        real = os.path.realpath(folder)
        if real in seen or not f"{real}/".startswith(f"{storage}/"):
            folders.clear()
            continue
        seen.add(real)
        folders[:] = sorted(name for name in folders if name[0] not in ".@#")
        for name in sorted(names):
            path = os.path.join(folder, name)
            if name[0] != "." and (endings is None or os.path.splitext(name)[1].lower() in endings) \
                    and not os.path.islink(path) and os.path.isfile(path):
                yield path


def move(source, target):
    """Move without ever replacing a file."""
    if os.path.lexists(target):
        raise FileExistsError
    try:
        os.link(source, target)
    except FileExistsError:
        raise
    except OSError as problem:
        if problem.errno == errno.EXDEV:        # another drive: copy it, then let the copy take the name
            part = os.path.join(os.path.dirname(target), f".{os.path.basename(target)}.part")
            try:
                shutil.copy2(source, part)
                move(part, target)
            finally:
                if os.path.lexists(part):
                    os.unlink(part)
            os.unlink(source)
        else:                                   # a drive without hard links
            os.rename(source, target)
    else:
        os.unlink(source)


def right_name(path, known):
    """The name from the list, keeping .zip for a packed game."""
    return os.path.splitext(known)[0] + ".zip" if path.lower().endswith(".zip") else known


def check(storage, lists, wanted, rename=False):
    systems = {}
    for entry in lists:
        for folder in entry["folders"]:
            if wanted in ("", folder):
                systems.setdefault(folder, []).append(entry["path"])
    report, loaded, last = {}, {}, None
    for folder, paths in systems.items():
        root = f"{storage}/roms/{folder}"
        if not os.path.isdir(root):
            continue
        if paths != last:
            known, endings = {}, {".zip"}
            for path in paths:
                more, kinds = read_list(path)
                known = {**more, **known}
                endings |= kinds
            loaded, last = (known, endings), paths
        known, endings = loaded
        result = {"good": 0, "misnamed": [], "unknown": [], "renamed": 0, "failed": 0, "unknown_count": 0,
                  "misnamed_count": 0}
        for path in games(root, storage, endings - {"", ".txt"}):
            shown, name = os.path.relpath(path, root), known.get(look(path))
            if name is None:
                result["unknown_count"] += 1
                result["unknown"] += [shown] if len(result["unknown"]) < SHOWN else []
            elif os.path.basename(path) == right_name(path, name):
                result["good"] += 1
            elif rename:
                try:
                    move(path, os.path.join(os.path.dirname(path), right_name(path, name)))
                    result["renamed"] += 1
                except OSError:
                    result["failed"] += 1
            else:
                result["misnamed_count"] += 1
                result["misnamed"] += [[shown, right_name(path, name)]] if len(result["misnamed"]) < SHOWN else []
        if result["good"] + result["unknown_count"] + result["misnamed_count"] + result["renamed"] + result["failed"]:
            report[folder] = result
    return report


def sort_in(storage, lists):
    """Move the games in 'import' to the folder of their system."""
    waiting = {}
    for path in games(f"{storage}/import", storage):
        waiting[path] = look(path)
    wanted, places = set(waiting.values()) - {None}, {}
    for entry in lists:
        for key, name in read_list(entry["path"])[0].items():
            if key in wanted:
                places.setdefault(key, (entry["folders"][0], name))
    report = {"moved": [], "unknown": [], "already": [], "failed": [], "moved_count": 0}
    for path, key in waiting.items():
        shown = os.path.relpath(path, f"{storage}/import")
        if key not in places:
            report["unknown"].append(shown)
            continue
        folder, name = places[key]
        name = right_name(path, name)
        try:
            os.makedirs(f"{storage}/roms/{folder}", exist_ok=True)
            move(path, f"{storage}/roms/{folder}/{name}")
        except FileExistsError:
            report["already"].append(shown)
        except OSError:
            report["failed"].append(shown)
        else:
            report["moved_count"] += 1
            report["moved"].append([shown, f"{folder}/{name}"])
    for folder, _, _ in os.walk(f"{storage}/import", topdown=False):
        if folder != f"{storage}/import":
            with contextlib.suppress(OSError):
                os.rmdir(folder)        # only works on empty folders
    return {key: value[:SHOWN] if isinstance(value, list) else value for key, value in report.items()}


def main():
    action, storage, lists = sys.argv[1:4]
    os.umask(0o002)
    storage = os.path.realpath(storage)
    with open(f"{lists}/index.json", encoding="utf-8") as file:
        entries = [{**entry, "path": f"{lists}/{entry['name']}.txt"} for entry in json.load(file)["lists"]]
    if action == "import":
        report = sort_in(storage, entries)
    else:
        report = check(storage, entries, sys.argv[4] if len(sys.argv) > 4 else "", action == "rename")
    print(json.dumps(report))


if __name__ == "__main__":
    main()
