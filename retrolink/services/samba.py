from .base import NETWORKS, Service, Setting, allowed


class Samba(Service):
    id = "samba"
    name = "Windows file sharing (SMB)"
    title, protocol, device = "Samba", "SMB", ""
    summary = "Shares your games with MiSTer, emulators, PCs and PlayStation 2"
    group = "Emulation and MiSTer"
    ports = ("445/tcp", "139/tcp", "137-138/udp")
    packages = ("samba",)
    uses_share_password = True
    settings = (
        Setting("legacy", "Support old devices (SMB1)", default=False,
                help="Needed by Open PS2 Loader, Windows 9x/XP and DOS. SMB1 and its old password "
                     "types are easy to attack, so only turn this on for a trusted network."),
        Setting("workgroup", "Workgroup", "text", "WORKGROUP", pattern=r"[A-Za-z0-9_-]{1,15}"),
        Setting("mac_details", "Keep Mac file details", default=False,
                help="Keeps the icons and resource forks of classic Mac files, in the same way as Netatalk. "
                     "Turn it on if both Macs and PCs use the same files."),
        NETWORKS,
    )
    help = "Open \\\\{host} with the user '{user}' and the share password."

    def files(self, ctx):
        legacy = ctx.settings["legacy"]
        protocol = ("""\
   server min protocol = CORE
   lanman auth = yes
   ntlm auth = ntlmv1-permitted
""" if legacy else """\
   server min protocol = SMB2_10
   disable netbios = yes
   smb ports = 445
""")
        networks = ctx.settings["networks"]
        limits = f"   hosts allow = {allowed(networks)}\n   hosts deny = ALL\n" if networks else ""
        mac = ctx.settings["mac_details"]
        fruit = """\
   fruit:metadata = netatalk
   fruit:resource = file
   fruit:encoding = native
   fruit:veto_appledouble = no
   fruit:wipe_intentionally_left_blank_rfork = yes
   fruit:delete_empty_adfiles = yes
""" if mac else ""
        text = f"""\
# Written by RetroLink. Changes will be lost.
[global]
   workgroup = {ctx.settings["workgroup"].upper()}
   server string = RetroLink
   netbios name = {ctx.hostname[:15]}
   server role = standalone server
   security = user
   map to guest = never
   restrict anonymous = 2
{protocol}   unix extensions = no
   load printers = no
   disable spoolss = yes
   printcap name = /dev/null
   log file = /var/log/samba/log.%m
   max log size = 1000
   deadtime = 30
{limits}   veto files = /@eaDir/#recycle/
{fruit}   vfs objects = full_audit{" catia fruit streams_xattr" if mac else ""}
   full_audit:prefix = +|%I|%m|%a|%R|%S
   full_audit:success = connect openat
   full_audit:failure = none
   full_audit:facility = local5
   full_audit:priority = info

"""
        text += "\n".join(self.share(share, ctx) for share in ctx.shares if share.smb)
        return {"/etc/samba/smb.conf": text}

    @staticmethod
    def share(share, ctx):
        # Layouts are links to ../roms, and folders may link to a NAS, hence "wide links".
        # SMB clients can't create such links because unix extensions are off.
        return f"""\
[{share.id}]
   comment = {share.title}
   path = {ctx.storage}{share.folder and "/"}{share.folder}
   valid users = {ctx.everyone}
{f"   read list = {ctx.readers}{chr(10)}" if ctx.readers else ""}   force user = {ctx.user}
   read only = {"yes" if share.read_only else "no"}
   create mask = 0664
   directory mask = 2775
   wide links = yes
"""

    def units(self, ctx):
        return {"smbd.service": True, "nmbd.service": ctx.settings["legacy"]}

    def check(self, system, ctx):
        system.run("testparm", "-s", system.path("/etc/samba/smb.conf"), quiet=True)
