"""Finds out what kind of computer connects over SMB.

Windows says which version it is in its first sign-in message (NTLMSSP type 1), before any password is involved.
Only those messages are looked at. Older systems are recognised by Samba, which logs its guess on connecting.
"""

import ctypes
import re
import socket
import struct

# Lets through only: TCP, not a later fragment, to port 445, holding an SMB2 "session setup" request
_FILTER = ((0x30, 0, 0, 9), (0x15, 0, 14, 6), (0x28, 0, 0, 6), (0x45, 12, 0, 0x1FFF), (0xB1, 0, 0, 0), (0x48, 0, 0, 2),
           (0x15, 0, 9, 445), (0x50, 0, 0, 12), (0x54, 0, 0, 0xF0), (0x74, 0, 0, 2), (0x0C, 0, 0, 0), (0x07, 0, 0, 0),
           (0x40, 0, 0, 4), (0x15, 0, 2, 0xFE534D42), (0x48, 0, 0, 16), (0x15, 1, 0, 0x0100), (0x06, 0, 0, 0),
           (0x06, 0, 0, 4096))
_HELLO = b"NTLMSSP\0\x01\0\0\0"
_WINDOWS = {(5, 0): "Windows 2000", (5, 1): "Windows XP", (5, 2): "Windows XP or Server 2003", (6, 0): "Windows Vista",
            (6, 1): "Windows 7", (6, 2): "Windows 8", (6, 3): "Windows 8.1"}
# What Samba calls them
_SAMBA = {"WfWg": "Windows for Workgroups", "Win95": "Windows 95, 98 or Me", "WinNT": "Windows NT", "Win2K": "Windows 2000",
          "WinXP": "Windows XP", "WinXP64": "Windows XP", "Win2K3": "Windows Server 2003", "OS2": "OS/2", "OSX": "Mac OS X",
          "CIFSFS": "Linux"}
_OLD = ("Windows for", "Windows 9", "Windows NT", "Windows 2000", "Windows XP", "Windows Server 2003", "OS/2")


def windows(packet):
    """The Windows version in a first sign-in message, or ""."""
    at = packet.find(_HELLO)
    if at < 0 or len(packet) < at + 40 or not struct.unpack_from("<I", packet, at + 12)[0] & 0x02000000:
        return ""
    major, minor, build = struct.unpack_from("<BBH", packet, at + 32)
    if not build:       # Samba, and so most Linux file managers, claim to be a Windows without a build number
        return ""
    if major == 10:
        return "Windows 11" if build >= 22000 else "Windows 10"
    return _WINDOWS.get((major, minor), "")


def sender(packet):
    return socket.inet_ntoa(packet[12:16])


def samba(message):
    """(address, computer name, system) from a line Samba logs when someone opens a share, or None."""
    parts = message.split("|")
    if len(parts) < 8 or parts[0] != "+" or parts[6] != "connect":
        return None
    ip, name = parts[1].removeprefix("::ffff:"), parts[2]
    # Without a name Samba gives the address again
    named = re.fullmatch(r"[A-Za-z0-9_.-]{1,40}", name) and not re.fullmatch(r"[0-9.:_]+|smbclient|localhost", name)
    return ip, name.upper() if named else "", _SAMBA.get(parts[3], "")


def kind(system):
    """The kind of device a system runs on, or "" when it says too little."""
    if not system:
        return ""
    return "windows" if system.startswith(_OLD) else "modern"


def listen(found):
    """Calls found(address, system) whenever a Windows computer signs in. Doesn't return."""
    with socket.socket(socket.AF_PACKET, socket.SOCK_DGRAM, socket.htons(0x0800)) as sock:
        code = ctypes.create_string_buffer(b"".join(struct.pack("=HBBI", *step) for step in _FILTER))
        sock.setsockopt(socket.SOL_SOCKET, 26, struct.pack("@HP", len(_FILTER), ctypes.addressof(code)))   # SO_ATTACH_FILTER
        while True:
            packet, source = sock.recvfrom(4096)
            if source[2] != socket.PACKET_OUTGOING:       # those are this server signing in to a NAS
                system = windows(packet)
                if system:
                    found(sender(packet), system)
