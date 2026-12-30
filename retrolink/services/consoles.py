"""Game servers for PlayStation 2, PlayStation 3 and Xbox 360."""

from pathlib import Path

from ..fetch import Download, architecture, fetch, unzip
from .base import BIN, Service, Setting, unit


class UdpFs(Service):
    id = "udpfs"
    name = "PlayStation 2 network loading (UDPFS)"
    title, protocol, device = "UDPFS", "PS2", "playstation"
    summary = "Fast game loading for Neutrino and OPL builds with UDPFS or UDPBD"
    group = "PlayStation"
    ports = ("62966/udp",)
    layouts = ("ps2",)
    settings = (Setting("writable", "Let the PS2 save files", default=False,
                        help="Needed for virtual memory cards. Any device on the network could "
                             "then change files in the ps2 folders."),)
    insecure = "Has no password: any device on your network can read these games."
    help = "Choose UDPFS in your loader. It finds the server by itself. Put games in the ps2 share."

    version = "v0.1.7"
    SHA256 = {"amd64": "f6d9540d062458279c9007e04c2c25df1057a3b658fdd49a0311e06e8636df44",
              "arm64": "f22848e977db6e62a2c66dc7cea166d9b4c61341588fd231f54e62bb8999523f"}

    def provide(self, system, ctx, work):
        arch = architecture()
        fetch(Download("https://github.com/pcm720/udpfsd/releases/download/"
                       f"{self.version}/udpfsd-linux-{arch}-{self.version}.zip", self.SHA256[arch]),
              work / "udpfsd.zip", system.log)
        unzip(work / "udpfsd.zip", work)
        return {f"{BIN}/udpfsd": (work / "udpfsd").read_bytes()}

    def files(self, ctx):
        writable = ctx.settings["writable"]
        command = f"{BIN}/udpfsd -fsroot {ctx.storage}/ps2" + ("" if writable else " -ro")
        return {"/etc/systemd/system/retrolink-udpfs.service": unit(
            "RetroLink PlayStation 2 server", command, ctx.user,
            writable=(ctx.storage,) if writable else ())}

    def units(self, ctx):
        return {"retrolink-udpfs.service": True}


class Ps3NetSrv(Service):
    id = "ps3netsrv"
    name = "PlayStation 3 game server (ps3netsrv)"
    title, protocol, device = "ps3netsrv", "PS3", "playstation"
    summary = "Streams games and films to a PS3 with webMAN MOD"
    group = "PlayStation"
    ports = ("38008/tcp",)
    layouts = ("ps3",)
    packages = ("make", "g++")
    settings = (Setting("writable", "Let the PS3 change files", default=False,
                        help="Lets webMAN copy to and delete from the server. There is no "
                             "password, so any device on the network could do the same."),)
    insecure = "Has no password: any device on your network can read these games."
    help = "In webMAN MOD setup, add a server with the address {ip} and port 38008."

    version = "1.47.50"
    SOURCE = Download("https://github.com/aldostools/webMAN-MOD/releases/download/1.47.50/"
                      "ps3netsrv_20261110_linux.zip",
                      "47b8cb4dfdd6aabad011cefaf4e27e36e4f2d3d4e796b76472fc0b86b296b081")

    def provide(self, system, ctx, work):
        # Built from the bundled source so that PCs and Raspberry Pis match.
        fetch(self.SOURCE, work / "ps3netsrv.zip", system.log)
        unzip(work / "ps3netsrv.zip", work)
        source = next(work.glob("ps3netsrv_*/src"))
        system.log("Building ps3netsrv, this takes a minute or two on a Raspberry Pi")
        system.run("make", "-f", "Makefile.linux", cwd=source, quiet=True)
        return {f"{BIN}/ps3netsrv": (source / "ps3netsrv").read_bytes()}

    def files(self, ctx):
        return {"/etc/systemd/system/retrolink-ps3netsrv.service": unit(
            "RetroLink PlayStation 3 server", f"{BIN}/ps3netsrv {ctx.storage}/ps3 38008", ctx.user,
            writable=(ctx.storage,) if ctx.settings["writable"] else ())}

    def units(self, ctx):
        return {"retrolink-ps3netsrv.service": True}


class NetIso(Service):
    id = "netiso"
    name = "Xbox 360 game server (NetISO)"
    title, protocol, device = "NetISO", "Xbox 360", "xbox"
    summary = "Streams ISO files to a modified Xbox 360 running the NetISO plugin"
    group = "DOS, Windows and Xbox"
    ports = ("4323/tcp",)
    layouts = ("xbox360",)
    placeholders = ("roms/microsoft/xbox360/iso/_add-games-here.iso",)   # it exits without any ISO
    insecure = "Has no password: any device on your network can read these games."
    help = "Point the NetISO plugin on the console at {ip}. Restart this service after adding games."

    version = "v0.0.7"
    BUILDS = {"amd64": ("x86_64", "0b8df47444cfdddf39349589b1c8869729ee6bccdd5ecc30ad29ac7c44e7fe61"),
              "arm64": ("aarch64", "428f8543cfa3888899b5bc3a902d96f41d0f5c1afd964a4b7b0ff63910baf5f9")}

    def provide(self, system, ctx, work):
        arch, checksum = self.BUILDS[architecture()]
        fetch(Download(f"https://github.com/tuxuser/netiso-srv/releases/download/{self.version}/"
                       f"netiso-srv-{arch}-unknown-linux-musl.zip", checksum),
              work / "netiso.zip", system.log)
        unzip(work / "netiso.zip", work)
        program = next(path for path in Path(work).rglob("netiso-srv") if path.is_file())
        return {f"{BIN}/netiso-srv": program.read_bytes()}

    def files(self, ctx):
        return {"/etc/systemd/system/retrolink-netiso.service": unit(
            "RetroLink Xbox 360 server", f"{BIN}/netiso-srv -r {ctx.storage}/xbox360/iso", ctx.user)}

    def units(self, ctx):
        return {"retrolink-netiso.service": True}
