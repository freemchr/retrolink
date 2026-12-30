from ..layouts import LAYOUTS
from .base import Service, Setting


class Samba(Service):
    id = "samba"
    name = "Windows file sharing (SMB)"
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
    )
    help = "Connect to \\\\{host}\\retrolink with the user '{user}' and the share password."

    def files(self, ctx):
        legacy = ctx.settings["legacy"]
        protocol = ("""\
   server min protocol = LANMAN1
   lanman auth = yes
   ntlm auth = ntlmv1-permitted
""" if legacy else """\
   server min protocol = SMB2_10
   disable netbios = yes
   smb ports = 445
""")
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

{self.share("retrolink", "Everything", ctx.storage, ctx.user)}"""
        for layout_id in ctx.layouts:
            text += "\n" + self.share(layout_id, LAYOUTS[layout_id].name,
                                      f"{ctx.storage}/{layout_id}", ctx.user, layout=True)
        return {"/etc/samba/smb.conf": text}

    @staticmethod
    def share(name, comment, path, user, layout=False):
        # Layout links point to ../roms, outside the share, hence "wide links".
        # SMB clients can't create such links because unix extensions are off.
        return f"""\
[{name}]
   comment = {comment}
   path = {path}
   valid users = {user}
   force user = {user}
   read only = no
   create mask = 0664
   directory mask = 2775
""" + ("   wide links = yes\n" if layout else "")

    def units(self, ctx):
        return {"smbd.service": True, "nmbd.service": ctx.settings["legacy"]}

    def check(self, system, ctx):
        system.run("testparm", "-s", system.path("/etc/samba/smb.conf"), quiet=True)
