import os
import pty
import select
import socket
import threading
import time
import unittest
from unittest import mock

from retrolink import dialup
from retrolink.system import RetroLinkError
from tests.test_retrolink import Case


class Wire(unittest.TestCase):
    """A pretend serial cable: self.far is the old computer's end."""

    def setUp(self):
        self.far, self.near = pty.openpty()
        dialup.prepare(self.near, 38400)
        self.addCleanup(os.close, self.far)
        self.addCleanup(os.close, self.near)
        self.online = mock.Mock()

    def hear(self, *wanted, patience=5):
        heard, end = b"", time.monotonic() + patience
        while time.monotonic() < end and not (wanted and any(word in heard for word in wanted)):
            if select.select([self.far], [], [], 0.05)[0]:
                heard += os.read(self.far, 1024)
            elif not wanted:
                break
        return heard


class ModemTests(Wire):
    def setUp(self):
        super().setUp()
        self.modem = dialup.Modem(self.near, 38400, self.online)

    def type(self, text):
        for code in text:
            self.modem.key(code)
        return self.hear()

    def test_numbers_and_names(self):
        for number, meaning in (("T555-1234", ("ppp", "", 0)), ("5551234", ("ppp", "", 0)), ("P 9,1 (03) 555", ("ppp", "", 0)),
                                ("Tbbs.example.com:6400", ("host", "bbs.example.com", 6400)), ("T BBS.EXAMPLE.COM", ("host", "bbs.example.com", 23)),
                                ("T192.0.2.1:23", ("host", "192.0.2.1", 23)), ("T", None), ("Ta:0", None), ("Ta:99999", None), ("T-x", None)):
            self.assertEqual(dialup.target(number), meaning, number)

    def test_commands(self):
        self.assertEqual(self.type(b"at\r"), b"at\r\r\nOK\r\n")
        self.assertEqual(self.type(b"\xc1\xd4\r"), b"\xc1\xd4\r\r\nOK\r\n")      # capitals from a C64
        self.assertIn(b"OK", self.type(b"ATX\x08E0\r"))
        for command in (b"AT", b"AT&F&C1&D2E0V1Q0S0=0", b"AT S7=60 L1M1", b"ATE0", b"ATH", b"ATX4&K3+FCLASS=0", b"AT\\N3%C0"):
            self.type(b"ATE0\r")
            self.assertEqual(self.type(command + b"\r").replace(command + b"\r", b""), b"\r\nOK\r\n", command)
        self.assertEqual(self.type(b"ATE0V0\r"), b"0\r")
        self.assertEqual(self.type(b"ATD?\r"), b"4\r")
        self.assertEqual(self.type(b"ATQ1\r"), b"")
        self.assertIn(b"OK", self.type(b"ATZ\r"))
        self.assertEqual(self.type(b"hello\r"), b"hello\r")

    def test_a_phone_number_goes_online(self):
        self.assertIn(b"CONNECT 38400", self.type(b"ATDT5551234\r"))
        self.online.assert_called_once()

    def test_a_call_with_escape_and_hanging_up(self):
        door = socket.create_server(("127.0.0.1", 0))
        self.addCleanup(door.close)
        os.write(self.far, b"ATE0DT127.0.0.1:%d\r" % door.getsockname()[1])
        threading.Thread(target=lambda: self.assertRaises((OSError, EOFError, ValueError), self.modem.run), daemon=True).start()
        bbs, _ = door.accept()
        self.addCleanup(bbs.close)
        bbs.settimeout(5)
        self.hear(b"CONNECT 38400\r\n")
        bbs.sendall(b"\xff\xfb\x01\xff\xfd\x18Welcome\xff\xff")
        self.assertIn(b"Welcome\xff", self.hear(b"\xff"))
        self.assertEqual(bbs.recv(99), b"\xff\xfd\x01\xff\xfc\x18")
        os.write(self.far, b"a+++b")
        time.sleep(1.3)
        self.assertEqual(bbs.recv(99), b"a+++b")
        os.write(self.far, b"+++")
        self.assertIn(b"OK", self.hear(b"OK"))
        os.write(self.far, b"ATO\r")
        time.sleep(0.3)
        bbs.sendall(b"still here")
        self.assertIn(b"still here", self.hear(b"still here"))
        bbs.close()
        self.assertIn(b"NO CARRIER", self.hear(b"NO CARRIER"))

    def test_telnet_codes_split_over_packets(self):
        telnet = dialup.Telnet()
        self.assertEqual(telnet.receive(b"a\xffb"), (b"a\xffb", b""))      # not telnet: leave it alone
        self.assertEqual(telnet.receive(b"\xff\xfb\x03x\xff"), (b"x", b"\xff\xfd\x03"))
        self.assertEqual(telnet.receive(b"\xfa\x18\x01"), (b"", b""))
        self.assertEqual(telnet.receive(b"\xff\xf0y"), (b"y", b""))
        self.assertEqual(telnet.send(b"\xff"), b"\xff\xff")


class DreamcastTests(Wire):
    def test_dial_tone_answer_and_again(self):
        self.assertNotIn(16, dialup.Dreamcast.TONE)
        self.online.side_effect = EOFError("done")
        said, tone = [], 0

        def usb_modem():
            nonlocal tone
            talking, line = False, b""
            while True:
                try:
                    data = os.read(self.far, 4096)
                except OSError:
                    return
                if talking and not data.endswith(b"\x10\x03"):
                    tone += len(data)
                    if tone >= 3000:
                        os.write(self.far, b"\x105\x101" if tone < 9000 else b"")
                        tone += 9000
                    continue
                talking = False
                line += data.replace(b"\x10\x03", b"").replace(b"+++", b"")
                while b"\r" in line:
                    command, line = line.split(b"\r", 1)
                    said.append(command.decode())
                    talking = command == b"AT+VTX"
                    os.write(self.far, b"\r\nCONNECT\r\n" if command in (b"AT+VTX", b"ATA") else b"\r\nOK\r\n")
        threading.Thread(target=usb_modem, daemon=True).start()
        with mock.patch.object(dialup, "say") as say, self.assertRaisesRegex(EOFError, "done"):
            dialup.Dreamcast(self.near, self.online).run()
        self.assertIn(mock.call("The Dreamcast dialled 51"), say.mock_calls)
        self.assertEqual(said[-1], "ATA")
        self.assertGreater(tone, 3000)


class ServiceTests(Case):
    PORT = "/dev/serial/by-id/usb-FTDI_FT232R-if00-port0"

    def unit(self):
        return (self.root / "etc/systemd/system/retrolink-dialup.service").read_text()

    def test_settings_become_a_command(self):
        self.engine.install("dialup", {"port": self.PORT, "speed": "9600", "flow": True})
        self.assertIn(f"retrolink.dialup cable {self.PORT} 9600 flow\n", self.unit())
        self.engine.install("dialup", {"kind": "dreamcast"})
        self.assertIn(f"retrolink.dialup dreamcast {self.PORT} 46.101.91.123", self.unit())
        self.engine.install("dialup", {"games": False})
        self.assertIn(f"retrolink.dialup dreamcast {self.PORT}\n", self.unit())

    def test_only_real_ports(self):
        for port in ("", "/dev/sda", "/dev/serial/by-id/../../sda", "/dev/ttyS0 x", "/dev/ttyS0\n"):
            with self.assertRaises(RetroLinkError):
                self.engine.install("dialup", {"port": port})

    def test_forwarding_is_only_for_dial_up(self):
        self.assertRegex(dialup.rules(True), r"established,related accept\n\s+drop")
        self.assertRegex(dialup.rules(False), r"accept\n\s+ip daddr 10\.77\.86\.2 drop")


if __name__ == "__main__":
    unittest.main()
