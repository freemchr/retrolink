"""Extra drives in the server: finding, connecting and preparing them. Never touches the system's own disk."""

import json
import os
import re

from . import nas
from .system import RetroLinkError

NAME = re.compile(r"[a-z][a-z0-9-]{0,14}[a-z0-9]|[a-z]")
UUID = re.compile(r"[A-Za-z0-9-]{4,40}")
DEVICE = re.compile(r"[a-z0-9]+")
# Linux keeps an owner for each file on the first kind. On the second, everything belongs to the share user
OWNED, UNOWNED = {"ext4", "ext3", "ext2", "xfs", "btrfs", "f2fs"}, {"vfat": "vfat", "exfat": "exfat", "ntfs": "ntfs3"}
SMALLEST = 16 << 20


def _blocks(system):
    try:
        return json.loads(system.run("lsblk", "-J", "-b", "-o", "NAME,TYPE,SIZE,FSTYPE,LABEL,UUID,MOUNTPOINTS,MODEL,RO",
                                     check=False, quiet=True)[1])["blockdevices"]
    except (ValueError, KeyError, TypeError):
        return []


def _family(block):
    yield block
    for child in block.get("children", []):
        yield from _family(child)


def is_empty(system, name, size, thorough=False):
    """Whether a disk holds nothing. Old Atari and Amiga disks look blank to Linux, so its contents decide.

    The quick look is for showing a list. The thorough one, before formatting, reads all of a disk of up to
    64 GB. Reading more would take hours, so there it reads the first 4 GB, the end and 1 MB in every 64.
    """
    piece = 1 << 20
    if thorough:
        whole = size if size <= 64 << 30 else 4 << 30
        spots = [*range(0, whole, piece), *range(whole, size, 64 * piece), max(0, size - piece)]
    else:
        spots = [*range(0, min(size, 4 * piece), piece), *(size // 40 * step // piece * piece for step in range(40)),
                 max(0, size - piece)]
    nothing = bytes(piece)
    try:
        with open(system.path(f"/dev/{name}"), "rb", buffering=0) as disk:
            for spot in spots:
                disk.seek(spot)
                found = disk.read(piece)
                if found != nothing[:len(found)]:
                    return False
    except OSError:
        return False
    return True


def free(system, taken=()):
    """Drives that could be connected: those with files on them, and empty ones that need preparing first."""
    found = []
    for disk in _blocks(system):
        family = list(_family(disk))
        if disk.get("type") != "disk" or not DEVICE.fullmatch(disk["name"]) or disk["name"].startswith(("zram", "loop")) \
                or any(set(b.get("mountpoints") or []) & {"/", "/boot", "/boot/efi", "/usr", "/var", "[SWAP]"} for b in family):
            continue
        model = (disk.get("model") or "").strip() or disk["name"]
        for block in family:
            if block.get("children") or any(block.get("mountpoints") or []) or not DEVICE.fullmatch(block["name"]):
                continue
            item = {"device": block["name"], "model": model, "size": block["size"] or 0, "label": block.get("label") or ""}
            kind = block.get("fstype")
            if kind in OWNED or kind in UNOWNED:
                if block.get("uuid") and UUID.fullmatch(block["uuid"]) and block["uuid"] not in taken:
                    found.append({**item, "uuid": block["uuid"], "fstype": kind, "state": "ready"})
            elif block is disk and not kind and item["size"] >= SMALLEST:
                empty = not disk.get("ro") and is_empty(system, disk["name"], disk["size"])
                found.append({**item, "uuid": "", "fstype": "", "state": "empty" if empty else "unknown"})
    return found


def check_name(name):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise RetroLinkError("The name needs 1 to 16 lower-case letters, digits and '-', such as games2")


def files(storage, name, uuid, fstype, writable, uid, gid):
    where, device = f"{storage}/drives/{name}", nas.unit_name(f"/dev/disk/by-uuid/{uuid}")
    options = ["rw" if writable else "ro", "nosuid", "nodev", "noexec"]
    if fstype in UNOWNED:
        options += [f"uid={uid}", f"gid={gid}", "fmask=0113", "dmask=0002"]
    return {f"/etc/systemd/system/{nas.unit_name(where)}.mount":
            f"# Written by RetroLink. Changes will be lost.\n[Unit]\nDescription=RetroLink drive: {name}\n"
            "DefaultDependencies=no\nConflicts=umount.target\nBefore=umount.target\n\n"
            f"[Mount]\nWhat=/dev/disk/by-uuid/{uuid}\nWhere={where}\nType={UNOWNED.get(fstype, fstype)}\n"
            f"Options={','.join(options)}\nTimeoutSec=30\n\n"
            # Connects whenever the drive is there, so a missing one can't hold up starting
            f"[Install]\nWantedBy={device}.device\n"}


def prepare(system, device):
    """Make an empty disk usable. Refuses unless it is certain that nothing is on it."""
    match = next((item for item in free(system) if item["device"] == device), None) if isinstance(device, str) else None
    if match is None or match["state"] != "empty":
        raise RetroLinkError("That disk isn't empty, or is in use. RetroLink only prepares empty disks")
    system.log("Reading the disk first, to be sure that nothing is on it")
    if not is_empty(system, device, match["size"], thorough=True):
        raise RetroLinkError("There is something on that disk, so RetroLink left it alone")
    system.run("mkfs.ext4", "-q", "-m", "0", "-L", "retrolink", f"/dev/{device}", quiet=True)
    system.run("udevadm", "settle", "--timeout=10", check=False, quiet=True)
    uuid = system.run("blkid", "-p", "-s", "UUID", "-o", "value", f"/dev/{device}", quiet=True)[1].strip()
    if not UUID.fullmatch(uuid):
        raise RetroLinkError("The disk was prepared, but can't be read back. Unplug it and try again")
    return uuid


def connections(system, storage):
    """How each NAS is connected at the moment, by its short name."""
    try:
        mounts = json.loads(system.run("timeout", "5", "findmnt", "-J", "-t", "cifs", "-o", "TARGET,OPTIONS",
                                       check=False, quiet=True)[1])["filesystems"]
    except (ValueError, KeyError, TypeError):
        return {}
    found = {}
    for mount in mounts:
        folder, name = os.path.split(mount["target"])
        if folder == f"{storage}/nas":
            options = dict(part.partition("=")[::2] for part in mount["options"].split(","))
            found[name] = {"protocol": f"SMB {options.get('vers', '')}".strip(), "encrypted": "seal" in options,
                           "address": options.get("addr", "")}
    return found
