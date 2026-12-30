"""Makes a floppy image that connects a DOS PC to the EtherDFS service."""

import re
import struct
import tempfile
import zipfile
from pathlib import Path

from .fetch import Download, fetch
from .system import RetroLinkError

CACHE = "/var/lib/retrolink/downloads"
ETHERDFS = Download("https://downloads.sourceforge.net/project/etherdfs/etherdfs/v0.8.3/etherdfs.zip",
                    "94f0be831b24ad2a65d38141432af08c8bfdc06fb692201460184ff53aae94a2")
CRYNWR = Download("https://www.ibiblio.org/pub/micro/pc-stuff/freedos/files/repositories/1.3/net/"
                  "crynwr.zip", "fd18758586d3efa7cf9cd9a69f3b61a79f2d5d5f46a97cc781a66bd28a5b5ec2")

# id: (name, driver, arguments). {irq} and {io} are only asked for when used.
CARDS = {
    "ne2000": ("NE2000 or compatible (ISA)", "NE2000", "0x60 {irq} {io}"),
    "ne1000": ("NE1000 or compatible (8-bit ISA)", "NE1000", "0x60 {irq} {io}"),
    "3c509": ("3Com EtherLink III 3C509 (ISA)", "3C509", "0x60"),
    "3c503": ("3Com EtherLink II 3C503 (ISA)", "3C503", "0x60 {irq} {io}"),
    "smc": ("SMC or Western Digital 8003/8013 (ISA)", "SMC_WD", "0x60 {irq} {io}"),
    "rtl8139": ("Realtek 8139 (PCI)", "RTSPKT", "0x60"),
    "pcnet": ("AMD PCnet (PCI, most virtual machines)", "PCNTPK", "INT=0x60"),
    "none": ("My packet driver is already set up", None, ""),
}
# sectors, sectors per cluster, root entries, media byte, sectors per FAT, per track
SIZES = {"1440": (2880, 1, 224, 0xF0, 9, 18), "720": (1440, 2, 112, 0xF9, 3, 9),
         "1200": (2400, 1, 224, 0xF9, 7, 15), "360": (720, 2, 112, 0xFD, 2, 9)}


def floppy(files, size="1440", label="RETROLINK"):
    """A FAT12 disk image holding {8.3 name: bytes} in the root folder."""
    sectors, cluster, entries, media, fat_size, track = SIZES[size]
    boot = bytearray(512)
    boot[:3] = b"\xeb\x3c\x90"
    boot[3:11] = b"MSDOS5.0"
    struct.pack_into("<HBHBHHBHHHII", boot, 11, 512, cluster, 1, 2, entries, sectors, media, fat_size,
                     track, 2, 0, 0)
    struct.pack_into("<BBBI11s8s", boot, 36, 0, 0, 0x29, 0x52455452, label.ljust(11).encode(), b"FAT12   ")
    # Booting from it by mistake prints a message instead of hanging silently
    message = b"This is a RetroLink setup disk. Start DOS first, then run A:CONNECT\r\n\0"
    boot[62:86] = bytes.fromhex("31c08ed8be567cac84c0740ab40ebb0700cd10ebf1f4ebfd")
    boot[86:86 + len(message)] = message
    boot[510:] = b"\x55\xaa"

    fat, folder, data = [0xF00 | media, 0xFFF], bytearray(), bytearray()
    stamp = struct.pack("<HH", 0, (2026 - 1980) << 9 | 1 << 5 | 1)
    folder += label.ljust(11).encode() + b"\x08" + bytes(10) + stamp + bytes(6)
    for name, content in files.items():
        stem, _, extension = name.partition(".")
        first, count = (len(fat), -(-len(content) // (cluster * 512))) if content else (0, 0)
        fat += [first + n + 1 for n in range(count - 1)] + ([0xFFF] if count else [])
        data += content.ljust(count * cluster * 512, b"\0")
        folder += (stem.ljust(8) + extension.ljust(3)).encode("ascii") + b"\x20" + bytes(10) + stamp
        folder += struct.pack("<HI", first, len(content))

    reserved = 1 + 2 * fat_size + entries * 32 // 512
    if len(data) > (sectors - reserved) * 512 or len(folder) > entries * 32:
        raise RetroLinkError("These files do not fit on that size of floppy disk")
    packed = bytearray()
    for low, high in zip(fat[::2], fat[1::2] + [0] * (len(fat) % 2), strict=True):
        packed += (low | high << 12).to_bytes(3, "little")
    table = bytes(packed).ljust(fat_size * 512, b"\0")
    image = bytes(boot) + table * 2 + bytes(folder).ljust(entries * 32, b"\0") + bytes(data)
    return image.ljust(sectors * 512, b"\0")


def cached(system, download, name):
    path = system.path(f"{CACHE}/{name}")
    if not path.is_file():
        with tempfile.TemporaryDirectory(prefix="retrolink-") as work:
            fetch(download, Path(work) / name, system.log)
            system.write(f"{CACHE}/{name}", (Path(work) / name).read_bytes())
    return zipfile.ZipFile(path)


def build(system, card="ne2000", drive="F", size="1440", irq="10", io="0x300"):
    """The whole setup disk, as bytes."""
    if card not in CARDS:
        raise RetroLinkError(f"Choose a network card from: {', '.join(CARDS)}")
    if size not in SIZES:
        raise RetroLinkError(f"Choose a disk size from: {', '.join(SIZES)}")
    if not re.fullmatch(r"[D-Zd-z]", str(drive)):
        raise RetroLinkError("Choose a drive letter from D to Z")
    if not re.fullmatch(r"[2-9]|1[0-5]", str(irq)):
        raise RetroLinkError("The IRQ must be a number from 2 to 15")
    if not re.fullmatch(r"0x[0-9A-Fa-f]{3}", str(io)):
        raise RetroLinkError("The I/O address must look like 0x300")
    drive = drive.upper()
    name, driver, arguments = CARDS[card]
    command = f"{driver} {arguments.format(irq=irq, io=io)}" if driver else ""

    with cached(system, ETHERDFS, "etherdfs-0.8.3.zip") as archive:
        files = {"ETHERDFS.EXE": archive.read("ETHERDFS.EXE"), "ETHERDFS.TXT": archive.read("ETHERDFS.TXT")}
    if driver:
        with cached(system, CRYNWR, "crynwr-1.3.zip") as archive:
            found = {Path(n).name.upper(): n for n in archive.namelist()}
            files[f"{driver}.COM"] = archive.read(found[f"{driver}.COM"])
            files["GPL.TXT"] = archive.read(found["GPL.DOC"])

    load = f"echo Starting the network card...\n{command}\n" if driver else ""
    connect = (f"@echo off\n{load}echo Connecting drive {drive}: to RetroLink...\n"
               f"ETHERDFS :: C-{drive}\n")
    install = f"""\
@echo off
echo Copying RetroLink to C:\\RETROLNK
if not exist C:\\RETROLNK\\NUL md C:\\RETROLNK
copy *.* C:\\RETROLNK
echo.
echo Done. To connect, type:  C:\\RETROLNK\\START
echo To connect every time, add this as the last line of C:\\AUTOEXEC.BAT:
echo   CALL C:\\RETROLNK\\START.BAT
"""
    start = "@echo off\nC:\nCD \\RETROLNK\nCALL CONNECT.BAT\nCD \\\n"
    readme = f"""\
RETROLINK SETUP DISK

This connects drive {drive}: to the "dos" folder on RetroLink.
Needs MS-DOS 5.0 or later and a wired network.

  Card:    {name}
  Command: {command or "none, using the driver you already load"}

TRY IT      Put the disk in, go to it (A:) and type  CONNECT
KEEP IT     Type  INSTALL  to copy everything to C:\\RETROLNK
UNLOAD      Type  ETHERDFS /U

If the card is not found, its IRQ or address is probably different.
Edit CONNECT.BAT, or make a new disk with the right values.

ETHERDFS is by Mateusz Viste (MIT license, see ETHERDFS.TXT).
"""
    if driver:
        readme += """\
The card driver is from the Crynwr packet driver collection
(GPL, see GPL.TXT). Its source code is in this file:
""" + CRYNWR.url.replace("/net/", "/net/\n") + "\n"
    texts = {"CONNECT.BAT": connect, "INSTALL.BAT": install, "START.BAT": start, "README.TXT": readme}
    files.update({n: text.replace("\n", "\r\n").encode("ascii") for n, text in texts.items()})
    return floppy(files, size)
