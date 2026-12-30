"""File sharing for vintage Macs, DOS machines and anything with FTP."""

from ..system import RetroLinkError
from ..fetch import Download, fetch, unzip
from .base import BIN, NETWORKS, Service, Setting, allowed, interfaces, unit


def interface_setting(help):
    found = interfaces()
    return Setting("interface", "Network interface", "interface", found[0] if found else "", help=help)


class Netatalk(Service):
    id = "netatalk"
    name = "Mac file sharing (AFP)"
    title, protocol, device = "Netatalk", "AFP", "mac"
    summary = "Shares your files with vintage Macs, from System 6 to Mac OS X"
    group = "Vintage Mac"
    ports = ("548/tcp", "5353/udp")
    packages = ("netatalk", "avahi-daemon")
    uses_share_password = True
    insecure = "With either option on, older Macs send the share password unprotected."
    help = ("Mac OS 9 and X: connect to afp://{ip} as '{user}'. Older Macs with AppleTalk on: "
            "open the Chooser, then AppleShare. They only accept passwords of up to 8 characters.")

    @property
    def settings(self):
        return (
            Setting("legacy", "Support older logins", default=False,
                    help="Needed by Macs before Mac OS X 10.2. Allows weak or readable passwords, "
                         "so only turn this on for a trusted network."),
            Setting("appletalk", "Support AppleTalk (System 6 to Mac OS 8)", default=False,
                    help="Makes RetroLink appear in the Chooser. Also turns on older logins."),
            interface_setting("The connection your Macs are on. Only used for AppleTalk."),
            Setting("guest", "Let guests look", default=False,
                    help="Guests can open files without a password, but not change them."),
            Setting("links", "Follow links between folders", default=False,
                    help="Needed for games on a NAS that are linked into other folders."),
            NETWORKS,
        )

    def packages_for(self, ctx):
        return self.packages + (("atalkd",) if ctx.settings["appletalk"] else ())

    def prepare(self, system, ctx):
        if not ctx.settings["appletalk"]:
            return
        if system.run("modprobe", "appletalk", check=False, quiet=True)[0]:
            raise RetroLinkError("This system's kernel has no AppleTalk support. On a virtual machine, "
                                 "install Debian's standard kernel (linux-image-amd64) and restart")

    def files(self, ctx):
        appletalk = ctx.settings["appletalk"]
        old = ctx.settings["legacy"] or appletalk
        guest, networks = ctx.settings["guest"], ctx.settings["networks"]
        extra = (f"rwlist = {ctx.writers}\n" if guest else "") + (
            f"rolist = {ctx.readers}\n" if ctx.readers else "") + (
            "follow symlinks = yes\n" if ctx.settings["links"] else "") + (
            f"hosts allow = {allowed(networks)}\n" if networks else "")
        logins = ("uams_guest.so " if guest else "") + "uams_dhx2.so" + (" uams_dhx.so uams_clrtxt.so" if old else "")
        files = {"/etc/netatalk/afp.conf": f"""\
; Written by RetroLink. Changes will be lost.
[Global]
server name = {ctx.hostname}
uam list = {logins}
valid shellcheck = no
zeroconf = yes
appletalk = {"yes" if appletalk else "no"}
spotlight = no
""" + "".join(f"""
[{"RetroLink" if share.id == "retrolink" else share.id}]
path = {ctx.storage}{share.folder and "/"}{share.folder}
valid users = {ctx.everyone}{" nobody" if guest else ""}
read only = {"yes" if share.read_only else "no"}
file perm = 0664
directory perm = 2775
{extra}""" for share in ctx.shares if share.afp)}
        if appletalk:
            # Debian starts both at once, and then the Chooser misses this server after a restart
            files["/etc/systemd/system/netatalk.service.d/retrolink.conf"] = (
                "# Written by RetroLink. Changes will be lost.\n"
                "[Unit]\nWants=atalkd.service\nAfter=atalkd.service\n")
            files["/etc/modules-load.d/retrolink-appletalk.conf"] = "appletalk\n"
            # Never act as a router ("-router" or "-seed"): there may be one already, and two that
            # disagree break AppleTalk for every Mac. Without a router the Chooser works as well.
            files["/etc/netatalk/atalkd.conf"] = f'{ctx.settings["interface"]} -phase 2\n'
        return files

    def units(self, ctx):
        return {"avahi-daemon.service": True, "atalkd.service": ctx.settings["appletalk"],
                "netatalk.service": True}


class EtherDfs(Service):
    id = "etherdfs"
    name = "DOS network drive (EtherDFS)"
    title, protocol, device = "EtherDFS", "DOS", "dos"
    summary = "Gives DOS PCs a network drive without needing TCP/IP"
    group = "DOS, Windows and Xbox"
    ports = ("Ethernet type EDF5, no TCP/IP",)
    folders = ("dos",)
    insecure = "Has no password: any device on the same wired network can change files in the dos folder."
    help = "On the DOS PC, load a packet driver and run: etherdfs :: C-F (maps drive F:)."

    @property
    def settings(self):
        return (interface_setting("The wired connection your DOS PC is on."),
                Setting("read_only", "Read only", default=False, help="Stops DOS PCs from changing any files."))

    def files(self, ctx):
        return {"/etc/systemd/system/retrolink-etherdfs.service": unit(
            "RetroLink DOS network drive",
            f"/usr/bin/python3 -P -B -m retrolink.etherdfs {ctx.settings['interface']} "
            f"{ctx.storage} {ctx.storage}/dos", ctx.user,
            writable=() if ctx.settings["read_only"] else (f"{ctx.storage}/dos",), capabilities="CAP_NET_RAW",
            extra="Environment=PYTHONPATH=/usr/lib/retrolink\n" + (
                "Environment=RETROLINK_READ_ONLY=1\n" if ctx.settings["read_only"] else "") + "RuntimeDirectory=retrolink-etherdfs\n"
                  "SyslogIdentifier=retrolink-dos\n")}

    def units(self, ctx):
        return {"retrolink-etherdfs.service": True}


class EthFlop(Service):
    id = "ethflop"
    name = "DOS floppy disks over the network (ethflop)"
    title, protocol, device = "Network Floppies", "DOS", "dos"
    summary = "Gives DOS PCs a floppy drive that uses disk images on this server"
    group = "DOS, Windows and Xbox"
    ports = ("Ethernet type EFDD, no TCP/IP",)
    packages = ("ethflop",)
    folders = ("floppies",)
    insecure = "Has no password: any device on the same wired network can change the floppy images."
    help = ("Make a new setup disk, start it with CONNECT and INSTALL. Then type FLOPPY MYDISK to put the image "
            "mydisk.img from the 'floppies' folder in drive A:.")

    @property
    def settings(self):
        return (interface_setting("The wired connection your DOS PC is on."),)

    def files(self, ctx):
        return {"/etc/systemd/system/retrolink-ethflop.service": unit(
            "RetroLink network floppies", f"/usr/sbin/ethflopd -f {ctx.settings['interface']} {ctx.storage}/floppies", ctx.user,
            writable=(f"{ctx.storage}/floppies",), capabilities="CAP_NET_RAW CAP_NET_ADMIN",
            # It makes the card listen to everything, and doesn't undo that itself
            extra=f"ExecStopPost=-/usr/sbin/ip link set {ctx.settings['interface']} promisc off\n"
                  "SyslogIdentifier=retrolink-ethflop\n")}

    def units(self, ctx):
        return {"retrolink-ethflop.service": True}


class Ftp(Service):
    id = "ftp"
    name = "FTP"
    title, protocol, device = "FTP", "FTP", ""
    summary = "Simple transfers for consoles and old computers"
    group = "DOS, Windows and Xbox"
    ports = ("21/tcp", "40000-40050/tcp")
    packages = ("vsftpd",)
    uses_share_password = True
    settings = (Setting("read_only", "Read only", default=False,
                        help="Stops devices from uploading, renaming or deleting files."),)
    insecure = "FTP sends the share password unencrypted."
    help = "Connect to {ip} on port 21 with the user '{user}' and the share password."

    def files(self, ctx):
        write = "NO" if ctx.settings["read_only"] else "YES"
        return {
            "/etc/vsftpd.conf": f"""\
# Written by RetroLink. Changes will be lost.
listen=YES
listen_ipv6=NO
anonymous_enable=NO
local_enable=YES
write_enable={write}
local_umask=002
file_open_mode=0664
local_root={ctx.storage}
chroot_local_user=YES
allow_writeable_chroot=YES
userlist_enable=YES
userlist_deny=NO
userlist_file=/etc/vsftpd.retrolink-users
user_config_dir=/etc/vsftpd.retrolink.d
pam_service_name=retrolink-ftp
secure_chroot_dir=/var/run/vsftpd/empty
pasv_min_port=40000
pasv_max_port=40050
max_clients=20
utf8_filesystem=YES
xferlog_enable=YES
syslog_enable=YES
""",
            "/etc/vsftpd.retrolink-users": ctx.everyone.replace(" ", "\n") + "\n",
            **{f"/etc/vsftpd.retrolink.d/{name}": f"write_enable={write if writable else 'NO'}\n"
               for name, writable in ctx.users},
            # Debian's own rule refuses users without a login shell, like ours.
            "/etc/pam.d/retrolink-ftp": "auth required pam_unix.so\n"
                                        "account required pam_unix.so\n"
                                        "session required pam_unix.so\n",
        }

    def units(self, ctx):
        return {"vsftpd.service": True}


class WebFiles(Service):
    id = "webfiles"
    name = "Web downloads for old browsers"
    title, protocol, device = "Web Downloads", "HTTP", "other"
    summary = "Lets any old computer with a web browser download your files"
    group = "Internet for Old Computers"
    ports = ("80/tcp",)
    insecure = "Has no password: any device on your network can read your files. Nothing can be changed."
    help = "Open http://{ip}/ in the browser of the old computer."

    def files(self, ctx):
        return {"/etc/systemd/system/retrolink-webfiles.service": unit(
            "RetroLink web downloads", f"/usr/bin/python3 -P -B -m retrolink.webfiles 80 {ctx.storage}",
            ctx.user, capabilities="CAP_NET_BIND_SERVICE", extra="Environment=PYTHONPATH=/usr/lib/retrolink\n")}

    def units(self, ctx):
        return {"retrolink-webfiles.service": True}


class Tnfs(Service):
    id = "tnfs"
    name = "8-bit network drive (TNFS)"
    title, protocol, device = "TNFS", "TNFS", "atari"
    summary = "Loads disk images on a FujiNet (Atari, C64, Apple II, ADAM) or ZX Spectrum"
    group = "8-bit and Other Computers"
    ports = ("16384/tcp", "16384/udp")
    packages = ("make", "gcc", "libc6-dev", "xa65", "xxd")
    settings = (Setting("writable", "Let 8-bit computers save files", default=False,
                        help="There is no password, so any device on the network could change files."),)
    insecure = "Has no password: any device on your network can read your files."
    help = "On the FujiNet, add {ip} to the host list. On a Spectranet, mount tnfs://{ip}/."

    version = "26.1015.1"
    SOURCE = Download("https://github.com/FujiNetWIFI/tnfsd/archive/refs/tags/v26.1015.1.zip",
                      "25209ea77f9991a9f53b298b10c144274a218ef77a327674d68015360cd93359")

    def provide(self, system, ctx, work):
        fetch(self.SOURCE, work / "tnfsd.zip", system.log)
        unzip(work / "tnfsd.zip", work)
        folder = next(work.glob("tnfsd-*/src"))
        system.log("Building the TNFS server")
        system.run("make", "OS=LINUX", "ENABLE_CHROOT=no", cwd=folder, quiet=True)
        return {f"{BIN}/tnfsd": (folder.parent / "bin" / "tnfsd").read_bytes()}

    def files(self, ctx):
        writable = ctx.settings["writable"]
        return {"/etc/systemd/system/retrolink-tnfs.service": unit(
            "RetroLink 8-bit network drive", f"{BIN}/tnfsd {'' if writable else '-r '}{ctx.storage}", ctx.user,
            writable=(ctx.storage,) if writable else ())}

    def units(self, ctx):
        return {"retrolink-tnfs.service": True}
