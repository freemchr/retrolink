"""Images of CDs, DVDs and floppies that are opened on the server, so any device can read the files on them."""

import re

from .nas import unit_name

NAME = re.compile(r"[A-Z0-9][A-Z0-9_-]{0,7}")      # short enough for DOS and every Windows

ENDINGS = (".iso", ".img", ".ima", ".vfd", ".flp", ".st")


def suggest(filename):
    """A DOS name for a file: 'Command & Conquer (Disc 1).iso' becomes COMMANDC."""
    return re.sub(r"[^A-Z0-9]", "", filename.rsplit(".", 1)[0].upper())[:8] or "DISC"


def kind(first):
    """The file system of an image, from its first 64 KiB. None when it isn't a disc."""
    marks = [first[at + 1:at + 6] for at in range(0x8000, len(first) - 6, 2048)]
    if b"CD001" in marks:
        return "iso9660"
    if b"NSR02" in marks or b"NSR03" in marks:
        return "udf"
    return "vfat" if floppy(first) else None


def floppy(first):
    """Whether this starts like a DOS or Atari ST floppy, going by the disk layout in its first sector."""
    if len(first) < 512:
        return False
    per_cluster, fats, media = first[13], first[16], first[21]
    word = [int.from_bytes(first[at:at + 2], "little") for at in (11, 14, 17, 19, 22)]
    return (word[0] == 512 and per_cluster in (1, 2, 4, 8) and 1 <= word[1] <= 8 and fats in (1, 2)
            and 0 < word[2] <= 512 and 300 <= word[3] <= 6000 and media >= 0xF0 and 1 <= word[4] <= 20)


def files(storage, user, name, source, filesystem):
    where = f"{storage}/cd/{name}"
    unit = unit_name(where)
    head = f"# Written by RetroLink. Changes will be lost.\n[Unit]\nDescription=RetroLink disc {name}\n"
    options = f"ro,loop,nosuid,nodev,noexec,uid={user},gid={user},"
    options += "fmask=0333,dmask=0222" if filesystem == "vfat" else "mode=0444,dmode=0555"
    return {
        f"/etc/systemd/system/{unit}.mount":
            head + f"\n[Mount]\nWhat={source.replace('%', '%%')}\nWhere={where}\nType={filesystem}\n"
            f"Options={options}\nLazyUnmount=yes\nTimeoutSec=20\n",
        # Opens on first use, so an image on a NAS that is off can't hold up starting
        f"/etc/systemd/system/{unit}.automount":
            head + f"\n[Automount]\nWhere={where}\n\n[Install]\nWantedBy=multi-user.target\n"}
