"""Tells old computers the time: SNTP on UDP port 123, and the older TIME protocol on TCP and UDP port 37.

The clock of this server is kept right by Debian. This only passes it on.
"""

import os
import selectors
import socket
import struct
import time

SINCE_1900 = 2208988800
SYNCED = "/run/systemd/timesync/synchronized"


def stamp(moment):
    """Seconds since 1900 and a fraction, which starts again from 0 in 2036."""
    return struct.pack(">II", (int(moment) + SINCE_1900) & 0xFFFFFFFF, int(moment % 1 * 2 ** 32))


def sntp(request, received, now=time.time, synced=True):
    """The answer to one SNTP request, or None if it isn't one."""
    if len(request) < 48 or request[0] & 7 not in (1, 3):
        return None
    version = min(max(request[0] >> 3 & 7, 1), 4)
    # Stratum 3 when Debian has set the clock from the internet, 10 when it is only the clock of this machine
    head = struct.pack(">BBbbII4s", version << 3 | 4, 3 if synced else 10, request[2] % 128, -18, 0x100, 0x1000,
                       b"\x7f\x00\x00\x01")
    return head + stamp(received) + request[40:48] + stamp(received) + stamp(now())


def main():
    choose = selectors.DefaultSelector()
    for kind, port in ((socket.SOCK_DGRAM, 123), (socket.SOCK_DGRAM, 37), (socket.SOCK_STREAM, 37)):
        door = socket.socket(socket.AF_INET, kind)
        door.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
        door.bind(("", port))
        if kind == socket.SOCK_STREAM:
            door.listen(16)
        door.setblocking(False)
        choose.register(door, selectors.EVENT_READ, port)
    while True:
        for key, _ in choose.select():
            try:
                if key.fileobj.type == socket.SOCK_STREAM:
                    link, _ = key.fileobj.accept()
                    with link:
                        link.sendall(stamp(time.time())[:4])
                    continue
                request, client = key.fileobj.recvfrom(512)
                now = time.time()
                answer = stamp(now)[:4] if key.data == 37 else sntp(request, now, synced=os.path.exists(SYNCED))
                if answer and client[1] not in (37, 123) or answer and key.data == 123:
                    key.fileobj.sendto(answer, client)
            except OSError:
                continue


if __name__ == "__main__":
    main()
