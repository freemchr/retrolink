"""Keeping top folders of the storage on another drive.

The folder's path never changes, so no device, share or link notices: the folder on the drive is mounted in its place.
Files are copied, compared byte by byte, and only then removed from where they were.
"""

import os
import re
import shutil
import stat
from pathlib import Path

from . import nas
from .system import RetroLinkError

HOME = "RetroLink"              # the folder on the drive that holds the moved ones
STAY = ("nas", "drives", "cd")  # these hold connections to other places
SAFE = re.compile(r"[A-Za-z0-9_-][A-Za-z0-9._-]{0,63}")
SPARE = 200 << 20


def folders(storage, games):
    """The top folders to move: the games, or everything else. Links and hidden folders stay."""
    if games:
        return ["roms"]
    return sorted(entry.name for entry in os.scandir(storage) if entry.is_dir(follow_symlinks=False)
                  and SAFE.fullmatch(entry.name) and entry.name not in ("roms", *STAY))


def files(storage, folder, drive, drive_unit):
    where = f"{storage}/{folder}"
    return {f"/etc/systemd/system/{nas.unit_name(where)}.mount":
            f"# Written by RetroLink. Changes will be lost.\n[Unit]\nDescription=RetroLink folder: {folder} on {drive}\n"
            "DefaultDependencies=no\nConflicts=umount.target\nBefore=umount.target\n"
            f"BindsTo={drive_unit}.mount\nAfter={drive_unit}.mount\n\n"
            f"[Mount]\nWhat={storage}/drives/{drive}/{HOME}/{folder}\nWhere={where}\nType=none\nOptions=bind\n\n"
            # Comes and goes with the drive
            f"[Install]\nWantedBy={drive_unit}.mount\n"}


def listing(folder):
    """What is in a folder: names, kinds, sizes, times and where links point."""
    found = {}
    for path, names, others in os.walk(folder, onerror=_stop):
        for name in names + others:
            full = os.path.join(path, name)
            info = os.lstat(full)
            kind = stat.S_IFMT(info.st_mode)
            found[os.path.relpath(full, folder)] = (
                kind, info.st_uid, info.st_gid, stat.S_IMODE(info.st_mode) if kind != stat.S_IFLNK else 0,
                info.st_size if kind == stat.S_IFREG else 0, info.st_mtime_ns if kind == stat.S_IFREG else 0,
                os.readlink(full) if kind == stat.S_IFLNK else "")
    return found


def _stop(problem):
    raise problem


def size(folder):
    total = 0
    for path, _, names in os.walk(folder, onerror=_stop):
        for name in names:
            total += os.lstat(os.path.join(path, name)).st_blocks * 512
    return total


def copy(system, source, target):
    """Copy a folder and compare every byte."""
    remove(target)
    system.run("cp", "-a", "--one-file-system", "--reflink=auto", "-T", str(source), str(target), quiet=True)
    system.run("sync", "-f", str(target), check=False, quiet=True)
    code, output = system.run("diff", "-rq", "--no-dereference", str(source), str(target), check=False, quiet=True)
    if code:
        raise RetroLinkError(f"The copy isn't the same as the original: {output.splitlines()[0] if output else 'unknown'}")


def mounted(folder):
    return os.path.ismount(folder)


def remove(folder):
    folder = Path(folder)
    if os.path.ismount(folder):
        raise RetroLinkError(f"{folder} is in use")
    if folder.is_symlink():
        raise RetroLinkError(f"{folder} is a link, so RetroLink leaves it alone")
    if folder.exists():
        shutil.rmtree(folder)
