import json
from unittest import mock

from retrolink import drives
from retrolink.system import RetroLinkError
from tests.test_retrolink import Case

BIG = 20 << 20
NTFS = "0123456789ABCDEF"


def disk(name, **more):
    return {"name": name, "type": "disk", "size": BIG, "fstype": None, "label": None, "uuid": None, "mountpoints": [None],
            "model": name.upper(), "ro": False, **more}


class DriveTests(Case):
    def setUp(self):
        super().setUp()
        (self.root / "dev").mkdir()
        (self.root / "dev/sdb").write_bytes(bytes(BIG))
        (self.root / "dev/sdc").write_bytes(bytes(BIG - 9) + b"AHDI" + bytes(5))
        usb = [disk("sdd1", type="part", fstype="ntfs", uuid=NTFS, label="GAMES"),
               disk("sdd2", type="part", fstype="crypto_LUKS", uuid="1234-ABCD")]
        system = [disk("sda1", type="part", fstype="ext4", uuid="aaaa-bbbb", mountpoints=["/"]),
                  disk("sda2", type="part", fstype="ext4", uuid="cccc-dddd")]
        self.disks = [disk("sda", children=system), disk("sdb"), disk("sdc"), disk("sdd", children=usb),
                      disk("sde", fstype="ext4", uuid="eeee-ffff", mountpoints=["/mnt/mine"])]
        real = self.system.run

        def run(*command, **kwargs):
            if command[0] == "lsblk":
                return 0, json.dumps({"blockdevices": self.disks})
            if command[0] == "blkid":
                return 0, "9999-0000\n"
            return real(*command, **kwargs)
        patcher = mock.patch.object(self.system, "run", run)
        patcher.start()
        self.addCleanup(patcher.stop)

    def ran(self, program):
        return [command for command, _ in self.system.commands if command[0] == program]

    def test_only_offers_what_is_safe(self):
        self.assertEqual([(d["device"], d["state"]) for d in self.engine.drives_free()],
                         [("sdb", "empty"), ("sdc", "unknown"), ("sdd1", "ready")])

    def test_never_formats_a_disk_with_anything_on_it(self):
        for name in ("sda", "sda2", "sdc", "sdd", "sdd1", "sde", "../sdb", "", None):
            with self.assertRaises(RetroLinkError):
                self.engine.drive_add(name, "games2", True, prepare=True)
        self.assertEqual(self.ran("mkfs.ext4"), [])

    def test_reads_everything_before_formatting(self):
        with open(self.root / "dev/sdb", "r+b") as file:        # where the quick look doesn't
            file.seek(BIG - (3 << 20) + 77)
            file.write(b"x")
        with mock.patch.object(drives, "free", return_value=[{"device": "sdb", "state": "empty", "size": BIG, "model": "B"}]), \
                self.assertRaisesRegex(RetroLinkError, "something on that disk"):
            self.engine.drive_add("sdb", "games2", prepare=True)
        self.assertEqual(self.ran("mkfs.ext4"), [])

    def test_prepares_an_empty_disk(self):
        with self.assertRaisesRegex(RetroLinkError, "prepared first"):
            self.engine.drive_add("sdb", "games2")
        self.engine.drive_add("sdb", "games2", prepare=True)
        self.assertEqual([command[-1] for command in self.ran("mkfs.ext4")], ["/dev/sdb"])
        self.assertIn("Options=rw,nosuid,nodev,noexec\n", self.unit().read_text())

    def unit(self):
        return self.root / "etc/systemd/system/srv-retrolink-drives-games2.mount"

    def test_whole_life(self):
        self.engine.drive_add("sdd1", "games2", writable=False)
        text = self.unit().read_text()
        for part in (f"What=/dev/disk/by-uuid/{NTFS}\n", "Where=/srv/retrolink/drives/games2\n", "Type=ntfs3\n", "Options=ro,",
                     f"WantedBy=dev-disk-by\\x2duuid-{NTFS}.device\n"):
            self.assertIn(part, text)
        folder = self.storage / "drives/games2"
        self.assertEqual(folder.stat().st_mode & 0o222, 0)      # nothing can land here while the drive is away
        self.assertNotIn("sdd1", [d["device"] for d in self.engine.drives_free()])
        shown = self.engine.connections()[0]
        self.assertEqual((shown["kind"], shown["name"], shown["writable"], shown["how"]), ("drive", "games2", False, "ntfs"))
        self.engine.share_add("Extra", "drives/games2")
        with self.assertRaisesRegex(RetroLinkError, "Remove these shares first"):
            self.engine.drive_remove("games2")
        self.engine.share_remove("Extra")
        with mock.patch.object(self.system, "unit_state", return_value="inactive"):
            self.engine.drive_remove("games2")
        self.assertFalse(self.unit().exists())
        self.assertEqual(self.ran("rmdir")[-1][-1], str(folder))
        self.assertEqual(self.engine.connections(), [])

    def test_bad_names_and_full_folders(self):
        for name in ("", "Games", "../x", "a b", "x" * 17, None):
            with self.assertRaises(RetroLinkError):
                self.engine.drive_add("sdd1", name)
        (self.storage / "drives/games2").mkdir(parents=True)
        (self.storage / "drives/games2/mine").write_text("x")
        with self.assertRaisesRegex(RetroLinkError, "already has files"):
            self.engine.drive_add("sdd1", "games2")

    def test_nas_connection_details(self):
        answer = {"filesystems": [{"target": "/srv/retrolink/nas/synology", "options": "ro,vers=3.1.1,seal,addr=192.0.2.5"},
                                  {"target": "/mnt/other", "options": "rw,vers=3.0"}]}
        with mock.patch.object(self.system, "run", return_value=(0, json.dumps(answer))):
            self.assertEqual(drives.connections(self.system, "/srv/retrolink"),
                             {"synology": {"protocol": "SMB 3.1.1", "encrypted": True, "address": "192.0.2.5"}})
