"""Puts machines online that only know dial-up.

cable DEVICE SPEED [flow]   pretends to be a Hayes modem on a serial port. Dialling a name, such as ATDTbbs.example.com:6400,
                            opens a connection to it, and RETROLINK calls its own BBS. Dialling a phone number starts an internet connection (PPP).
dreamcast DEVICE [dns ...]  answers a Dreamcast that is plugged into a real USB modem, after playing it a dial tone.
up, down                    lets the PPP connection reach the network, and puts that back afterwards.
"""

import contextlib
import math
import os
import re
import select
import socket
import subprocess
import sys
import termios
import time
import tty
from pathlib import Path

HERE, THERE = "10.77.86.1", "10.77.86.2"
FORWARD, MARK = Path("/proc/sys/net/ipv4/ip_forward"), Path("/run/retrolink-dialup-forward")
IAC, DONT, DO, WONT, WILL, SB, SE = 255, 254, 253, 252, 251, 250, 240
BINARY, ECHO, GO_AHEAD = 0, 1, 3
WORDS = {"OK": 0, "CONNECT": 1, "NO CARRIER": 3, "ERROR": 4, "BUSY": 7}


def say(text):
    print(text, flush=True)


def open_port(device, speed, flow=False):
    line = os.open(device, os.O_RDWR | os.O_NOCTTY | os.O_NONBLOCK)
    prepare(line, speed, flow)
    return line


def prepare(line, speed, flow=False):
    """8 data bits, no parity, 1 stop bit, and no processing. PPP changes this, so it is done again after it."""
    tty.setraw(line, termios.TCSANOW)
    settings = termios.tcgetattr(line)
    settings[0] = settings[1] = settings[3] = 0
    settings[2] = termios.CS8 | termios.CREAD | termios.CLOCAL | (termios.CRTSCTS if flow else 0)
    settings[4] = settings[5] = getattr(termios, f"B{speed}")
    termios.tcsetattr(line, termios.TCSANOW, settings)


def send(line, data, patience=30):
    end = time.monotonic() + patience
    while data:
        if not select.select([], [line], [], 1)[1]:
            if time.monotonic() > end:      # nobody is taking it
                return
            continue
        data = data[os.write(line, data):]


def name_servers():
    for path in ("/run/systemd/resolve/resolv.conf", "/etc/resolv.conf"):
        with contextlib.suppress(OSError):
            found = re.findall(r"^nameserver\s+(\d+\.\d+\.\d+\.\d+)\s*$", Path(path).read_text(), re.MULTILINE)
            found = [server for server in found if not server.startswith("127.")]
            if found:
                return found[:2]
    return ["9.9.9.9"]


def internet(device, speed, flow=False, servers=()):
    """Runs PPP on the line until the other side hangs up."""
    names = [word for server in servers or name_servers() for word in ("ms-dns", server)]
    subprocess.run(["/usr/sbin/pppd", device, str(speed), f"{HERE}:{THERE}", "nodetach", "local", "nolock", "noauth",
                    "crtscts" if flow else "nocrtscts", "asyncmap", "0", "noipv6", "noccp", "nodefaultroute", "noproxyarp", "ktune",
                    "lcp-echo-interval", "20", "lcp-echo-failure", "4", *names], stdin=subprocess.DEVNULL, check=False)


class Telnet:
    """Takes the control codes out of a telnet connection. A plain connection is left alone."""

    def __init__(self, offered=()):
        self.on, self.rest = False, b""
        self.offered = offered      # answers to our own offers need no answer

    def receive(self, data):
        """(text for the machine, answer for the server)"""
        data, self.rest = self.rest + data, b""
        if not self.on:
            if not re.search(rb"\xff[\xfb-\xfe]", data):
                return data, b""
            self.on = True
        text, answer, at = bytearray(), bytearray(), 0
        while at < len(data):
            if data[at] != IAC:
                text.append(data[at])
                at += 1
                continue
            word = data[at + 1] if at + 1 < len(data) else None
            if word == IAC:
                text.append(IAC)
                at += 2
            elif word == SB:
                end = data.find(bytes((IAC, SE)), at)
                if end < 0:
                    self.rest = data[at:][:1000]
                    break
                at = end + 2
            elif word is None or (word >= WILL and at + 2 >= len(data)):
                self.rest = data[at:]
                break
            elif word >= WILL:
                option = data[at + 2]
                if option in self.offered:
                    pass
                elif word == WILL:
                    answer += bytes((IAC, DO if option in (BINARY, ECHO, GO_AHEAD) else DONT, option))
                elif word == DO:
                    answer += bytes((IAC, WILL if option in (BINARY, GO_AHEAD) else WONT, option))
                at += 3
            else:
                at += 2
        return bytes(text), bytes(answer)

    def send(self, data):
        return data.replace(b"\xff", b"\xff\xff") if self.on else data


def target(number):
    """What a dialled number means: ('ppp', '', 0) or ('host', name, port), or None."""
    number = re.sub(r"^[TP]", "", number.strip().upper()).strip().strip('"')
    if re.fullmatch(r"[\d\s()*#,W+-]*\d[\d\s()*#,W+-]*", number):
        return "ppp", "", 0
    if number == "RETROLINK":
        return "host", "127.0.0.1", 23      # its own BBS
    found = re.fullmatch(r"([A-Z0-9](?:[A-Z0-9.-]{0,250}[A-Z0-9])?)(?::(\d{1,5}))?", number)
    if not found or not 0 < int(found[2] or 23) < 65536:
        return None
    return "host", found[1].lower(), int(found[2] or 23)


class Modem:
    """Answers AT commands on one serial port."""

    def __init__(self, line, speed, online):
        self.line, self.speed, self.online = line, speed, online
        self.call, self.telnet = None, None
        self.reset()

    def reset(self):
        self.echo, self.quiet, self.words, self.typed = True, False, True, b""

    def reply(self, word):
        if not self.quiet:
            text = f"{word} {self.speed}" if word == "CONNECT" else word
            send(self.line, f"\r\n{text}\r\n".encode() if self.words else f"{WORDS[word]}\r".encode())

    def hang_up(self):
        if self.call:
            self.call.close()
        self.call = None

    def key(self, code):
        """One character typed while not on a call."""
        if self.echo:
            send(self.line, bytes((code,)))
        plain = code & 0x7F         # Commodore machines send capitals with the top bit on
        if plain in (8, 20):
            self.typed = self.typed[:-1]
        elif plain == 13:
            typed, self.typed = self.typed.decode("ascii").strip(), b""
            if typed[:2].upper() == "AT":
                self.command(typed[2:].strip())
        elif 32 <= plain < 127 and len(self.typed) < 300:
            self.typed += bytes((plain,))

    def command(self, text):
        while text:
            if text[0].upper() == "D":
                return self.dial(text[1:])
            found = re.match(r"\s*([&%\\+*#]?[A-Za-z]+?)(\d*)(=[^\s;]*|\?)?;?(?=$|[\sA-Za-z&%\\+*#])", text)
            if not found:
                return self.reply("ERROR")
            word, number = found[1].upper(), int(found[2] or 0)
            text = text[found.end():]
            if word == "E":
                self.echo = number != 0
            elif word == "Q":
                self.quiet = number == 1
            elif word == "V":
                self.words = number != 0
            elif word in ("Z", "&F"):
                self.hang_up()
                self.reset()
            elif word == "H":
                self.hang_up()
            elif word == "I":
                send(self.line, b"\r\nRetroLink modem\r\n")
            elif word == "O":
                return self.talk() if self.call else self.reply("NO CARRIER")
        return self.reply("OK")

    def dial(self, number):
        self.hang_up()
        found = target(number)
        if not found:
            return self.reply("ERROR")
        kind, host, port = found
        if kind == "ppp":
            say("Starting an internet connection")
            self.reply("CONNECT")
            self.online()
            say("The internet connection ended")
            return self.reply("NO CARRIER")
        say(f"Calling {host} port {port}")
        try:
            self.call = socket.create_connection((host, port), timeout=20)
        except (OSError, UnicodeError) as problem:
            say(f"{host} didn't answer: {problem}")
            return self.reply("BUSY" if isinstance(problem, ConnectionRefusedError) else "NO CARRIER")
        self.telnet = Telnet()
        self.reply("CONNECT")
        return self.talk()

    def talk(self):
        """Passes everything on, until the call ends or someone waits a second, types +++ and waits again."""
        pluses, last = 0, 0.0
        while True:
            ready = select.select([self.line, self.call], [], [], 0.2)[0]
            now = time.monotonic()
            if pluses == 3 and now - last >= 1 and self.line not in ready:
                return self.reply("OK")
            try:
                if self.line in ready:
                    data = os.read(self.line, 1024)
                    if not data:
                        raise EOFError
                    if data.strip(b"+") == b"" and (pluses or now - last >= 1) and pluses + len(data) <= 3:
                        pluses += len(data)
                    else:
                        pluses = 0
                    last = now
                    self.call.sendall(self.telnet.send(data))
                if self.call in ready:
                    data = self.call.recv(1024)
                    if not data:
                        break
                    text, answer = self.telnet.receive(data)
                    if answer:
                        self.call.sendall(answer)
                    send(self.line, text)
            except (ConnectionError, TimeoutError):
                break
        self.hang_up()
        say("The call ended")
        return self.reply("NO CARRIER")

    def run(self):
        while True:
            select.select([self.line], [], [])
            data = os.read(self.line, 1)
            if not data:
                raise EOFError
            self.key(data[0])


def dial_tone():
    """One second of 350 and 440 Hz, 8000 bytes. Never contains 16, which modems read as a command."""
    return bytes(128 + round(45 * (math.sin(math.tau * 350 * t / 8000) + math.sin(math.tau * 440 * t / 8000)))
                 for t in range(8000))


class Dreamcast:
    """Answers a Dreamcast on a USB modem that can do voice."""

    TONE = dial_tone()

    def __init__(self, line, online):
        self.line, self.online = line, online

    def ask(self, command, wanted=(b"OK",), patience=5):
        send(self.line, command.encode() + b"\r")
        heard, end = b"", time.monotonic() + patience
        while time.monotonic() < end:
            if select.select([self.line], [], [], 0.1)[0]:
                data = os.read(self.line, 256)
                if not data:
                    raise EOFError
                heard += data
                if any(word in heard for word in wanted):
                    return
                if b"ERROR" in heard or b"NO CARRIER" in heard:
                    break
        raise OSError(f"The modem said {heard[-60:].decode('ascii', 'replace').strip() or 'nothing'!r} to {command}")

    def quiet(self):
        """Back to waiting for commands, whatever it was doing."""
        time.sleep(1)
        send(self.line, b"+++")
        time.sleep(1.2)
        termios.tcflush(self.line, termios.TCIFLUSH)
        for command in ("ATH0", "ATZ0", "ATE0"):
            with contextlib.suppress(OSError):
                self.ask(command, patience=3)

    def wait_for_number(self):
        """Plays the dial tone until the Dreamcast dials. Returns when it has finished."""
        for command in ("AT+FCLASS=8", "AT+VLS=1", "AT+VSM=1,8000"):
            self.ask(command)
        self.ask("AT+VTX", (b"CONNECT",))
        say("Playing a dial tone. Waiting for the Dreamcast to dial")
        at, due, heard, number, last = 0, time.monotonic(), b"", "", 0.0
        while not number or time.monotonic() - last < 3:
            now = time.monotonic()
            if not number and now >= due:
                send(self.line, self.TONE[at:at + 1000])
                at, due = (at + 1000) % 8000, max(due + 0.125, now - 0.5)
            if select.select([self.line], [], [], 0.02)[0]:
                data = os.read(self.line, 256)
                if not data:
                    raise EOFError
                heard += data
                digits = re.findall(rb"\x10([0-9*#])", heard)
                if digits:
                    number, last = number + b"".join(digits).decode(), time.monotonic()
                heard = b"\x10" if heard.endswith(b"\x10") else b""
        send(self.line, b"\x10\x03")        # the end of the tone
        return number

    def run(self):
        while True:
            self.quiet()
            say(f"The Dreamcast dialled {self.wait_for_number()}")
            self.quiet()
            try:
                self.ask("ATA", (b"CONNECT",), 60)
            except OSError as problem:
                say(f"No connection: {problem}")
                continue
            say("Connected")
            time.sleep(1)
            self.online()
            say("The connection ended")


def rules(only_us):
    """'only_us': nothing else on this server needs forwarding, so nobody else gets it."""
    return f"""table ip retrolink_dialup {{
  chain out {{ type nat hook postrouting priority srcnat; ip saddr {THERE} masquerade; }}
  chain through {{
    type filter hook forward priority filter;
    ip saddr {THERE} accept
    ip daddr {THERE} ct state established,related accept
    {"" if only_us else f"ip daddr {THERE}"} drop
  }}
}}
"""


def nft(text, check=True):
    subprocess.run(["/usr/sbin/nft", "-f", "-"], input=text, text=True, check=check, stderr=None if check else subprocess.DEVNULL)


def up():
    down()
    only_us = FORWARD.read_text().strip() == "0"
    if only_us:
        MARK.touch()
    nft(rules(only_us))
    FORWARD.write_text("1")


def down():
    if MARK.exists():
        FORWARD.write_text("0")
        MARK.unlink()
    nft("delete table ip retrolink_dialup\n", check=False)


def main():
    kind, *rest = sys.argv[1:]
    if kind in ("up", "down"):
        return up() if kind == "up" else down()
    device, waiting = rest[0], False
    while True:
        try:
            if kind == "cable":
                speed, flow = int(rest[1]), "flow" in rest[2:]
                line = open_port(device, speed, flow)

                def online(line=line, speed=speed, flow=flow):
                    internet(device, speed, flow)
                    prepare(line, speed, flow)
                worker = Modem(line, speed, online)
            else:
                line = open_port(device, 115200)

                def online(line=line):
                    internet(device, 115200, servers=rest[1:])
                    prepare(line, 115200)
                worker = Dreamcast(line, online)
        except (OSError, termios.error):
            if not waiting:
                say(f"Waiting for {device} to be plugged in")
            waiting = True
            time.sleep(5)
            continue
        waiting = False
        say(f"Ready on {device}")
        try:
            worker.run()
        except (OSError, EOFError, termios.error) as problem:
            say(f"Starting again: {str(problem) or 'the line closed'}")
        os.close(line)
        time.sleep(3)


if __name__ == "__main__":
    main()
