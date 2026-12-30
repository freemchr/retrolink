"""Folder layouts: one copy of each game, seen under the names each device expects.

Real files live in <storage>/roms/<maker>/<system>. A layout is a tree of
relative symlinks to them, for example <storage>/mister/games/SNES.

The engine runs this module as the share user, never as root, because that
user can write to the storage folder and could plant links there.
"""

import json
import os
import sys
from dataclasses import dataclass
from functools import cache
from pathlib import Path


@dataclass(frozen=True)
class Layout:
    id: str
    name: str
    summary: str
    # (folder in the layout, shared folder it maps to); "" puts links at the top
    tops: tuple = (("", "roms"),)
    links: tuple = ()        # extra (system, name) links
    folders: tuple = ()      # plain folders that only this device uses
    needs_legacy: bool = False


LAYOUTS = {layout.id: layout for layout in (
    Layout("mister", "MiSTer FPGA", "Games, saves and BIOS folders for MiSTer cores",
           (("games", "roms"), ("saves", "saves"), ("savestates", "savestates"), ("BIOS", "bios")),
           links=(("nintendo/gameandwatch", "Game And Watch"), ("sega/gamegear", "GameGear2P"),
                  ("atari/st", "AtariSTUSERIO2"), ("nintendo/gameboyadvance", "GBA_accuracy"),
                  ("commodore/amiga", "MinimigUSERIO2"), ("snk/neogeo", "NeoGeo_24MHz_cpu_only"),
                  ("sony/playstation1", "PSX_DualSDRAM"), ("sega/saturn", "Saturn_DualSDRAM"),
                  ("sharp/x68000", "X68000USERIO2"), ("other/intel_x86", "ao486USERIO2")),
           folders=("wallpapers",)),
    Layout("batocera", "Batocera", "ROMS, SAVES and BIOS folders for Batocera",
           (("ROMS", "roms"), ("SAVES", "saves"), ("BIOS", "bios")),
           links=(("sega/megadrive", "msu-md"), ("sharp/mz", "mz700"), ("sharp/mz", "mz800"),
                  ("sharp/mzb", "mz2500"))),
    Layout("recalbox", "Recalbox", "ROMS, SAVES and BIOS folders for Recalbox",
           (("ROMS", "roms"), ("SAVES", "saves"), ("BIOS", "bios"))),
    Layout("retroarch", "RetroArch", "Folders named after RetroArch playlists",
           links=(("nec/pc88", "NEC - PC-8001 - PC-8801"),)),
    Layout("emuelec", "EmuELEC", "ROM folders for EmuELEC",
           links=(("nintendo/famicom", "nesh"), ("nintendo/gameboyadvance", "gbah"),
                  ("nintendo/gameboy", "gbh"), ("nintendo/gameboycolor", "gbch"),
                  ("nintendo/superfamicom", "snesh"), ("sega/gamegear", "gamegearh"),
                  ("sega/megadrive", "genh"))),
    Layout("emudeck", "EmuDeck", "ROM and BIOS folders for EmuDeck on Steam Deck",
           (("roms", "roms"), ("bios", "bios")),
           links=(("sega/megadrive", "genesis"), ("sega/megacd", "segacd"),
                  ("nintendo/3ds", "n3ds"), ("sony/playstation1", "psx"),
                  ("nintendo/gamecube", "gc"), ("capcom/cps1", "cps"))),
    Layout("retrodeck", "RetroDECK", "ROM and BIOS folders for RetroDECK",
           (("roms", "roms"), ("bios", "bios")),
           links=(("sega/megadrive", "genesis"), ("sega/megacd", "segacd"), ("capcom/cps1", "cps"))),
    Layout("pocket", "Analogue Pocket", "Assets folders for openFPGA cores",
           (("Assets", "roms"),), folders=("Cores", "Platforms", "Presets", "Saves")),
    Layout("ps2", "PlayStation 2 (OPL)", "Folders for Open PS2 Loader, over SMB or UDPFS",
           folders=("APPS", "ART", "CFG", "CHT", "LNG", "THM", "VMC"), needs_legacy=True),
    Layout("ps3", "PlayStation 3 (webMAN)", "Folders for ps3netsrv and webMAN MOD"),
    Layout("xbox360", "Xbox 360", "ISO folder for NetISO",
           links=(("microsoft/xbox360/iso", "iso"),)),
)}


@cache
def systems():
    return json.loads((Path(__file__).parent / "data" / "systems.json").read_text(encoding="utf-8"))


def plan(layout):
    """Yield (link path inside the storage folder, shared folder it points to)."""
    seen = set()
    wanted = [(name, source) for source, info in systems().items()
              for name in info["folders"].get(layout.id, ())]
    wanted += [(name, source) for source, name in layout.links]
    for top, shared in layout.tops:
        for name, source in wanted:
            link = "/".join(part for part in (layout.id, top, name) if part)
            if link.lower() in seen:    # SMB clients ignore case, so the first name wins
                continue
            seen.add(link.lower())
            yield link, f"{shared}/{source}"


def build(storage, layout, log=print):
    """Create a layout. Never replaces a real file or a folder with content."""
    storage = Path(storage)
    for folder in layout.folders:
        (storage / layout.id / folder).mkdir(parents=True, exist_ok=True)
    made = 0
    for name, source in plan(layout):
        link, target = storage / name, storage / source
        target.mkdir(parents=True, exist_ok=True)
        link.parent.mkdir(parents=True, exist_ok=True)
        relative = os.path.relpath(target, link.parent)
        if link.is_symlink():
            if os.readlink(link) == relative:
                continue
            link.unlink()
        elif link.is_dir() and not any(link.iterdir()):
            link.rmdir()
        elif link.exists():
            log(f"Kept {link}: it already has files in it. Move them to {target} to share them.")
            continue
        link.symlink_to(relative)
        made += 1
    log(f"{layout.name}: {made} links created")


def remove(storage, layout, log=print):
    """Remove a layout's links and empty folders. Files are never deleted."""
    storage = Path(storage)
    for name, _ in plan(layout):
        if (storage / name).is_symlink():
            (storage / name).unlink()
    base = storage / layout.id
    for folder, _, _ in os.walk(base, topdown=False):
        try:
            os.rmdir(folder)
        except OSError:
            pass
    if base.exists():
        log(f"Kept {base}: it still has your files in it")
    log(f"{layout.name}: layout removed")


if __name__ == "__main__":
    # python -m retrolink.layouts build|remove <storage> <layout>
    action, folder, layout_id = sys.argv[1:]
    try:
        {"build": build, "remove": remove}[action](folder, LAYOUTS[layout_id])
    except OSError as error:
        sys.exit(f"Could not change folders: {error}")
