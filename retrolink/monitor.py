"""What the dashboard shows: load, network traffic, connected devices and recent activity.

Everything is read from the kernel. Nothing is made up: what can't be measured is None.
"""

import collections
import datetime
import ipaddress
import json
import os
import posixpath
import re
import stat
import threading
import time

from . import config, whois
from .services import SERVICES
from .system import RetroLinkError
from .updates import Updates

ACTIVITY = "/var/lib/retrolink/activity.log"
DEVICES = "/var/lib/retrolink/devices.json"
USAGE = "/var/lib/retrolink/usage.json"
DOS_CLIENTS = "/run/retrolink-etherdfs/clients.json"
EVERY, KEEP = 10, 360           # one hour of measurements
DAYS = 371                      # how long the daily totals are kept: 53 weeks
KINDS = ("other", "mac", "atari", "amiga", "commodore", "spectrum", "dos", "windows", "mister", "playstation", "xbox",
         "handheld", "modern")


def record(system, text, level="good"):
    """Add a line to the recent activity."""
    path = system.path(ACTIVITY)
    path.parent.mkdir(parents=True, exist_ok=True)
    line = json.dumps({"time": int(time.time()), "level": level, "text": str(text)[:300]}) + "\n"
    handle = os.open(path, os.O_WRONLY | os.O_APPEND | os.O_CREAT, 0o600)
    try:
        os.write(handle, line.encode())
    finally:
        os.close(handle)


def activity(system, limit=100):
    """The latest activity, newest first."""
    found = []
    for line in (system.read(ACTIVITY) or b"").splitlines()[-limit:]:
        try:
            entry = json.loads(line)
            found.append({key: entry[key] for key in ("time", "level", "text")})
        except (ValueError, KeyError, TypeError):
            continue
    return found[::-1]


def listening_ports():
    """TCP port: service id, for ports that belong to one connected device."""
    found = {}
    for service in SERVICES.values():
        for port in service.ports:
            match = re.fullmatch(r"(\d+)(?:-(\d+))?/tcp", port)
            if match:
                first, last = int(match[1]), int(match[2] or match[1])
                found.update(dict.fromkeys(range(first, last + 1), service.id))
    return found


def address(text):
    """An address from /proc/net/tcp, where each group of four bytes is reversed."""
    raw = bytes.fromhex(text)
    raw = b"".join(raw[n:n + 4][::-1] for n in range(0, len(raw), 4))
    found = ipaddress.ip_address(raw)
    return getattr(found, "ipv4_mapped", None) or found


class Monitor:
    def __init__(self, system):
        self.system, self.lock = system, threading.Lock()
        self.history = collections.deque(maxlen=KEEP)
        self.cpu = self.before_cpu = self.before_net = None
        self.online = {}        # device: set of service ids
        self.saved = 0
        self.traffic = {}       # device: [bytes sent, received, bytes per second, time]
        self.usage, self.drives = None, None
        self.counted = None     # connection or DOS PC: bytes already added to the daily totals
        self.kept, self.unsaved = 0, False
        try:
            stored = json.loads(system.read(USAGE) or b"{}")
            self.days = {day: {key: int(n) for key, n in used.items()} for day, used in stored.items()}
        except (ValueError, TypeError, AttributeError):
            self.days = {}
        self.look_again = threading.Event()
        self.updates = Updates(system)
        self.systems, self.names, self.tries = {}, {}, collections.Counter()      # by address
        try:
            stored = json.loads(system.read(DEVICES) or b"{}")
            self.devices = stored if isinstance(stored, dict) else {}
        except ValueError:
            self.devices = {}
        lines = (system.read(ACTIVITY) or b"").splitlines(keepends=True)
        if len(lines) > 1000:
            system.write(ACTIVITY, b"".join(lines[-500:]), 0o600)

    def text(self, path):
        return (self.system.read(path) or b"").decode("ascii", "replace")

    def run(self):
        while True:
            try:
                self.sample()
            except Exception as problem:        # a bad reading must not stop the others
                print(f"Could not measure: {problem!r}", flush=True)
            time.sleep(EVERY)

    def run_slowly(self):
        """Things that make a disk work, so they are done once an hour."""
        while True:
            for name, measure in (("drives", self.read_drives), ("usage", self.read_usage)):
                try:
                    setattr(self, name, measure())
                except Exception as problem:
                    print(f"Could not measure {name}: {problem!r}", flush=True)
            try:
                self.updates.check_if_due()
            except Exception as problem:
                print(f"Could not check for a new version: {problem!r}", flush=True)
            self.look_again.wait(3600)
            self.look_again.clear()

    # -- measuring -----------------------------------------------------------

    def interface(self):
        for line in self.text("/proc/net/route").splitlines()[1:]:
            fields = line.split()
            if len(fields) > 7 and fields[1] == fields[7] == "00000000":
                return fields[0]
        return None

    def sample(self, now=None):
        now = time.time() if now is None else now
        fields = [int(n) for n in self.text("/proc/stat").partition("\n")[0].split()[1:9]]
        if fields:
            busy = (sum(fields) - fields[3] - fields[4], sum(fields))
            if self.before_cpu and busy[1] > self.before_cpu[1]:
                self.cpu = max(0, min(100, round(
                    100 * (busy[0] - self.before_cpu[0]) / (busy[1] - self.before_cpu[1]))))
            self.before_cpu = busy
        name = self.interface()
        for line in self.text("/proc/net/dev").splitlines():
            found, _, numbers = line.partition(":")
            if name and found.strip() == name:
                numbers = numbers.split()
                current = (name, now, int(numbers[8]), int(numbers[0]))
                last = self.before_net
                if last and last[0] == name and now > last[1]:
                    self.history.append([int(now), *(max(0, int((current[n] - last[n]) / (now - last[1])))
                                                     for n in (2, 3))])
                self.before_net = current
        self.watch_devices(now)

    def connections(self):
        """(address, service) for every device connected over TCP."""
        ports, found = listening_ports(), set()
        for path in ("/proc/net/tcp", "/proc/net/tcp6"):
            for line in self.text(path).splitlines()[1:]:
                fields = line.split()
                if len(fields) < 4 or fields[3] != "01":        # 01 is "connected"
                    continue
                service = ports.get(int(fields[1].rpartition(":")[2], 16))
                remote = address(fields[2].rpartition(":")[0])
                if service and not remote.is_loopback:
                    found.add((str(remote), service))
        return found

    def dos_clients(self, now):
        """DOS PCs seen in the last two minutes, with bytes sent and received. The file belongs to a less trusted user."""
        try:
            handle = os.open(self.system.path(DOS_CLIENTS), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        except OSError:
            return {}
        with open(handle, "rb") as file:
            if not stat.S_ISREG(os.fstat(handle).st_mode):
                return {}
            try:
                clients = json.loads(file.read(100_000))
                return {mac: (int(sent), int(received)) for mac, (seen, sent, received) in clients.items()
                        if re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", mac) and now - seen < 120}
            except (ValueError, TypeError, AttributeError):
                return {}

    def tcp_traffic(self):
        """Bytes sent and received over each connection that is open now: {(address, its port, our port): [sent, received]}"""
        ports, found = listening_ports(), {}
        output = self.system.run("ss", "-tinHO", "state", "established", check=False, quiet=True)[1]
        for line in output.splitlines():
            fields = line.split()
            if len(fields) < 5 or ":" not in fields[2] or not fields[2].rpartition(":")[2].isdigit():
                continue
            if int(fields[2].rpartition(":")[2]) not in ports:
                continue
            ip = fields[3].rpartition(":")[0].strip("[]").removeprefix("::ffff:")
            count = found.setdefault((ip, fields[3].rpartition(":")[2], fields[2].rpartition(":")[2]), [0, 0])
            for index, word in enumerate(("bytes_acked", "bytes_received")):
                match = re.search(rf"\b{word}:(\d+)", line)
                count[index] += int(match[1]) if match else 0
        return found

    def count_day(self, connections, dos, keys, now):
        """Adds what moved since the last look to today's total for each device."""
        time.tzset()            # the time zone can be changed in Settings
        today = time.strftime("%Y-%m-%d", time.localtime(now))
        before, first = self.counted or {}, self.counted is None
        moved = collections.Counter()
        for name, count in connections.items():
            total, last = sum(count), before.get(name, 0)
            if not first:       # after a restart, open connections were counted already
                moved[keys.get(name[0], name[0])] += total - last if total >= last else total
        for mac, count in dos.items():      # these totals never stop, so the first look only sets the start
            total, last = sum(count), before.get(mac)
            if last is not None:
                moved[mac] += total - last if total >= last else total
        self.counted = {name: total for name, total in before.items() if isinstance(name, str)}
        self.counted |= {name: sum(count) for name, count in [*connections.items(), *dos.items()]}
        for key, count in moved.items():
            if count > 0:
                used = self.days.setdefault(today, {})
                used[key] = used.get(key, 0) + count
                self.unsaved = True
        if self.unsaved and now - self.kept >= 60:
            for day in sorted(self.days)[:-DAYS]:
                del self.days[day]
            self.system.write(USAGE, json.dumps(self.days), 0o600)
            self.kept, self.unsaved = now, False

    def daily(self, now=None):
        """The daily totals, and the devices that moved the most in the last 7, 30 and 365 days."""
        now = time.time() if now is None else now
        today = datetime.date(*time.localtime(now)[:3])
        with self.lock:
            days, tops = [], {}
            for day, used in sorted(self.days.items()):
                names = [self.label(key, self.devices[key]) for key in sorted(used, key=used.get, reverse=True) if key in self.devices]
                days.append([day, sum(used.values()), names[:4], len(names)])
            for length in (7, 30, 365):
                since = (today - datetime.timedelta(days=length - 1)).isoformat()
                total = collections.Counter()
                for day, used in self.days.items():
                    if day >= since:
                        total.update({key: n for key, n in used.items() if key in self.devices})
                tops[length] = [[key, n] for key, n in total.most_common(5)]
        return {"today": today.isoformat(), "days": days, "top": tops}

    def measure_traffic(self, totals, now):
        for key, (sent, received) in totals.items():
            before = self.traffic.get(key)
            rate = max(0, sent + received - before[0] - before[1]) / (now - before[3]) \
                if before and now > before[3] else 0
            self.traffic[key] = [sent, received, int(rate), now]
        self.traffic = {key: value for key, value in self.traffic.items() if key in totals}

    def recognise(self, ip, system):
        """Called when a computer says what it runs."""
        with self.lock:
            if len(self.systems) >= 500:
                self.systems.clear()
            self.systems[ip] = system

    def listen(self):
        try:
            whois.listen(self.recognise)
        except OSError as problem:
            print(f"Can't recognise Windows versions: {problem}", flush=True)

    def look_up(self, wanted):
        """Asks Samba's log for the names and systems of these addresses."""
        lines = self.system.run("journalctl", "-t", "smbd_audit", "--since", "-15min", "-r", "-n", "2000", "-o", "cat", "--no-pager",
                                check=False, quiet=True)[1].splitlines()
        for ip, name, system in filter(None, map(whois.samba, reversed(lines))):
            if ip in wanted:
                self.names[ip] = name or self.names.get(ip, "")
                if system:
                    self.systems.setdefault(ip, system)

    def describe_device(self, device, ip):
        """Fills in what a device is, unless the user chose that. Returns whether anything is new."""
        before = dict(device)
        device["system"] = self.systems.get(ip) or device.get("system", "")
        device["host"] = self.names.get(ip) or device.get("host", "")
        if device["kind"] == "other" and not device.get("chosen"):
            device["kind"] = whois.kind(device["system"]) or "other"
        return device != before

    def watch_devices(self, now):
        macs = {}
        for line in self.text("/proc/net/arp").splitlines()[1:]:
            fields = line.split()
            if len(fields) > 3 and fields[3] != "00:00:00:00:00:00":
                macs[fields[0]] = fields[3]
        addresses = {mac: ip for ip, mac in macs.items()}
        online, where = {}, {}
        for ip, service in self.connections():
            key = macs.get(ip, ip)
            online.setdefault(key, set()).add(service)
            where[key] = ip
        connections, dos = self.tcp_traffic(), self.dos_clients(now)
        by_ip = {}
        for (ip, *_), count in connections.items():
            by_ip[ip] = [a + b for a, b in zip(by_ip.get(ip, (0, 0)), count, strict=True)]
        totals = {key: by_ip.get(ip, (0, 0)) for key, ip in where.items()}
        for mac, count in dos.items():
            totals[mac] = [a + b for a, b in zip(totals.get(mac, (0, 0)), count, strict=True)]
            online.setdefault(mac, set()).add("etherdfs")
            where.setdefault(mac, addresses.get(mac, ""))
        # A few tries each, as a computer can take a moment to open a share
        new = {ip for key, ip in where.items() if "samba" in online[key] and (
            now - self.devices.get(key, {}).get("seen", 0) > 300 or not self.names.get(ip) and self.tries[ip] < 6)}
        if new:
            self.tries.update(new)
            self.look_up(new)
        self.tries = collections.Counter({ip: n for ip, n in self.tries.items() if ip in where.values()})
        with self.lock:
            changed = False
            for key, services in online.items():
                device = self.devices.get(key)
                if device is None:
                    if len(self.devices) >= 200:
                        oldest = min(self.devices, key=lambda k: self.devices[k]["seen"])
                        del self.devices[oldest]
                    guess = next((SERVICES[s].device for s in sorted(services) if SERVICES[s].device), "other")
                    device = self.devices[key] = {"name": "", "kind": guess, "ip": "", "seen": 0,
                                                  "services": []}
                    changed = True
                changed |= self.describe_device(device, where[key])
                if now - device["seen"] > 300:
                    names = " and ".join(SERVICES[s].title for s in sorted(services))
                    record(self.system, f"{self.label(key, device, where[key])} connected to {names}")
                    changed = True
                device.update(seen=int(now), ip=where[key], services=sorted(services))
            self.online = online
            self.measure_traffic(totals, now)
            self.count_day(connections, dos, macs, now)
            if changed or now - self.saved > 600 and online:
                self.save(now)

    @staticmethod
    def label(key, device, ip=""):
        return device["name"] or device.get("host") or ip or device["ip"] or key

    def save(self, now):
        self.system.write(DEVICES, json.dumps(self.devices), 0o600)
        self.saved = now

    # -- devices the user named ----------------------------------------------

    def name_device(self, key, name, kind):
        if not isinstance(name, str) or len(name) > 40 or not (name.isprintable() or not name):
            raise RetroLinkError("Use a name of up to 40 characters")
        if kind not in KINDS:
            raise RetroLinkError("Unknown kind of device")
        with self.lock:
            if key not in self.devices:
                raise RetroLinkError("That device is not in the list any more")
            self.devices[key].update(name=name.strip(), kind=kind, chosen=True)
            self.save(time.time())

    def add_device(self, address_, name, kind):
        """Name a device before its first connection."""
        text = str(address_).strip().lower().replace("-", ":")
        ip = ""
        if not re.fullmatch(r"([0-9a-f]{2}:){5}[0-9a-f]{2}", text):
            try:
                ip = str(ipaddress.ip_address(text))
            except ValueError:
                raise RetroLinkError("Enter an IP address such as 192.168.1.30, or a hardware address") from None
            known = [line.split() for line in self.text("/proc/net/arp").splitlines()[1:]]
            text = next((f[3] for f in known if len(f) > 3 and f[0] == ip and f[3] != "00:00:00:00:00:00"), ip)
        with self.lock:
            if text in self.devices:
                raise RetroLinkError("That device is already in the list")
            if len(self.devices) >= 200:
                raise RetroLinkError("The list is full. Forget some devices first")
            self.devices[text] = {"name": "", "kind": "other", "ip": ip, "seen": 0, "services": []}
        try:
            self.name_device(text, name, kind)
        except RetroLinkError:
            with self.lock:
                del self.devices[text]
            raise

    def forget_device(self, key):
        with self.lock:
            for used in self.days.values():         # keep the day's total, but not whose it was
                if key in used:
                    used[""] = used.get("", 0) + used.pop(key)
                    self.unsaved, self.kept = True, 0
            if self.devices.pop(key, None) is not None:
                self.save(time.time())

    # -- reading -------------------------------------------------------------

    def memory(self):
        values = dict(re.findall(r"(\w+):\s+(\d+) kB", self.text("/proc/meminfo")))
        if not {"MemTotal", "MemAvailable"} <= set(values):
            return None
        total, free = int(values["MemTotal"]) * 1024, int(values["MemAvailable"]) * 1024
        return {"total": total, "used": total - free}

    def temperature(self):
        """The warmest sensor in °C. Virtual machines have none."""
        found = []
        for path in self.system.path("/sys/class/thermal").glob("thermal_zone*/temp"):
            try:
                found.append(int(path.read_text()) / 1000)
            except (OSError, ValueError):
                continue
        found = [value for value in found if 0 < value < 150]
        return round(max(found)) if found else None

    def network(self):
        name = self.interface()
        if not name:
            return None
        folder = f"/sys/class/net/{name}"
        speed = self.text(f"{folder}/speed").strip() if (self.system.path(folder)).exists() else ""
        return {"name": name, "mac": self.text(f"{folder}/address").strip(),
                "speed": int(speed) if speed.isdigit() else None}

    def describe(self):
        uptime = self.text("/proc/uptime").split()
        with self.lock:
            devices = []
            for key, device in self.devices.items():
                sent, received, rate, _ = self.traffic.get(key, (0, 0, 0, 0))
                devices.append({"key": key, **device, "online": key in self.online,
                                "sent": sent, "received": received, "rate": rate})
            clients = collections.Counter(s for services in self.online.values() for s in services)
        devices.sort(key=lambda d: (not d["online"], -d["seen"]))
        return {"cpu": self.cpu, "memory": self.memory(), "temperature": self.temperature(),
                "uptime": int(float(uptime[0])) if uptime else None, "network": self.network(),
                "history": list(self.history), "devices": devices, "clients": dict(clients),
                "activity": activity(self.system), "update": self.updates.describe()}

    # -- storage -------------------------------------------------------------

    def read_usage(self):
        """How much space each folder and platform takes. Follows no links and visits no other drive."""
        root = str(self.system.path(config.load_config(self.system)["storage"]))
        try:
            device = os.lstat(root).st_dev
        except OSError:
            return None
        moved = config.load_state(self.system)["places"]        # these are on another drive
        folders, platforms, waiting, seen = collections.Counter(), collections.Counter(), [(root, (), device)], 0
        while waiting:
            path, parts, device = waiting.pop()
            try:
                with os.scandir(path) as entries:
                    for entry in entries:
                        info = entry.stat(follow_symlinks=False)
                        here = (*parts, entry.name)
                        if stat.S_ISDIR(info.st_mode):
                            if (info.st_dev == device or len(here) == 1 and here[0] in moved) and here != ("nas",):
                                waiting.append((entry.path, here[:3], info.st_dev))
                        elif stat.S_ISREG(info.st_mode):
                            used = info.st_blocks * 512
                            if here[0] not in moved:
                                folders[here[0] if len(here) > 1 else ""] += used
                            if here[0] == "roms" and len(here) > 2:
                                platforms[here[1]] += used
                        seen += 1
                        if seen % 1000 == 0:
                            time.sleep(0.01)        # leave the disk free for games
            except OSError:
                continue
        return {"folders": dict(folders), "platforms": dict(platforms.most_common(6)), "time": int(time.time())}

    def read_drives(self):
        """Physical drives, and their health when smartmontools is installed."""
        try:
            listed = json.loads(self.system.run("lsblk", "-J", "-b", "-o",
                                                "NAME,TYPE,SIZE,MODEL,ROTA,MOUNTPOINTS,FSTYPE", check=False, quiet=True)[1])["blockdevices"]
        except (ValueError, KeyError, TypeError):
            return []
        found = []
        for disk in listed:
            if disk["type"] != "disk" or not disk["size"] or not re.fullmatch(r"[a-z0-9]+", disk["name"]) \
                    or disk["name"].startswith("zram"):
                continue
            mounts, systems, parts = [], [], [disk]
            while parts:
                part = parts.pop(0)
                parts += part.get("children", [])
                mounts += [m for m in part.get("mountpoints") or [] if m]
                systems += [part["fstype"]] if part.get("fstype") else []
            found.append({"name": disk["name"], "model": (disk["model"] or "").strip(), "size": disk["size"],
                          "spins": bool(disk["rota"]), "mounts": mounts[:4], "filesystems": sorted(set(systems)),
                          **self.health(disk["name"])})
        return found

    def health(self, name):
        if not self.system.has("smartctl"):
            return {"health": "not checked", "temperature": None}
        # A sleeping disk is left asleep
        _, output = self.system.run("smartctl", "-j", "-i", "-H", "-A", "-n", "standby", f"/dev/{name}",
                                    check=False, quiet=True)
        try:
            report = json.loads(output)
        except ValueError:
            report = {}
        before = next((d for d in self.drives or [] if d["name"] == name), None)
        if before and "smart_status" not in report and "STANDBY" in output:
            return {"health": before["health"], "temperature": None}
        passed = report.get("smart_status", {}).get("passed")
        return {"health": "not supported" if passed is None else "healthy" if passed else "failing",
                "temperature": report.get("temperature", {}).get("current")}

    def volumes(self):
        kinds = "ext4,ext3,ext2,xfs,btrfs,vfat,exfat,ntfs3,ntfs,fuseblk,f2fs,zfs"    # none that need a network
        try:
            waiting = json.loads(self.system.run(
                "timeout", "10", "findmnt", "-J", "-b", "-t", kinds, "-o", "TARGET,FSTYPE,SIZE,USED",
                check=False, quiet=True)[1])["filesystems"]
        except (ValueError, KeyError, TypeError):
            return []
        found = []
        while waiting:
            entry = waiting.pop(0)
            waiting += entry.pop("children", [])
            if entry.get("size"):
                found.append({key: entry[key] for key in ("target", "fstype", "size", "used")})
        return found

    def storage(self):
        return {"usage": self.usage, "drives": self.drives, "volumes": self.volumes(),
                "can_check": self.system.has("smartctl")}

    # -- file activity -------------------------------------------------------

    def files(self, limit=50):
        """Files that devices opened lately, from the logs of Samba, FTP and the DOS server."""
        lines = self.system.run("journalctl", "-t", "smbd_audit", "-t", "vsftpd", "-t", "retrolink-dos", "-r",
                                "-n", "600",
                                "-o", "json", "--output-fields=MESSAGE,SYSLOG_IDENTIFIER", "--no-pager",
                                check=False, quiet=True)[1].splitlines()
        base, away = config.load_config(self.system)["storage"], set(config.load_state(self.system)["nas"])
        found, last = [], None
        for line in lines:
            try:
                entry = json.loads(line)
                item = self.file_event(entry["SYSLOG_IDENTIFIER"], entry["MESSAGE"], base)
                moment = int(entry["__REALTIME_TIMESTAMP"]) // 1_000_000
            except (ValueError, KeyError, TypeError, IndexError):
                continue
            # Opening a folder looks the same in Samba's log. Never ask about files on a NAS: it may be off
            if item and "." not in posixpath.basename(item["file"]) and item["share"] != "FTP" and (
                    away & set(item["file"].split("/")) or self.system.path(f"{base}/{item['file']}").is_dir()):
                continue
            if item and item != last:
                found.append({"time": moment, **item})
                last = item
            if len(found) >= limit:
                break
        return found

    @staticmethod
    def file_event(source, message, base):
        if source == "smbd_audit":
            if message.startswith("+|"):        # older lines have only the address and the share
                _, ip, _, _, _, message = message.split("|", 5)
                message = f"{ip}|{message}"
            if message.split("|", 3)[2] != "openat":
                return None
            ip, share, _, result, mode, path = message.split("|", 5)
            if result != "ok" or posixpath.basename(path) in ("", ".", ".."):
                return None
            path = path.removeprefix(base + "/")
            return {"action": "written" if "w" in mode else "read", "file": path, "share": share,
                    "client": ip.removeprefix("::ffff:")}
        if source == "retrolink-dos":
            kind, mac, mode, path = message.split("|", 3)
            return {"action": "written" if mode == "w" else "read", "file": path.removeprefix(base + "/"),
                    "share": "dos", "client": mac} if kind == "file" else None
        match = re.search(r'OK (UPLOAD|DOWNLOAD): Client "(?:::ffff:)?([^"]+)", "([^"]+)"', message)
        return match and {"action": "written" if match[1] == "UPLOAD" else "read", "file": match[3].lstrip("/"),
                          "share": "FTP", "client": match[2]}
