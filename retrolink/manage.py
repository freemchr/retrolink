"""Looking after the server itself: name, clock, updates, backup, diagnostics and logs."""

import json
import os
import platform
import re
import socket
import struct
import time
import zoneinfo

from . import __version__, config, setup
from .layouts import LAYOUTS
from .monitor import KINDS, activity
from .services import SERVICES
from .system import RetroLinkError

HOSTNAME = re.compile(r"[A-Za-z0-9]([A-Za-z0-9-]{0,13}[A-Za-z0-9])?")      # 15 at most, for Windows
RESTART = "systemd-run", "--quiet", "--on-active=2", "systemctl", "reboot"


def information(system):
    release = dict(re.findall(r'^(\w+)="?([^"\n]*)', (system.read("/etc/os-release") or b"").decode(), re.M))
    model = re.search(r"model name\s*:\s*(.+)", (system.read("/proc/cpuinfo") or b"").decode("ascii", "replace"))
    board = (system.read("/proc/device-tree/model") or b"").decode("ascii", "replace").strip("\0")
    return {"os": release.get("PRETTY_NAME", "Unknown"), "kernel": platform.release(),
            "cpu": board or (model[1] if model else platform.machine()), "cores": os.cpu_count(),
            "version": __version__, "timezone": timezone(system), "port": config.load_config(system)["web_port"],
            "restart_needed": system.path("/run/reboot-required").exists()}


def timezone(system):
    return system.run("timedatectl", "show", "-p", "Timezone", "--value", check=False, quiet=True)[1].strip()


def timezones():
    return sorted(name for name in zoneinfo.available_timezones() if "/" in name or name == "UTC")


def save(engine, hostname, zone, port):
    """Change what is different. Returns the web port to continue on."""
    system = engine.system
    current = config.load_config(system)
    if not isinstance(hostname, str) or not HOSTNAME.fullmatch(hostname):
        raise RetroLinkError("The name needs 1 to 15 letters, digits and '-'")
    if zone not in timezones():
        raise RetroLinkError("Choose a time zone from the list")
    config.validate({**current, "web_port": port})
    if zone != timezone(system):
        system.run("timedatectl", "set-timezone", zone)
        engine.record(f"Time zone changed to {zone}")
    old = socket.gethostname().split(".")[0]
    if hostname != old:
        system.run("hostnamectl", "set-hostname", hostname)
        hosts = (system.read("/etc/hosts") or b"").decode()
        fixed = re.sub(r"^127\.0\.1\.1\s.*$", f"127.0.1.1\t{hostname}", hosts, flags=re.M)
        if fixed != hosts:
            system.write("/etc/hosts", fixed)
        engine.record(f"Server renamed from {old} to {hostname}")
        # These announce the name on the network
        for service in ("samba", "netatalk"):
            if service in config.load_state(system)["services"]:
                engine.install(service)
    if port != current["web_port"]:
        with socket.socket() as probe:
            try:
                probe.bind(("0.0.0.0", port))
            except OSError:
                raise RetroLinkError(f"Port {port} is used by another program") from None
        with engine.changing():
            config.save_config(system, {**current, "web_port": port})
            system.write("/etc/systemd/system/retrolink-web.service", setup.WEB_UNIT.format(port=port))
            system.systemctl("daemon-reload")
            system.systemctl("restart", "retrolink-web.service")
        engine.record(f"Web port changed to {port}")
    return port


def restart(engine):
    with engine.changing():
        engine.record("Server restart requested")
        engine.system.run(*RESTART)


# -- updates -------------------------------------------------------------------

def updates(engine):
    """Debian packages with a newer version."""
    with engine.changing():
        engine.system.run("apt-get", "update", "-q")
        output = engine.system.run("apt-get", "-s", "-q", "upgrade", quiet=True)[1]
    return re.findall(r"^Inst (\S+)", output, re.M)


def install_updates(engine):
    with engine.changing():
        engine.system.run("apt-get", "-y", "-q", "-o", "Dpkg::Options::=--force-confold", "upgrade")
        engine.record("Debian updates installed")
    return []


# -- backup --------------------------------------------------------------------

def backup(engine, devices):
    """Everything the user chose. Holds no passwords."""
    state = config.load_state(engine.system)
    return {"retrolink": __version__, "made": int(time.time()),
            "services": {name: entry["settings"] for name, entry in state["services"].items()},
            "layouts": state["layouts"], "machine_folders": state["machine_folders"],
            "sign_ins": {"devices": sorted(state["share_users"]), "web": sorted(state["web_users"])},
            "shares": {name: share for name, share in state["shares"].items() if name not in state["machine_folders"]},
            "access": state["access"],
            "nas": {name: {key: entry[key] for key in ("host", "share", "user", "writable")}
                    for name, entry in state["nas"].items()},
            "drives": {name: {key: entry[key] for key in ("uuid", "model", "writable")}
                       for name, entry in state["drives"].items()},
            "misters": {name: _mister(engine.system, name, entry) for name, entry in state["misters"].items()},
            "update_check": state["update_check"],
            "devices": {key: {k: device[k] for k in ("name", "kind", "ip")}
                        for key, device in devices.items() if device["name"]}}


def _mister(system, name, entry):
    """Says whether a MiSTer has a password of its own, but not which."""
    try:
        login = json.loads(system.read(f"/etc/retrolink/mister-{name}") or b"{}")
    except ValueError:
        login = {}
    return {"host": entry["host"], "user": login.get("user", "root"), "own_password": login.get("password") != "1"}


def restore(engine, monitor, saved):
    """Set up what a backup describes. Adds and changes, but removes nothing."""
    if not isinstance(saved, dict) or "retrolink" not in saved or not all(
            isinstance(saved.get(key, {}), dict) for key in (
                "services", "shares", "access", "nas", "drives", "misters", "devices", "machine_folders", "sign_ins")) \
            or not isinstance(saved.get("layouts", []), list):
        raise RetroLinkError("That is not a RetroLink backup")
    problems = []

    def attempt(what, action, *arguments):
        try:
            action(*arguments)
        except (RetroLinkError, TypeError, KeyError, AttributeError) as problem:
            engine.log(f"{what}: {problem}")
            problems.append(what)

    before, away, locked = config.load_state(engine.system), [], []
    # Drives first, because shares can be on them. Only a drive that is recognised is used, and none is ever formatted
    for name, drive in saved.get("drives", {}).items():
        if name in before["drives"]:
            continue
        uuid = drive.get("uuid") if isinstance(drive, dict) else None
        found = next((d for d in engine.drives_free() if uuid and d["uuid"] == uuid and d["state"] == "ready"), None)
        if found:
            attempt(f"Drive {str(name)[:20]}", engine.drive_add, found["device"], name, drive.get("writable") is True)
        else:
            away.append(str(name)[:20])
    for name, share in saved.get("shares", {}).items():
        if name not in config.load_state(engine.system)["shares"]:
            attempt(f"Share {name}", lambda n=name, s=share: engine.share_add(**{"name": n, **s}))
    for name, settings in saved.get("services", {}).items():
        attempt(SERVICES[name].title if name in SERVICES else str(name)[:40], engine.install, name, settings)
    for name in saved.get("layouts", []):
        attempt(LAYOUTS[name].name if name in LAYOUTS else str(name)[:40], engine.set_layout, name, True)
    for name, own in saved.get("machine_folders", {}).items():
        attempt(f"Folder for {str(name)[:20]}", lambda n=name, o=own: engine.machine_folder(n, o["folders"], o["writable"]))
    for name, access in saved.get("access", {}).items():
        attempt("Share access", lambda n=name, a=access: engine.share_change(**{"name": n, **a}))
    for key, device in saved.get("devices", {}).items():
        if isinstance(device, dict) and device.get("kind") in KINDS:
            with_address = monitor.name_device if key in monitor.devices else monitor.add_device
            attempt("Device", with_address, key, device.get("name", ""), device["kind"])
    for name, mister in saved.get("misters", {}).items():
        if name in before["misters"]:
            continue
        if isinstance(mister, dict) and mister.get("own_password") is False:
            attempt(f"MiSTer {str(name)[:20]}", lambda n=name, m=mister: engine.mister_add(n, m["host"], m["user"], now=False))
        else:
            locked.append(str(name)[:20])
    if isinstance(saved.get("update_check"), bool):
        engine.watch_updates(saved["update_check"])
    connected = config.load_state(engine.system)["nas"]
    missing = [str(name)[:20] for name in saved.get("nas", {}) if name not in connected]
    if missing:
        engine.log(f"Connect these again, as a backup holds no passwords: {', '.join(missing)}")
    now = config.load_state(engine.system)
    people = [str(name)[:32] for kind, there in (("devices", now["share_users"]), ("web", now["web_users"]))
              for name in (saved.get("sign_ins", {}).get(kind) or ()) if name not in there]
    if people:
        engine.log(f"Add these users again, as a backup holds no passwords: {', '.join(people)[:300]}")
    if locked:
        engine.log(f"Add these MiSTers again, because they have a password of their own: {', '.join(locked)}")
    if away:
        engine.log(f"These drives are not plugged in. Plug them in and restore again: {', '.join(away)}")
    if problems:
        raise RetroLinkError(f"Restored, except for: {', '.join(problems)[:300]}")
    engine.record("Settings restored from a backup")
    return missing + people + locked + away


# -- network -------------------------------------------------------------------

def gateway(system):
    for line in (system.read("/proc/net/route") or b"").decode().splitlines()[1:]:
        fields = line.split()
        if len(fields) > 7 and fields[1] == fields[7] == "00000000":
            return socket.inet_ntoa(struct.pack("<I", int(fields[2], 16)))
    return None


def network(system):
    try:
        found = json.loads(system.run("ip", "-j", "addr", "show", check=False, quiet=True)[1])
    except ValueError:
        found = []
    interfaces = []
    for item in found if isinstance(found, list) else ():
        if item.get("ifname") == "lo" or item.get("link_type", "ether") != "ether":
            continue
        name = item["ifname"]
        speed = (_read(system, f"/sys/class/net/{name}/speed")).strip()
        interfaces.append({
            "name": name, "mac": item.get("address", ""), "up": "LOWER_UP" in item.get("flags", ()),
            "wireless": system.path(f"/sys/class/net/{name}/wireless").exists(),
            "speed": int(speed) if speed.isdigit() else None,
            "addresses": [f"{a['local']}/{a['prefixlen']}" for a in item.get("addr_info", ())
                          if a.get("scope") == "global"]})
    text = (system.read("/run/systemd/resolve/resolv.conf") or system.read("/etc/resolv.conf") or b"").decode()
    return {"interfaces": interfaces, "gateway": gateway(system),
            "dns": re.findall(r"^nameserver\s+(\S+)", text, re.M)}


def _read(system, path):
    try:
        return (system.read(path) or b"").decode()
    except OSError:         # an unplugged interface has no speed
        return ""


def reachable(host, port, seconds=3):
    try:
        with socket.create_connection((host, port), seconds):
            return True
    except OSError:
        return False


def answers(port):
    """Some services need a few seconds after they start."""
    for _ in range(8):
        if reachable("127.0.0.1", port):
            return True
        time.sleep(1)
    return False


def diagnose(engine):
    """Check the things that usually go wrong, and say what to do about them."""
    system, results = engine.system, []

    def add(name, good, text):
        results.append({"name": name, "good": good, "text": text})
        engine.log(f"{'OK  ' if good else 'FAIL'} {name}: {text}")

    router = gateway(system)
    if router:
        good = system.run("ping", "-c", "2", "-W", "2", router, check=False, quiet=True)[0] == 0
        add("Router", good, f"{router} answers" if good else f"{router} does not answer. Check the network cable")
    else:
        add("Router", False, "No router is set, so this server has no working network connection")
    try:
        socket.getaddrinfo("deb.debian.org", 443)
        add("Internet names", True, "Names can be looked up")
        good = reachable("deb.debian.org", 443, 5)
        add("Internet", good, "Debian's servers can be reached" if good
            else "Debian's servers can't be reached, so installing and updating won't work")
    except OSError:
        add("Internet names", False, "Names can't be looked up. Check the DNS server on your router")
    state = config.load_state(system)
    statuses = engine.statuses()
    for service_id, status in statuses.items():
        service = SERVICES[service_id]
        ports = [int(p.split("/")[0]) for p in service.ports if re.fullmatch(r"\d+/tcp", p)][:1]
        good = status == "running" and all(answers(port) for port in ports)
        add(service.title, good, "Running" + (f" and answering on port {ports[0]}" if ports else "") if good
            else "Stopped" if status == "stopped" else f"Is {status} but doesn't answer. Look at its log")
    for name, entry in state["nas"].items():
        good = reachable(entry["host"], 445)
        add(f"NAS {name}", good, f"{entry['host']} answers" if good
            else f"{entry['host']} does not answer. Is it switched on, and is its address still the same?")
    return results


# -- logs ----------------------------------------------------------------------

def log_entries(engine, hours, limit=1000):
    """Log lines of RetroLink and its services, newest first. File access is listed under Shares."""
    if hours not in (1, 24, 168, 720):
        raise RetroLinkError("Unknown period")
    system, titles = engine.system, {"retrolink.service": "RetroLink", "retrolink-web.service": "Web app"}
    wanted = engine.wanted_units(config.load_config(system), config.load_state(system))
    for service, units in wanted.items():
        titles.update({unit: SERVICES[service].title for unit in units})
    titles.pop("avahi-daemon.service", None)        # chatty, and shared with other programs
    units = [part for unit in titles for part in ("-u", unit)]
    output = system.run("journalctl", *units, "--since", f"-{hours}h", "-r", "-n", str(limit * 3), "-o", "json",
                        "--output-fields=MESSAGE,PRIORITY,_SYSTEMD_UNIT,UNIT,SYSLOG_IDENTIFIER", "--no-pager",
                        check=False, quiet=True)[1]
    found = []
    for line in output.splitlines():
        try:
            entry = json.loads(line)
            message = entry["MESSAGE"]
            if entry.get("SYSLOG_IDENTIFIER") == "smbd_audit" or not isinstance(message, str) \
                    or message.startswith("file|") or not message.strip():
                continue
            priority = int(entry.get("PRIORITY", 6))
            unit = entry.get("_SYSTEMD_UNIT")
            if unit in ("smbd.service", "nmbd.service"):
                # Samba logs everything as an error, with a header line before each message
                if re.match(r"\[\d{4}/\d\d/\d\d ", message):
                    continue
                priority = 6 if re.search("query_name_response|This response was from IP", message) else priority
            found.append({"time": int(entry["__REALTIME_TIMESTAMP"]) // 1_000_000,
                          "level": "error" if priority <= 3 else "warning" if priority == 4 else "info",
                          "source": titles.get(unit) or titles.get(entry.get("UNIT")) or "System",
                          "text": message[:1000]})
        except (ValueError, KeyError, TypeError):
            continue
    cleared = config.load_state(system)["logs_cleared"]
    start = time.time() - hours * 3600
    found += [{"time": a["time"], "level": "error" if a["level"] == "bad" else "info", "source": "Activity",
               "text": a["text"]} for a in activity(system, 500) if a["time"] >= start]
    found = [entry for entry in found if entry["time"] > cleared]
    found.sort(key=lambda entry: -entry["time"])
    return found[:limit]
