import os
import struct
import tempfile
import unittest
from pathlib import Path

from retrolink import dosdisk
from retrolink.etherdfs import Server, checksum

MAC, PC = b"\x02server"[:6], b"\x02dospc"
ROOT_SEARCH = 0x16


class DosTests(unittest.TestCase):
    def setUp(self):
        temporary = tempfile.TemporaryDirectory()
        self.addCleanup(temporary.cleanup)
        self.outside = Path(temporary.name) / "secret"
        self.outside.mkdir()
        (self.outside / "KEY.TXT").write_text("private")
        self.root = Path(temporary.name) / "dos"
        self.root.mkdir()
        self.log = []
        self.server = Server(MAC, [self.root], self.log.append)
        self.sequence = 0

    def frame(self, action, data=b"", drive=2, target=MAC, summed=True):
        self.sequence = (self.sequence + 1) % 256
        body = bytes([0x82 if summed else 2, self.sequence, drive, action]) + data
        return (target + PC + b"\xed\xf5" + bytes(38)
                + struct.pack("<HH", 56 + len(body), checksum(body) if summed else 0) + body)

    def ask(self, action, data=b"", **options):
        answer = self.server.reply(self.frame(action, data, **options))
        self.assertIsNotNone(answer)
        self.assertEqual(answer[:12], PC + MAC)
        self.assertEqual(struct.unpack_from("<H", answer, 52)[0], len(answer))
        self.assertEqual(answer[57], self.sequence)
        if answer[56] & 0x80:
            self.assertEqual(struct.unpack_from("<H", answer, 54)[0], checksum(answer[56:]))
        return struct.unpack_from("<H", answer, 58)[0], answer[60:]

    def names(self, pattern=b"\\????????.???", attributes=ROOT_SEARCH):
        found, (code, data) = [], self.ask(0x1B, bytes([attributes]) + pattern)
        mask = pattern.rpartition(b"\\")[2].partition(b".")
        while code == 0:
            found.append(data[1:12].decode("cp437"))
            code, data = self.ask(0x1C, data[20:24] + bytes([attributes]) + mask[0].ljust(8) + mask[2].ljust(3))
        self.assertEqual(code, 0x12)
        return found

    def open(self, name, mode=0, action=0x16):
        code, data = self.ask(action, struct.pack("<HHH", mode, 0, 0) + name)
        return code, struct.unpack_from("<H", data, 20)[0] if code == 0 else None

    def test_files_open_whatever_their_case(self):
        for name in ("UPPER.TXT", "lower.txt", "Mixed.Txt"):
            (self.root / name).write_text(name)
            code, number = self.open(b"\\" + name.upper().encode())
            self.assertEqual(code, 0)
            self.assertEqual(self.ask(8, struct.pack("<IHH", 0, number, 100)), (0, name.encode()))

    def test_write_append_truncate_and_seek(self):
        code, number = self.open(b"\\NEW.BIN", action=0x17)
        self.assertEqual(code, 0)
        content = os.urandom(5000)
        for at in range(0, 5000, 1000):
            self.assertEqual(self.ask(9, struct.pack("<IH", at, number) + content[at:at + 1000]), (0, b"\xe8\x03"))
        self.assertEqual((self.root / "NEW.BIN").read_bytes(), content)
        self.assertEqual(self.ask(0x21, struct.pack("<iH", -10, number)), (0, struct.pack("<I", 4990)))
        self.ask(9, struct.pack("<IH", 100, number))
        self.assertEqual((self.root / "NEW.BIN").read_bytes(), content[:100])

    def test_folders_can_be_used_after_making_them(self):
        self.assertEqual(self.ask(3, b"\\GAMES")[0], 0)
        self.assertEqual(self.open(b"\\GAMES\\A.TXT", action=0x17)[0], 0)
        self.assertEqual(self.ask(5, b"\\GAMES")[0], 0)
        self.assertEqual(self.ask(5, b"\\NOPE")[0], 3)
        self.assertEqual(self.names(b"\\GAMES\\????????.???"), [".          ", "..         ", "A       TXT"])
        self.assertEqual(self.ask(1, b"\\GAMES")[0], 5)
        self.assertEqual(self.ask(0x13, b"\\GAMES\\????????.???")[0], 0)
        self.assertEqual(self.ask(1, b"\\GAMES")[0], 0)
        self.assertEqual(os.listdir(self.root), [])

    def test_long_names_get_short_ones_that_do_not_move(self):
        (self.root / "Long file name.txt").write_text("one")
        (self.root / "readme").write_text("r")
        (self.root / "README").write_text("R")
        self.assertEqual(sorted(self.names()), ["LONGFI~1TXT", "README     ", "README~1   "])
        (self.root / "Long file earlier.txt").write_text("two")
        self.assertIn("LONGFI~2TXT", self.names())
        _, number = self.open(b"\\LONGFI~1.TXT")
        self.assertEqual(self.ask(8, struct.pack("<IHH", 0, number, 9))[1], b"one")

    def test_nothing_outside_the_folder_is_reachable(self):
        (self.root / "LINK").symlink_to(self.outside)
        (self.root / "KEY.TXT").symlink_to(self.outside / "KEY.TXT")
        for path in (b"\\..\\SECRET\\KEY.TXT", b"\\LINK\\KEY.TXT", b"\\KEY.TXT", b"/../SECRET/KEY.TXT"):
            self.assertNotEqual(self.open(path)[0], 0, path)
            self.assertNotEqual(self.ask(0x13, path)[0], 0, path)
            self.assertNotEqual(self.open(path, action=0x17)[0], 0, path)
        self.assertEqual(self.names(), [])
        self.assertEqual((self.outside / "KEY.TXT").read_text(), "private")

    def test_links_may_lead_elsewhere_in_the_storage(self):
        (self.root / "NAS").symlink_to(self.outside)
        self.server = Server(MAC, [self.root], self.log.append, self.root.parent)
        self.assertEqual(self.open(b"\\NAS\\KEY.TXT")[0], 0)
        self.assertEqual(self.ask(3, b"\\..\\OUT")[0], 3)

    def test_rename_and_read_only(self):
        (self.root / "A.TXT").write_text("a")
        (self.root / "B.TXT").write_text("b")
        _, number = self.open(b"\\A.TXT")
        self.assertEqual(self.ask(0x11, b"\x06\\A.TXT\\B.TXT")[0], 5)
        self.assertEqual(self.ask(0x11, b"\x06\\A.TXT\\C.TXT")[0], 0)
        self.assertEqual(self.ask(8, struct.pack("<IHH", 0, number, 9))[1], b"a")
        self.assertEqual(self.ask(0x0E, b"\x01\\C.TXT")[0], 0)
        self.assertEqual(self.ask(0x0F, b"\\C.TXT")[1][8], 0x21)
        self.assertEqual(self.ask(0x13, b"\\C.TXT")[0], 5)
        self.assertEqual(self.open(b"\\C.TXT", mode=2)[0], 5)

    def test_extended_open(self):
        def go(action):
            code, data = self.ask(0x2E, struct.pack("<HHH", 0, action, 2) + b"\\X.DAT")
            return code, struct.unpack_from("<H", data, 22)[0] if data else None
        self.assertEqual(go(0x01), (2, None))
        self.assertEqual(go(0x11), (0, 2))
        self.assertEqual(go(0x11), (0, 1))
        self.assertEqual(go(0x12), (0, 3))
        self.assertEqual(go(0x10), (2, None))

    def test_repeated_request_is_carried_out_once(self):
        request = self.frame(3, b"\\ONCE")
        first = self.server.reply(request, now=100)
        self.assertEqual(self.server.reply(request, now=101), first)
        self.assertEqual(struct.unpack_from("<H", self.server.reply(request, now=200), 58)[0], 5)

    def test_label_space_and_discovery(self):
        self.assertEqual(self.names(attributes=8), ["RETROLINK  "])
        code, data = self.ask(0x0C, target=b"\xff" * 6, summed=False)
        self.assertEqual((code, len(data)), (1, 6))

    def test_bad_frames_are_ignored(self):
        good = self.frame(3, b"\\BAD")
        bad = [b"", good[:59], good[:-1], good[:-1] + b"X", b"\x02other" + good[6:],
               self.frame(3, b"\\BAD", drive=3), self.frame(0x99), self.frame(8, b"\0"), self.frame(0x1C)]
        for frame in bad:
            self.assertIsNone(self.server.reply(frame))
        for _ in range(3000):
            self.server.reply(self.frame(os.urandom(1)[0] % 0x30, os.urandom(os.urandom(1)[0])))
        self.assertEqual((self.outside / "KEY.TXT").read_text(), "private")


class DiskTests(unittest.TestCase):
    def test_every_size_holds_its_files(self):
        content = {"A.TXT": b"hello", "BIG.BIN": bytes(range(256)) * 200}
        for size, (sectors, cluster, entries, _, fat_size, _) in dosdisk.SIZES.items():
            image = dosdisk.floppy(content, size)
            self.assertEqual(len(image), sectors * 512)
            root = (1 + 2 * fat_size) * 512
            fat, start = image[512:512 + fat_size * 512], root + entries * 32
            for index, data in enumerate(content.values(), 1):
                at, length = struct.unpack_from("<HI", image, root + index * 32 + 26)
                found = b""
                while at < 0xFF8:
                    where = start + (at - 2) * cluster * 512
                    found += image[where:where + cluster * 512]
                    pair = struct.unpack_from("<H", fat, at * 3 // 2)[0]
                    at = pair >> 4 if at % 2 else pair & 0xFFF
                self.assertEqual(found[:length], data)

    def test_commands_cannot_be_slipped_in(self):
        for bad in ({"drive": "F\nDEL"}, {"irq": "5 & x"}, {"io": "0x30\n"}, {"card": "x"}, {"size": "9"}):
            with self.assertRaises(dosdisk.RetroLinkError):
                dosdisk.build(None, **bad)


if __name__ == "__main__":
    unittest.main()
