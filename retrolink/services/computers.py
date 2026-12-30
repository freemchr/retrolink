"""File sharing for vintage Macs, DOS machines and anything with FTP."""

from .base import Service, Setting, interfaces, unit


class Netatalk(Service):
    id = "netatalk"
    name = "Mac file sharing (AFP)"
    summary = "Shares your files with Mac OS 9, Mac OS X and later classic Macs"
    group = "Vintage Mac"
    ports = ("548/tcp", "5353/udp")
    packages = ("netatalk", "avahi-daemon")
    uses_share_password = True
    settings = (Setting("legacy", "Support older logins", default=False,
                        help="Needed by Macs before Mac OS X 10.2. Allows weak or readable "
                             "passwords, so only turn this on for a trusted network."),)
    help = ("In the Chooser or 'Connect to Server', use afp://{ip} with the user '{user}'. Needs "
            "AppleShare over TCP/IP. AppleTalk-only Macs are not supported yet.")

    def files(self, ctx):
        logins = "uams_dhx2.so" + (" uams_dhx.so uams_clrtxt.so" if ctx.settings["legacy"] else "")
        return {"/etc/netatalk/afp.conf": f"""\
; Written by RetroLink. Changes will be lost.
[Global]
server name = {ctx.hostname}
uam list = {logins}
valid shellcheck = no
zeroconf = yes
spotlight = no

[RetroLink]
path = {ctx.storage}
valid users = {ctx.user}
file perm = 0664
directory perm = 2775
"""}

    def units(self, ctx):
        return {"avahi-daemon.service": True, "netatalk.service": True}


class EtherDfs(Service):
    id = "etherdfs"
    name = "DOS network drive (EtherDFS)"
    summary = "Gives DOS PCs a network drive without needing TCP/IP"
    group = "DOS, Windows and Xbox"
    ports = ("Ethernet type EDF5, no TCP/IP",)
    packages = ("etherdfs-server",)
    folders = ("dos",)
    insecure = "Has no password: any device on the same wired network can change files in the dos folder."
    help = "On the DOS PC, load a packet driver and run: etherdfs :: C-F (maps drive F:)."

    @property
    def settings(self):
        found = interfaces()
        return (Setting("interface", "Network interface", "interface", found[0] if found else "",
                        help="The wired connection your DOS PC is on."),)

    def files(self, ctx):
        # The server insists on a lock file in /run, so give it a private one.
        return {"/etc/systemd/system/retrolink-etherdfs.service": unit(
            "RetroLink DOS network drive",
            f"/usr/sbin/ethersrv-linux -f {ctx.settings['interface']} {ctx.storage}/dos", ctx.user,
            writable=(f"{ctx.storage}/dos",), capabilities="CAP_NET_RAW",
            extra="TemporaryFileSystem=/run:mode=1777\n")}

    def units(self, ctx):
        return {"retrolink-etherdfs.service": True}


class Ftp(Service):
    id = "ftp"
    name = "FTP"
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
""",
            "/etc/vsftpd.retrolink-users": ctx.user + "\n",
            # Debian's own rule refuses users without a login shell, like ours.
            "/etc/pam.d/retrolink-ftp": "auth required pam_unix.so\n"
                                        "account required pam_unix.so\n"
                                        "session required pam_unix.so\n",
        }

    def units(self, ctx):
        return {"vsftpd.service": True}
