"""What a service is. Each module in this package defines one or more."""

import ipaddress
import re
from dataclasses import dataclass
from pathlib import Path

from ..system import RetroLinkError

BIN = "/opt/retrolink/bin"


@dataclass(frozen=True)
class Share:
    id: str             # its name on the network
    title: str
    folder: str         # inside the storage folder, "" for all of it
    smb: bool = True
    afp: bool = False
    read_only: bool = False
    layout: bool = False


@dataclass(frozen=True)
class Setting:
    key: str
    label: str
    type: str = "bool"          # bool, text, choice or interface
    default: object = False
    help: str = ""
    choices: tuple = ()
    pattern: str = r"[A-Za-z0-9._-]{1,32}"

    def clean(self, value):
        """Validate a value. Settings end up in config files, so be strict."""
        if self.type == "bool":
            if isinstance(value, str) and value.lower() in ("yes", "true", "on", "1"):
                return True
            if isinstance(value, str) and value.lower() in ("no", "false", "off", "0"):
                return False
            if not isinstance(value, bool):
                raise RetroLinkError(f"{self.label} must be yes or no")
            return value
        allowed = interfaces() if self.type == "interface" else self.choices
        if self.type in ("choice", "interface"):
            if value not in allowed:
                raise RetroLinkError(f"{self.label} must be one of: {', '.join(allowed) or 'none found'}")
            return value
        if not isinstance(value, str) or not re.fullmatch(self.pattern, value):
            raise RetroLinkError(f"{self.label} has characters that are not allowed")
        return value


class Networks(Setting):
    """Networks that may connect. Empty means any."""

    def clean(self, value):
        try:
            found = [ipaddress.ip_network(word) for word in value.replace(",", " ").split()]
        except (AttributeError, ValueError):
            raise RetroLinkError(f"{self.label}: enter networks such as 192.168.1.0/24") from None
        return " ".join(str(network) for network in found[:20])


NETWORKS = Networks("networks", "Only allow these networks", "text", "",
                    help="Such as 192.168.1.0/24. Separate several with spaces. Leave empty to allow any.")


def allowed(networks):
    """The server itself and link-local addresses always stay allowed."""
    return f"127.0.0.1 ::1 fe80::/10 {networks}"


def interfaces():
    """Network interfaces with a MAC address, wired ones first."""
    found = []
    for path in Path("/sys/class/net").glob("*"):
        try:
            if (path / "type").read_text().strip() == "1":
                found.append(path.name)
        except OSError:
            pass
    return tuple(sorted(found, key=lambda name: (not name.startswith(("e", "en")), name)))


class SerialPort(Setting):
    """A serial port or USB modem. It may be unplugged for a while."""

    def clean(self, value):
        if not value:
            raise RetroLinkError("Plug in the USB serial adapter or USB modem first")
        if not isinstance(value, str) or not re.fullmatch(r"/dev/(serial/by-id/[\w.:+-]{1,200}|tty(S|USB|ACM|AMA)\d{1,3})", value):
            raise RetroLinkError(f"{self.label} is not a serial port")
        return value


def serial_ports():
    """USB ones first, by a name that stays the same. Then built-in ones that really exist."""
    found = sorted(str(path) for path in Path("/dev/serial/by-id").glob("*"))
    for path in sorted(Path("/sys/class/tty").glob("tty[SA]*[0-9]")):
        try:
            if path.name.startswith("ttyAMA") or (path / "type").read_text().strip() != "0":
                found.append(f"/dev/{path.name}")
        except OSError:
            pass
    return tuple(found)


@dataclass(frozen=True)
class Context:
    """Everything a service needs in order to describe itself."""
    storage: str
    user: str
    hostname: str
    settings: dict
    layouts: tuple = ()
    shares: tuple = ()       # of Share
    users: tuple = ()        # more sign-ins for devices: (name, whether they may change files)

    @property
    def everyone(self):
        return " ".join((self.user, *(name for name, _ in self.users)))

    @property
    def readers(self):
        return " ".join(name for name, writable in self.users if not writable)

    @property
    def writers(self):
        return " ".join((self.user, *(name for name, writable in self.users if writable)))


class Service:
    id = name = summary = group = ""
    title = protocol = ""    # short forms for tables
    device = ""              # the kind of device that uses it, if there is only one
    ports = ()               # shown to the user, e.g. "445/tcp"
    packages = ()
    settings = ()
    layouts = ()             # layouts this service switches on
    folders = ()             # folders it needs inside the storage folder
    placeholders = ()        # empty files it needs in order to start
    insecure = ""            # plain warning about the protocol, if it needs one
    help = ""                # how to connect
    uses_share_password = False
    version = ""             # of any program it downloads

    def packages_for(self, ctx):
        """Packages for these settings."""
        return self.packages

    def prepare(self, system, ctx):
        """Check or load what the service needs, before anything is changed."""

    def files(self, ctx):
        """{absolute path: text} of configuration to write."""
        return {}

    def units(self, ctx):
        """{systemd unit: should it be running}."""
        return {}

    def provide(self, system, ctx, work):
        """Download or build programs in the folder 'work', return {path: bytes}."""
        return {}

    def check(self, system, ctx):
        """Validate the written configuration, raising if it is wrong."""


def unit(description, command, user, *, writable=(), capabilities="", extra=""):
    """A systemd unit that can only write where it is told to."""
    paths = "".join(f"ReadWritePaths={path}\n" for path in writable)
    return f"""\
# Written by RetroLink. Changes will be lost.
[Unit]
Description={description}
Wants=network-online.target
After=network-online.target

[Service]
User={user}
ExecStart={command}
Restart=on-failure
RestartSec=5
UMask=0002
NoNewPrivileges=yes
CapabilityBoundingSet={capabilities}
AmbientCapabilities={capabilities}
ProtectSystem=strict
ProtectHome=read-only
PrivateTmp=yes
PrivateDevices=yes
ProtectKernelTunables=yes
ProtectKernelModules=yes
ProtectControlGroups=yes
RestrictSUIDSGID=yes
LockPersonality=yes
{paths}{extra}
[Install]
WantedBy=multi-user.target
"""
