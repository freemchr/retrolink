"""The web, the time and plain file access for old machines."""

import pwd

from .. import sync
from ..fetch import Download, architecture, fetch, from_tar, unzip
from ..system import RetroLinkError
from .base import BIN, Networks, SerialPort, Service, Setting, serial_ports, unit

OWN = "Environment=PYTHONPATH=/usr/lib/retrolink\n"
HOME = "10.0.0.0/8 172.16.0.0/12 192.168.0.0/16"


class OldWeb(Service):
    id = "oldweb"
    name = "Web proxy for old browsers"
    title, protocol = "Web Proxy", "HTTP"
    summary = "Opens today's websites in old browsers, or shows the web as it was in the 1990s"
    group = "Internet for Old Computers"
    ports = ("8080/tcp",)
    packages = ("python3-pil",)
    settings = (Setting("year", "Which web to show", "choice", "Today",
                        help="A year shows websites as the Internet Archive saved them around then.",
                        choices=("Today", *(str(year) for year in range(1996, 2013)))),)
    insecure = ("The proxy can read everything typed into the old browser, and sends it over your network unencrypted. "
                "Don't sign in to anything that matters.")
    help = "In the old browser, set the HTTP proxy to {ip}, port 8080. Then type addresses with http://, not https://."

    def files(self, ctx):
        return {"/etc/systemd/system/retrolink-oldweb.service": unit(
            "RetroLink web proxy", f"/usr/bin/python3 -P -B -m retrolink.oldweb 8080 {ctx.settings['year']}",
            "retrolink-oldweb", extra=f"DynamicUser=yes\nMemoryMax=600M\nInaccessiblePaths=-{ctx.storage}\n" + OWN)}

    def units(self, ctx):
        return {"retrolink-oldweb.service": True}


class Clock(Service):
    id = "clock"
    name = "Clock for old computers"
    title, protocol = "Clock", "NTP"
    summary = "Sets the clock of old Macs, DOS and Windows PCs, and Amigas over the network"
    group = "Internet for Old Computers"
    ports = ("123/udp", "37/tcp", "37/udp")
    help = ("On Mac OS 8.5 and later, open Date & Time and set the network time server to {ip}. "
            "On DOS with mTCP, run SNTP -set {ip}.")

    def files(self, ctx):
        return {"/etc/systemd/system/retrolink-clock.service": unit(
            "RetroLink clock", "/usr/bin/python3 -P -B -m retrolink.clock", "retrolink-clock",
            capabilities="CAP_NET_BIND_SERVICE", extra="DynamicUser=yes\n" + OWN)}

    def units(self, ctx):
        return {"retrolink-clock.service": True}


class Gopher(Service):
    id = "gopher"
    name = "Gopher"
    title, protocol, device = "Gopher", "Gopher", "other"
    summary = "Lets computers from before the web look through and download your files"
    group = "Internet for Old Computers"
    ports = ("70/tcp",)
    insecure = "Has no password: any device on your network can read your files. Nothing can be changed."
    help = "Open gopher://{ip}/ in a Gopher program, or in an old browser such as Netscape."

    def files(self, ctx):
        return {"/etc/systemd/system/retrolink-gopher.service": unit(
            "RetroLink Gopher server", f"/usr/bin/python3 -P -B -m retrolink.gopher 70 {ctx.storage}", ctx.user,
            capabilities="CAP_NET_BIND_SERVICE", extra=OWN)}

    def units(self, ctx):
        return {"retrolink-gopher.service": True}


class Nfs(Service):
    id = "nfs"
    name = "Unix and Linux file sharing (NFS)"
    title, protocol, device = "NFS", "NFS", "modern"
    summary = "For Linux handhelds, media players, and Unix workstations with NFS version 3"
    group = "8-bit and Other Computers"
    ports = ("2049/tcp", "111/tcp", "111/udp")
    packages = ("nfs-kernel-server",)
    settings = (Setting("writable", "Let devices save files", default=False,
                        help="There is no password, so any device on these networks could change files."),
                Networks("networks", "Networks that may connect", "text", HOME,
                         help="Such as 192.168.1.0/24. Separate several with spaces."))
    insecure = "Has no password: any device on the networks you allow can read your files."
    help = "Mount {ip}:{storage}. Folder layouts, shortcuts and a connected NAS don't show over NFS."

    def prepare(self, system, ctx):
        if not ctx.settings["networks"]:
            raise RetroLinkError("Enter at least one network, such as 192.168.1.0/24")

    def files(self, ctx):
        try:
            account = pwd.getpwnam(ctx.user)
            uid, gid = account.pw_uid, account.pw_gid
        except KeyError:
            raise RetroLinkError(f"The user '{ctx.user}' does not exist, run 'retrolink setup'") from None
        options = (f"{'rw' if ctx.settings['writable'] else 'ro'},sync,no_subtree_check,insecure,all_squash,"
                   f"anonuid={uid},anongid={gid}")
        return {"/etc/exports.d/retrolink.exports": "# Written by RetroLink. Changes will be lost.\n" + "".join(
            f"{ctx.storage} {network}({options})\n" for network in ctx.settings["networks"].split()),
            # Debian leaves this helper running when NFS stops, and then it fills the log as fast as it can
            "/etc/systemd/system/nfsdcld.service.d/retrolink.conf":
                "# Written by RetroLink. Changes will be lost.\n[Unit]\nPartOf=nfs-server.service\n"}

    def units(self, ctx):
        return {"nfs-server.service": True}


class Tftp(Service):
    id = "tftp"
    name = "Network start-up files (TFTP)"
    title, protocol, device = "TFTP", "TFTP", "other"
    summary = "Read-only downloads for network boot, routers and homebrew loaders"
    group = "8-bit and Other Computers"
    ports = ("69/udp",)
    packages = ("tftpd-hpa",)
    folders = ("tftp",)
    insecure = "Has no password: any device on your network can read the 'tftp' folder. Nothing can be changed."
    help = "Put the files in the 'tftp' folder, and point the device at {ip}."

    def files(self, ctx):
        return {"/etc/default/tftpd-hpa": f"""\
# Written by RetroLink. Changes will be lost.
TFTP_USERNAME="{ctx.user}"
TFTP_DIRECTORY="{ctx.storage}/tftp"
TFTP_ADDRESS="0.0.0.0:69"
TFTP_OPTIONS="--secure"
"""}

    def units(self, ctx):
        return {"tftpd-hpa.service": True}


class PagePictures(Service):
    id = "wrp"
    name = "Websites as pictures (WRP)"
    title, protocol = "WRP", "HTTP"
    summary = "Shows any website, even complicated ones, as a clickable picture in a very old browser"
    group = "Internet for Old Computers"
    ports = ("8081/tcp",)
    packages = ("chromium",)
    settings = (Setting("size", "Picture size", "choice", "800x600", choices=("600x400", "800x600", "1152x600")),
                Setting("colours", "Colours", "choice", "216", choices=("2", "16", "216", "256")))
    insecure = ("Anyone on your network can use it, and see what others do with it. Don't sign in to anything that "
                "matters. It needs about 1 GB of free memory.")
    help = "Open http://{ip}:8081/ in the old browser, and type the address of the site there."

    version = "4.16.0"
    BUILDS = {"amd64": "904aaffb9b8b20f9b3ccd1fff2bdf22a748adf19a6d953e2d1d32a1fe9148e60",
              "arm64": "dc7ff2c82ffa64c6776eb6054b151d583c5d1c5fc7199dfd5517e8231c3d1894"}

    def provide(self, system, ctx, work):
        arch = architecture()
        fetch(Download(f"https://github.com/tenox7/wrp/releases/download/{self.version}/"
                       f"wrp_{self.version}_linux_{arch}.tar.gz", self.BUILDS[arch]), work / "wrp.tar.gz", system.log)
        return {f"{BIN}/wrp": from_tar(work / "wrp.tar.gz", "wrp")}

    def files(self, ctx):
        return {"/etc/systemd/system/retrolink-wrp.service": unit(
            "RetroLink websites as pictures",
            f"{BIN}/wrp -l :8081 -b /usr/bin/chromium -g {ctx.settings['size']}x{ctx.settings['colours']}",
            "retrolink-wrp", extra="DynamicUser=yes\nStateDirectory=retrolink-wrp\n"
            "WorkingDirectory=/var/lib/retrolink-wrp\nEnvironment=HOME=/var/lib/retrolink-wrp\n"
            f"MemoryMax=1500M\nInaccessiblePaths=-{ctx.storage}\n")}

    def units(self, ctx):
        return {"retrolink-wrp.service": True}


class Chat(Service):
    id = "chat"
    name = "AIM and ICQ chat"
    title, protocol = "Chat", "AIM, ICQ"
    summary = "Your own server for the original AIM and ICQ programs, so old computers can chat with each other"
    group = "Internet for Old Computers"
    ports = ("5190/tcp", "9898/tcp", "4000/udp")
    insecure = "Has no passwords: anyone on your network can sign in under any name."
    help = ("In AIM or ICQ, set the server to {ip}, port 5190. Pick any screen name and password. "
            "The account is made when you sign in.")

    version = "0.25.0"
    BUILDS = {"amd64": ("x86_64", "35d0f9bbab43761769b2d789485bdae25892acc0d1f2c8f3cf6361f28d0081ea"),
              "arm64": ("arm64_arm7_raspberry_pi", "d542fb56286425b93e477b67b4db271b0985fb965b61866c6bc55547ad31b229")}

    def provide(self, system, ctx, work):
        name, checksum = self.BUILDS[architecture()]
        fetch(Download(f"https://github.com/mk6i/open-oscar-server/releases/download/v{self.version}/"
                       f"open_oscar_server.{self.version}.linux.{name}.tar.gz", checksum),
              work / "chat.tar.gz", system.log)
        return {f"{BIN}/open_oscar_server": from_tar(work / "chat.tar.gz", "open_oscar_server")}

    def files(self, ctx):
        # The programs are told which address to use next, so it has to be the real one
        start = (f"/bin/sh -c 'OSCAR_ADVERTISED_LISTENERS_PLAIN=LAN://$$(hostname -I | cut -d\" \" -f1):5190 "
                 f"exec {BIN}/open_oscar_server'")
        settings = {"OSCAR_LISTENERS": "LAN://0.0.0.0:5190", "TOC_LISTENERS": "0.0.0.0:9898",
                    "API_LISTENER": "127.0.0.1:8479", "WEBAPI_ENABLED": "false", "DISABLE_AUTH": "true",
                    "DB_PATH": "/var/lib/retrolink-chat/chat.sqlite", "LOG_LEVEL": "warn",
                    "ICBM_LEGACY_CHARSET": "Windows1252", "ICQ_LEGACY_ENABLED": "true",
                    "ICQ_LEGACY_UDP_LISTENER": "0.0.0.0:4000", "ICQ_LEGACY_AUTO_REGISTRATION": "true",
                    "ICQ_LEGACY_VERSIONS": "2,3,4,5", "ICQ_LEGACY_SESSION_TIMEOUT": "120s",
                    "ICQ_LEGACY_KEEPALIVE_INTERVAL": "120s", "ICQ_LEGACY_BROADCAST_ENABLED": "false",
                    "WEBAPI_LISTENERS": "127.0.0.1:8478"}
        return {"/etc/systemd/system/retrolink-chat.service": unit(
            "RetroLink chat server", start, "retrolink-chat",
            extra="DynamicUser=yes\nStateDirectory=retrolink-chat\nWorkingDirectory=/var/lib/retrolink-chat\n"
            + "".join(f"Environment={key}={value}\n" for key, value in settings.items()))}

    def units(self, ctx):
        return {"retrolink-chat.service": True}


class NetDrive(Service):
    id = "netdrive"
    name = "DOS disk images over the internet protocol (NetDrive)"
    title, protocol, device = "NetDrive", "DOS", "dos"
    summary = "Gives DOS PCs real drive letters from disk images, and CD-ROM drives from ISO files"
    group = "DOS, Windows and Xbox"
    ports = ("2002/udp",)
    folders = ("netdrive",)
    settings = (Setting("read_only", "Read only", default=False,
                        help="Stops DOS PCs from changing the disk images."),)
    insecure = "Has no password: any device on your network can use the disk images."
    help = ("Needs mTCP on the DOS PC. Load NETDRIVE.SYS in CONFIG.SYS, then type: "
            "netdrive connect {ip}:2002 NAME.DSK D: - images and ISO files go in the 'netdrive' folder.")

    version = "2026-12-23"
    SOURCE = Download("https://www.brutman.com/mTCP/download/mTCP_NetDrive_server-bin_2026-12-23.zip",
                      "6bc7e6d31917fc6247115ba2dd6b68ef8845f107ef34188c4ac38bb4a7b3c8df")

    def provide(self, system, ctx, work):
        fetch(self.SOURCE, work / "netdrive.zip", system.log)
        unzip(work / "netdrive.zip", work)
        return {f"{BIN}/netdrive": next(work.glob(f"*/netdrive_linux_{architecture()}")).read_bytes()}

    def files(self, ctx):
        folder = f"{ctx.storage}/netdrive"
        return {"/etc/systemd/system/retrolink-netdrive.service": unit(
            "RetroLink NetDrive server", f"{BIN}/netdrive serve -headless -image_dir {folder} -timeout 720", ctx.user,
            writable=() if ctx.settings["read_only"] else (folder,))}

    def units(self, ctx):
        return {"retrolink-netdrive.service": True}


class AdtPro(Service):
    id = "adtpro"
    name = "Apple II disk transfer (ADTPro)"
    title, protocol, device = "ADTPro", "Apple II", "other"
    summary = "Copies whole disks to and from an Apple II with an Ethernet card"
    group = "8-bit and Other Computers"
    ports = ("6502/udp",)
    packages = ("default-jre", "xvfb", "xauth")
    folders = ("roms/apple/appleii",)
    insecure = "Has no password: any device on your network can read and add Apple II disk images."
    help = ("On the Apple II, start the ADTPro disk, choose Ethernet and set the server to {ip}. "
            "Disk images are in the 'roms/apple/appleii' folder, with the ADTPro disk itself.")

    version = "2.1.0"
    SOURCE = Download("https://github.com/ADTPro/adtpro/releases/download/v_2_1_0/ADTPro-2.1.0.zip",
                      "1c24cf98e422ad65bfb72d70d496b04e302cab340a5d4fd6db24f00eefbdcfe6")
    JARS = ("ADTPro-2.1.0.jar", "AppleCommander-1.3.5.13-ac.jar", "jssc-2.9.2.jar", "slf4j-nop-1.7.9.jar")
    HOME = "/opt/retrolink/adtpro"

    def provide(self, system, ctx, work):
        fetch(self.SOURCE, work / "adtpro.zip", system.log)
        unzip(work / "adtpro.zip", work)
        return {**{f"{self.HOME}/{name}": next(work.rglob(name)).read_bytes() for name in self.JARS},
                f"{self.HOME}/ADTPRO-2.1.0.DSK": next(work.rglob("ADTPRO-2.1.0.DSK")).read_bytes()}

    def files(self, ctx):
        disks = f"{ctx.storage}/roms/apple/appleii"
        state = "/var/lib/retrolink-adtpro"
        return {
            "/etc/retrolink-adtpro.properties": "# Written by RetroLink. Changes will be lost.\nTraceEnabled=false\n"
            f"UDPServerPort=6502\nClient01xCompatibleProtocol=false\nWorkingDirectory={disks}/\n",
            # It insists on a screen, so it gets a pretend one
            "/etc/systemd/system/retrolink-adtpro.service": unit(
                "RetroLink Apple II disk transfer", "/usr/bin/xvfb-run -a /usr/bin/java -Xmx256m -cp "
                + ":".join(f"{self.HOME}/{name}" for name in self.JARS) + " org.adtpro.ADTPro ethernet", ctx.user,
                writable=(disks,), extra=f"StateDirectory=retrolink-adtpro\nWorkingDirectory={state}\n"
                f"Environment=HOME={state}\nEnvironment=ADTPRO_HOME={state}/\n"
                f"ExecStartPre=/bin/cp /etc/retrolink-adtpro.properties {state}/ADTPro.properties\n"
                f"ExecStartPre=-/bin/cp -n {self.HOME}/ADTPRO-2.1.0.DSK {disks}/\n")}

    def units(self, ctx):
        return {"retrolink-adtpro.service": True}


class Syncthing(Service):
    id = "syncthing"
    name = "Save sync (Syncthing)"
    title, protocol = "Syncthing", "Sync"
    summary = "Keeps your saves the same on this server, handhelds, phones, PCs and MiSTer"
    group = "Emulation and MiSTer"
    ports = ("22000/tcp", "22000/udp", "21027/udp")
    packages = ("syncthing",)
    folders = ("saves", "savestates")
    settings = (
        Setting("saves", "Sync saves", default=True, help="Everything in the 'saves' folder."),
        Setting("savestates", "Sync save states", default=True,
                help="Everything in 'savestates'. These only work with the same emulator on each device."),
        Setting("away", "Also sync away from home", default=False,
                help="Lets devices find this server over the internet, using Syncthing's public servers. They can't "
                     "read your saves, but they see your internet address. It may also open a port on your router."),
    )
    help = ("Install Syncthing on the other device, add this server there with the code below, then approve the "
            "device here. Changed and deleted saves are kept for 30 days in a hidden folder named .stversions.")

    def files(self, ctx):
        wanted = [name for name in self.folders if ctx.settings[name]]
        return {"/etc/systemd/system/retrolink-syncthing.service": unit(
            "RetroLink save sync",
            f"/usr/bin/syncthing serve --no-browser --no-restart --no-upgrade --skip-port-probing --home={sync.HOME} "
            f"--gui-address=unix://{sync.SOCKET}", ctx.user,
            writable=tuple(f"{ctx.storage}/{name}" for name in self.folders),
            extra=f"ExecStartPre=/usr/bin/python3 -P -B -m retrolink.sync {ctx.storage} {','.join(wanted) or 'none'} "
                  f"{'yes' if ctx.settings['away'] else 'no'}\n"
                  "StateDirectory=retrolink-syncthing\nStateDirectoryMode=0700\n"
                  f"RuntimeDirectory=retrolink-syncthing\nRuntimeDirectoryMode=0700\nEnvironment=HOME={sync.HOME}\n" + OWN)}

    def units(self, ctx):
        return {"retrolink-syncthing.service": True}


class DialUp(Service):
    id = "dialup"
    name = "Dial-up for old computers and the Dreamcast"
    title, protocol, device = "Dial-Up", "PPP", "other"
    summary = "Puts machines online that only know a modem, over a serial cable or a USB modem"
    group = "Internet for Old Computers"
    ports = ("Serial cable or phone cable",)
    packages = ("ppp", "nftables")
    insecure = "Whatever is plugged into this serial port or modem can use your network and the internet."
    help = ("On a serial cable, set the terminal program to the same speed and 8N1. Dial a BBS with ATDT and its address, such as "
            "ATDTbbs.example.com:6400. Dial any phone number, such as ATDT5551234, to go online with PPP. "
            "ATDTRETROLINK calls the BBS, if it is installed. "
            "A Dreamcast dials by itself: use any phone number, user name and password.")
    # The name servers that Dreamcast games need, because their own are long gone. RetroNAS and DreamPi use the same
    GAMES = ("46.101.91.123", "209.50.50.129")

    @property
    def settings(self):
        found = serial_ports()
        return (Setting("kind", "What is connected", "choice", "cable", choices=("cable", "dreamcast"),
                        help="'cable' is an old computer on a serial (null modem) cable. 'dreamcast' is a Dreamcast on a USB modem that "
                             "can do voice. "
                             "Most of those also need a line voltage inducer in the phone cable."),
                SerialPort("port", "Serial port or modem", "choice", found[0] if found else "", choices=found,
                           help="Plug it in first, then open this page again."),
                Setting("speed", "Speed", "choice", "38400", choices=("300", "1200", "2400", "4800", "9600", "19200", "38400", "57600", "115200"),
                        help="Only for a cable. Must be the same on the old computer."),
                Setting("flow", "Hardware flow control (RTS/CTS)", default=False,
                        help="Only for a cable that has these wires. Turn it on if text goes missing at high speeds."),
                Setting("games", "Dreamcast online games", default=True,
                        help="Only for a Dreamcast. Looks up addresses with the servers run by the Dreamcast community, "
                             "which online games need. They can see which addresses it looks up."))

    def prepare(self, system, ctx):
        if system.run("modprobe", "-n", "-q", "ppp_async", check=False, quiet=True)[0]:
            raise RetroLinkError("This system's kernel has no dial-up support. On a virtual machine, "
                                 "install Debian's standard kernel (linux-image-amd64) and restart")

    def files(self, ctx):
        chosen, run = ctx.settings, "/usr/bin/python3 -P -B -m retrolink.dialup"
        if chosen["kind"] == "cable":
            command = f"cable {chosen['port']} {chosen['speed']}{' flow' if chosen['flow'] else ''}"
        else:
            command = " ".join(("dreamcast", chosen["port"], *(self.GAMES if chosen["games"] else ())))
        return {"/etc/systemd/system/retrolink-dialup.service": unit(
            "RetroLink dial-up", f"{run} {command}", "root", writable=("/run",), capabilities="CAP_NET_ADMIN CAP_NET_RAW",
            # Only the two short helper commands marked with + have full rights
            extra=OWN + "PrivateDevices=no\nDevicePolicy=closed\n"
                  "DeviceAllow=/dev/ppp rw\nDeviceAllow=char-ttyS rw\nDeviceAllow=char-ttyUSB rw\n"
                  "DeviceAllow=char-ttyACM rw\nDeviceAllow=char-ttyAMA rw\n"
                  f"ExecStartPre=+/usr/sbin/modprobe -a ppp_async\nExecStartPre=+{run} up\nExecStopPost=+{run} down\n")}

    def units(self, ctx):
        return {"retrolink-dialup.service": True}


class Bbs(Service):
    id = "bbs"
    name = "BBS for terminal programs"
    title, protocol, device = "BBS", "Telnet", "other"
    summary = "Call this server like a BBS, look through your files and download them with ZMODEM, YMODEM or XMODEM"
    group = "Internet for Old Computers"
    ports = ("23/tcp",)
    packages = ("lrzsz",)
    folders = ("bbs", "uploads")
    settings = (Setting("uploads", "Allow uploads", default=False,
                        help="Callers can send files to the 'uploads' folder. They can't replace or delete anything."),)
    insecure = "Has no password: any device on your network can read your files."
    help = ("Dial {ip}:23 with a WiFi modem, such as ATDT{ip}:23, or use any telnet program. On a serial cable to this server, "
            "dial ATDTRETROLINK. To greet your callers, write a file called welcome.txt in the 'bbs' folder.")

    def files(self, ctx):
        uploads = ctx.settings["uploads"]
        return {"/etc/systemd/system/retrolink-bbs.service": unit(
            "RetroLink BBS", f"/usr/bin/python3 -P -B -m retrolink.bbs 23 {ctx.storage} {ctx.hostname}{' uploads' if uploads else ''}",
            ctx.user, writable=(f"{ctx.storage}/uploads",) if uploads else (), capabilities="CAP_NET_BIND_SERVICE",
            extra=OWN + "StateDirectory=retrolink-bbs\n")}

    def units(self, ctx):
        return {"retrolink-bbs.service": True}
