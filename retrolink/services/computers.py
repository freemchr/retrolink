"""File sharing for vintage Macs, DOS machines and anything with FTP."""

from ..system import RetroLinkError
from .base import NETWORKS, Service, Setting, allowed, interfaces, unit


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
        extra = (f"rwlist = {ctx.user}\n" if guest else "") + (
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
valid users = {ctx.user}{" nobody" if guest else ""}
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
pam_service_name=retrolink-ftp
secure_chroot_dir=/var/run/vsftpd/empty
pasv_min_port=40000
pasv_max_port=40050
max_clients=20
utf8_filesystem=YES
xferlog_enable=YES
syslog_enable=YES
""",
            "/etc/vsftpd.retrolink-users": ctx.user + "\n",
            # Debian's own rule refuses users without a login shell, like ours.
            "/etc/pam.d/retrolink-ftp": "auth required pam_unix.so\n"
                                        "account required pam_unix.so\n"
                                        "session required pam_unix.so\n",
        }

    def units(self, ctx):
        return {"vsftpd.service": True}
