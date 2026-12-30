"""Using games that live on another NAS, such as a Synology.

The NAS is mounted at <storage>/nas/<name>. Folders on it that belong to a known system are
linked into <storage>/roms, so every layout and device sees them next to the local games.

Like the layouts, everything that touches those folders runs as the share user, never as root.
"""

import json
import os
import re
import secrets
import socket
import struct
import sys
import time
from functools import cache
from pathlib import Path

from .layouts import systems
from .system import RetroLinkError

NAME = re.compile(r"[a-z][a-z0-9]{0,7}")            # short enough for DOS
HOST = re.compile(r"[A-Za-z0-9]([A-Za-z0-9.-]{0,251}[A-Za-z0-9])?")
SHARE = re.compile(r"[^\x00-\x1f\x7f/\\\"\[\]:|<>+=;,*?]{1,80}")
SKIP = {"lost+found", "homes", "surveillance", "web_packages", "activebackupforbusiness"}
DOS_SYSTEMS = {"microsoft/dos", "other/intel_x86"}

ALIASES = {
    "nintendo/superfamicom": "snes supernintendo supernes superfamicom sfc",
    "nintendo/famicom": "nes nintendo nintendoentertainmentsystem famicom",
    "nintendo/nintendo64": "n64", "nintendo/gameboy": "gb gameboy", "nintendo/gameboycolor": "gbc",
    "nintendo/gameboyadvance": "gba", "nintendo/gamecube/iso": "gc ngc gamecube",
    "sega/megadrive": "genesis megadrive segagenesis segamegadrive md",
    "sega/megacd": "segacd megacd", "sega/mastersystem": "mastersystem segamastersystem sms",
    "sony/playstation1": "psx ps1 psone playstation playstation1", "sony/playstation2": "ps2 playstation2",
    "sony/playstation3": "ps3 playstation3", "sony/playstationportable": "psp",
    "commodore/commodore64": "c64 commodore64", "commodore/amiga": "amiga", "commodore/mega65": "mega65 c65",
    "apple/macintosh": "mac macintosh oldmac classicmac vintagemac macos68k",
    "apple/appleii": "apple2 appleii", "atari/st": "atarist ataristste", "atari/2600": "atari2600",
    "microsoft/dos": "dos msdos dosgames pcdos dosbox", "nec/pcengine": "pcengine tg16 turbografx16",
}
# Real folder names on some devices, but far too common to mean anything elsewhere
GENERIC = set("games game roms rom iso isos cd dvd pkg apps app bios saves music video movies pc psn art media "
              "disks discs images files data ports tools software utilities misc other temp test".split())
# File types that only one system uses, for folders with a name that says nothing
TYPES = {
    "nintendo/superfamicom": "sfc smc", "nintendo/famicom": "nes", "nintendo/nintendo64": "z64 n64 v64",
    "nintendo/gameboy": "gb", "nintendo/gameboycolor": "gbc", "nintendo/gameboyadvance": "gba",
    "atari/st": "st stx msa", "atari/2600": "a26", "atari/7800": "a78", "commodore/amiga": "adf ipf hdf",
    "commodore/commodore64": "d64 t64 crt g64", "sega/gamegear": "gg", "sega/mastersystem": "sms",
}


def plain(text):
    return re.sub(r"[^a-z0-9]", "", text.lower())


@cache
def names():
    """Every folder name we recognise, mapped to its system. Ambiguous ones are left out."""
    found = {}
    for system, info in systems().items():
        for name in [info["name"], *(n for folders in info["folders"].values() for n in folders)]:
            found.setdefault(plain(name), set()).add(system)
    result = {name: next(iter(options)) for name, options in found.items() if len(options) == 1 and len(name) > 1}
    for system, aliases in ALIASES.items():
        if system in systems():
            result.update(dict.fromkeys(aliases.split(), system))
    return {name: system for name, system in result.items() if name not in GENERIC}


@cache
def types():
    return {ending: system for system, endings in TYPES.items() if system in systems()
            for ending in endings.split()}


def recognise(name):
    """The system a folder name stands for, also as in 'Old Macs' or 'SNES Games'."""
    name = plain(name)
    options = [name, re.sub(r"(games|roms|isos|collection)$", "", name)]
    options += [re.sub(r"^(old|vintage|classic|retro)", "", o) for o in options]
    options += [o[:-1] for o in options if o.endswith("s") and len(o) > 3]
    return next((names()[o] for o in options if o in names()), None)


def scan(root, share="", depth=3, seconds=40):
    """Work out which folders hold games for which system."""
    root, found, deadline = Path(root), [], time.monotonic() + seconds

    def visit(folder, name, level):
        system = recognise(name)
        folders, files = [], []
        try:
            with os.scandir(folder) as entries:
                for entry in entries:
                    if entry.name[0] in ".@#$" or entry.name.lower() in SKIP or entry.is_symlink():
                        continue
                    (folders if entry.is_dir() else files).append(entry.name)
        except OSError:
            return
        if not system and len(files) >= 3:
            kinds = [types().get(f.rpartition(".")[2].lower()) for f in files]
            best = max(set(kinds), key=kinds.count)
            if best and kinds.count(best) >= len(files) * 0.8:
                system = best
        path = "" if folder == root else str(folder.relative_to(root))
        if system or files:
            found.append({"folder": path, "system": system or "", "items": len(files) + len(folders)})
        if not system and level < depth and time.monotonic() < deadline and len(found) < 500:
            for child in sorted(folders, key=str.lower):
                visit(folder / child, child, level + 1)

    if not os.access(root, os.R_OK | os.X_OK):
        raise OSError(f"{root} can't be read")
    os.listdir(root)        # raises a clear error if the NAS does not answer
    visit(root, share, 0)
    return sorted(found, key=lambda f: (not f["system"], f["folder"].lower()))[:200]


def unlink(storage, name):
    """Remove the links that link() made. Links people made themselves have other names, and stay."""
    ours = re.compile(rf"{re.escape(name)}|{re.escape(name[:7])}[0-9]+")
    storage, base = Path(storage), str(Path(storage) / "nas" / name)
    places = [storage / "roms" / system for system in systems()] + [storage / "dos"]
    for place in places:
        if not place.is_dir():
            continue
        for entry in place.iterdir():
            if entry.is_symlink() and ours.fullmatch(entry.name):
                target = os.path.normpath(place / os.readlink(entry))
                if target == base or target.startswith(base + "/"):
                    entry.unlink()


def link(storage, name, links):
    """Show folders of a NAS under their system. Replaces all earlier links to it."""
    storage = Path(storage)
    unlink(storage, name)
    for folder, system in sorted(links.items()):
        if system not in systems():
            raise ValueError(f"unknown system {system}")
        target = storage / "nas" / name / folder
        for place in [storage / "roms" / system] + ([storage / "dos"] if system in DOS_SYSTEMS else []):
            place.mkdir(parents=True, exist_ok=True)
            spot, number = place / name, 2
            while os.path.lexists(spot):
                spot, number = place / f"{name[:7]}{number}", number + 1
            spot.symlink_to(os.path.relpath(target, place))


# -- mounting ------------------------------------------------------------------

def unit_name(path):
    return "-".join(re.sub(r"[^A-Za-z0-9_.]", lambda c: f"\\x{ord(c.group()):02x}", part)
                    for part in path.strip("/").split("/"))


def credentials(user, password):
    for text, what in ((user, "user name"), (password, "password")):
        if not isinstance(text, str) or not 0 < len(text) <= 256 or not text.isprintable():
            raise RetroLinkError(f"Enter the NAS {what}")
    return f"username={user}\npassword={password}\n"


def check(name, host, share):
    if not isinstance(name, str) or not NAME.fullmatch(name):
        raise RetroLinkError("The short name needs 1 to 8 lower-case letters and digits, such as synology")
    if not isinstance(host, str) or not HOST.fullmatch(host):
        raise RetroLinkError("Enter the NAS address, such as 192.168.1.10")
    if not isinstance(share, str) or not SHARE.fullmatch(share) or share != share.strip():
        raise RetroLinkError("Choose a shared folder")


def files(storage, user, name, host, share, writable):
    where = f"{storage}/nas/{name}"
    options = ["rw" if writable else "ro", f"credentials=/etc/retrolink/nas-{name}", f"uid={user}",
               f"gid={user}", "file_mode=0664", "dir_mode=0775", "iocharset=utf8", "soft",
               "echo_interval=4",      # notice within seconds that a NAS was switched off
               "nosuid", "nodev", "noexec"]
    unit = unit_name(where)
    head = f"# Written by RetroLink. Changes will be lost.\n[Unit]\nDescription=RetroLink: {name}\n"
    what = f"//{host}/{share}".replace("%", "%%")
    return {
        f"/etc/systemd/system/{unit}.mount":
            head + "Wants=network-online.target\nAfter=network-online.target\n\n"
            f"[Mount]\nWhat={what}\nWhere={where}\nType=cifs\nOptions={','.join(options)}\nTimeoutSec=10\n",
        # Connects on first use, so a NAS that is off can't hold up starting
        f"/etc/systemd/system/{unit}.automount":
            head + f"\n[Automount]\nWhere={where}\n\n[Install]\nWantedBy=multi-user.target\n"}


def explain(output):
    for code, text in (("LOGON_FAILURE", "The NAS refused that user name or password"),
                       ("ACCOUNT_LOCKED", "The NAS has locked that account"),
                       ("ACCESS_DENIED", "That user isn't allowed to use this on the NAS"),
                       ("BAD_NETWORK_NAME", "The NAS has no shared folder with that name"),
                       ("PROTOCOL", "The NAS and RetroLink have no SMB version in common. On a Synology, "
                                    "allow SMB2 or SMB3 in Control Panel > File Services > SMB"),
                       ("CONNECTION_REFUSED", "That address doesn't share files over SMB. On a Synology, "
                                              "turn it on in Control Panel > File Services > SMB"),
                       ("UNREACHABLE", "Nothing answers at that address"),
                       ("IO_TIMEOUT", "Nothing answers at that address"),
                       ("NOT_FOUND", "There is no device with that name")):
        if code in output:
            return text
    return "Could not connect to the NAS" + (f": {output.splitlines()[-1]}" if output else "")


def shares(system, host, user, password):
    """The shared folders a user can see."""
    check("x", host, "x")
    path = f"/run/retrolink-nas-{secrets.token_hex(8)}"
    system.write(path, credentials(user, password), 0o600)
    try:
        code, output = system.run("timeout", "25", "smbclient", "-g", "-L", f"//{host}", "-A", system.path(path),
                                  "-m", "SMB3", check=False, quiet=True)
    finally:
        system.delete(path)
    found = [line.split("|")[1] for line in output.splitlines() if line.startswith("Disk|")]
    if code and not found:
        raise RetroLinkError("Nothing answers at that address" if code == 124 else explain(output))
    return sorted((s for s in found if not s.endswith("$") and SHARE.fullmatch(s)), key=str.lower)


# -- finding -------------------------------------------------------------------

def read_name(packet, at):
    parts, end, jumps = [], None, 0
    while True:
        size = packet[at]
        if size >= 0xC0:
            end, jumps = end or at + 2, jumps + 1
            if jumps > 20:
                raise ValueError
            at = struct.unpack_from(">H", packet, at)[0] & 0x3FFF
        elif size:
            parts.append(packet[at + 1:at + 1 + size].decode("utf-8", "replace"))
            at += size + 1
        else:
            return parts, end or at + 1


def parse(packet):
    """The names of file servers in an mDNS answer."""
    try:
        _, _, questions, *answers = struct.unpack_from(">6H", packet)
        at, found = 12, []
        for _ in range(questions):
            at = read_name(packet, at)[1] + 4
        for _ in range(sum(answers)):
            name, at = read_name(packet, at)
            kind, _, _, size = struct.unpack_from(">HHIH", packet, at)
            at += 10
            if kind == 12 and [p.lower() for p in name] == ["_smb", "_tcp", "local"]:
                found.append(read_name(packet, at)[0][0][:63])
            at += size
        return [name for name in found if name.isprintable()]
    except (struct.error, IndexError, ValueError):
        return []


def own_address():
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
        probe.connect(("192.0.2.1", 9))     # sends nothing
        return probe.getsockname()[0]


def find(seconds=2.5):
    """Ask the local network which devices share files over SMB."""
    question = struct.pack(">6H", 0, 0, 1, 0, 0, 0) + b"\4_smb\4_tcp\5local\0" + struct.pack(">HH", 12, 0x8001)
    found = {}
    with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as link_:
        link_.setsockopt(socket.IPPROTO_IP, socket.IP_MULTICAST_TTL, 1)
        end = time.monotonic() + seconds
        try:
            own = own_address()
            for _ in range(2):
                link_.sendto(question, ("224.0.0.251", 5353))
            while (left := end - time.monotonic()) > 0:
                link_.settimeout(left)
                packet, (address, _) = link_.recvfrom(9000)
                for name in parse(packet):
                    if address != own:
                        found[address] = name
        except OSError:
            pass
    return [{"host": host, "name": name} for host, name in sorted(found.items(), key=lambda i: i[1].lower())]


if __name__ == "__main__":
    # python -m retrolink.nas scan <folder> <share> | link <storage> <name> <links as JSON>
    try:
        if sys.argv[1] == "scan":
            print(json.dumps(scan(sys.argv[2], sys.argv[3])))
        else:
            link(sys.argv[2], sys.argv[3], json.loads(sys.argv[4]))
    except (OSError, ValueError) as error:
        sys.exit(f"Could not use the NAS folders: {error}")
