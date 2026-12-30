"""The 'retrolink' command."""

import argparse
import getpass
import json
import re
import socket
import sys
import time

from . import NAME, __version__, config, setup
from .dosdisk import CARDS, SIZES
from .engine import Engine, ip_address
from .layouts import LAYOUTS
from .nas import find
from .services import SERVICES
from .system import RetroLinkError, System


def parser():
    top = argparse.ArgumentParser(prog="retrolink", description=f"{NAME} {__version__}: "
                                  "a file server for retro computers and consoles")
    top.add_argument("--version", action="version", version=__version__)
    commands = top.add_subparsers(dest="command", metavar="command")

    def add(name, text, *arguments):
        command = commands.add_parser(name, help=text, description=text)
        for argument, options in arguments:
            command.add_argument(argument, **options)

    service = ("service", {"choices": sorted(SERVICES), "metavar": "service"})
    add("url", "show the address of the web app (no sudo needed)")
    add("status", "show services, layouts and storage",
        ("--json", {"action": "store_true", "help": "print as JSON"}))
    add("setup", "first-time setup, or change the web port",
        ("--storage", {"help": "folder for games and saves"}),
        ("--user", {"help": "user who owns the files"}),
        ("--port", {"type": int, "help": "port for the web app"}),
        ("--web-user", {"help": "user name for the web app (default: admin)"}))
    add("install", "install a service or change its settings", service,
        ("settings", {"nargs": "*", "metavar": "name=value"}))
    add("remove", "remove a service (keeps your games)", service)
    for action in ("start", "stop", "restart"):
        add(action, f"{action} a service", service)
    add("logs", "show a service's recent log", service)
    add("layout", "switch a folder layout on or off",
        ("action", {"choices": ("on", "off")}), ("layout", {"choices": sorted(LAYOUTS), "metavar": "layout"}))
    add("dosdisk", "make a floppy image that connects a DOS PC",
        ("file", {"help": "where to save the image"}),
        ("--card", {"choices": sorted(CARDS), "default": "ne2000", "help": "network card (default: ne2000)"}),
        ("--drive", {"default": "F", "help": "drive letter on the DOS PC (default: F)"}),
        ("--size", {"choices": sorted(SIZES), "default": "1440", "help": "disk size in KB (default: 1440)"}),
        ("--irq", {"default": "10", "help": "IRQ of an ISA card (default: 10)"}),
        ("--io", {"default": "0x300", "help": "I/O address of an ISA card (default: 0x300)"}))
    add("nas-find", "find NAS devices on the network")
    host = ("host", {"help": "address of the NAS"})
    user = ("user", {"help": "user name on the NAS"})
    name = ("name", {"help": "short name, such as nas"})
    add("nas-shares", "list the shared folders of a NAS", host, user)
    add("nas-add", "use the games on a NAS", name, host, ("share", {"help": "shared folder"}), user,
        ("--writable", {"action": "store_true", "help": "let devices change files on the NAS"}))
    add("nas-scan", "look for new games folders on a NAS", name)
    add("nas-access", "choose whether devices can change files on a NAS", name,
        ("access", {"choices": ("read-only", "writable")}))
    add("games", "check games against lists of known good ones", ("action", {"choices": ("check", "rename", "import")}),
        ("folder", {"nargs": "?", "default": "", "help": "such as nintendo/snes"}))
    add("drives", "list drives that can be connected")
    add("drive-add", "connect a drive that already has files on it", ("device", {"help": "such as sdb1"}),
        ("name", {"help": "folder name, such as games2"}), ("--read-only", {"action": "store_true"}))
    add("drive-remove", "disconnect a drive, keeping its files", ("name", {"help": "its folder name"}))
    add("move", "keep the games, or everything else, on a connected drive", ("what", {"choices": ("games", "main")}),
        ("drive", {"help": "the drive's folder name, or 'server' to bring them back"}))
    add("mister-add", "back up a MiSTer's saves and settings every day", ("name", {"help": "such as arcade"}),
        ("host", {"help": "its address"}), ("--user", {"default": "root"}))
    add("mister-backup", "back up now", ("name", {"nargs": "?", "default": ""}),
        ("--due", {"action": "store_true", "help": "only those without a backup today"}))
    add("mister-remove", "stop backing up a MiSTer, keeping the backups", ("name", {"help": "its name"}))
    add("nas-remove", "disconnect a NAS (changes nothing on it)", name)
    add("password", "change a password", ("which", {"choices": ("share", "web")}),
        ("--user", {"help": "also change the user name"}))
    add("users", "list who can sign in")
    add("user-add", "add a sign-in, or change its password and access", ("which", {"choices": ("share", "web")}), name,
        ("--read-only", {"action": "store_true", "help": "it can open files but not change them (share only)"}))
    add("user-remove", "remove a sign-in, keeping its files", ("which", {"choices": ("share", "web")}), name)
    add("daemon", "run the background service (used by systemd)")
    add("web", "run the web app (used by systemd)", ("--port", {"type": int, "default": 8480}))
    return top


def show(overview):
    disk = overview["disk"]
    space = f", {disk['free'] / 1e9:.0f} GB free of {disk['total'] / 1e9:.0f} GB" if disk else " (missing)"
    print(f"Storage  {overview['storage']}{space}")
    print(f"Address  {overview['ip']} ({overview['hostname']}), share user '{overview['user']}'")
    if not overview["share_password_set"]:
        print("Password not set yet, run: retrolink password share")
    print("\nServices")
    for service in overview["services"]:
        print(f"  {service['id']:<10} {service['status']:<14} {service['name']}")
        for setting in service["settings"] if service["installed"] else ():
            value = setting["value"]
            text = {True: "yes", False: "no"}.get(value, value)
            print(f"             {setting['key']}={text}")
    for nas in overview["nas"]:
        print(f"\nNAS '{nas['name']}': {nas['share']} on {nas['host']}")
        for folder in nas["folders"]:
            print(f"  {folder['folder'] or '(top folder)':<30} {folder['system'] or 'not used'}")
    print("\nLayouts")
    for layout in overview["layouts"]:
        print(f"  {layout['id']:<10} {'on' if layout['enabled'] else 'off':<14} {layout['name']}")


def show_url(hint=False):
    """Works for every user, so it reads the port from the web app's unit instead of the private settings."""
    system = System()
    port = re.search(r"--port (\d+)", (system.read("/etc/systemd/system/retrolink-web.service") or b"").decode())
    if not port:
        raise RetroLinkError("RetroLink isn't set up yet. Run: sudo retrolink setup")
    print(f"{NAME} {__version__}\n\n  Web app:  http://{ip_address()}:{port[1]}")
    if system.path("/run/avahi-daemon/pid").exists():
        print(f"       or:  http://{socket.gethostname().lower()}.local:{port[1]}")
    if system.unit_state("retrolink-web.service") != "active":
        print("\n  The web app isn't running. Start it with: sudo systemctl start retrolink retrolink-web")
    if hint:
        print("\nFor all commands, type: retrolink --help")


def dispatch(args):
    if args.command == "web":
        from .web import serve
        return serve(args.port).serve_forever()
    if args.command in (None, "url"):
        return show_url(args.command is None)
    setup.require_root()
    engine = Engine()
    if args.command == "daemon":
        from .daemon import main as daemon
        daemon()
    elif args.command == "status":
        overview = engine.overview()
        print(json.dumps(overview, indent=2)) if args.json else show(overview)
    elif args.command == "setup":
        setup.run(engine, args.storage, args.user, args.port)
    elif args.command == "install":
        if any("=" not in item for item in args.settings):
            raise RetroLinkError("Settings look like name=value, for example legacy=yes")
        engine.install(args.service, dict(item.split("=", 1) for item in args.settings))
    elif args.command == "remove":
        engine.remove(args.service)
    elif args.command in ("start", "stop", "restart"):
        engine.control(args.service, args.command)
    elif args.command == "logs":
        print(engine.logs(args.service))
    elif args.command == "layout":
        engine.set_layout(args.layout, args.action == "on")
    elif args.command == "dosdisk":
        image = engine.dos_disk(card=args.card, drive=args.drive, size=args.size, irq=args.irq, io=args.io)
        with open(args.file, "xb") as file:
            file.write(image)
        print(f"Saved {args.file}. Write it to a floppy, then type A:CONNECT on the DOS PC")
    elif args.command == "nas-find":
        print("\n".join(f"{nas['host']:<16} {nas['name']}" for nas in find()) or "None found")
    elif args.command == "nas-shares":
        print("\n".join(engine.nas_shares(args.host, args.user, setup.ask_once("NAS password"))))
    elif args.command == "nas-add":
        engine.nas_add(args.name, args.host, args.share, args.user, setup.ask_once("NAS password"),
                       args.writable)
    elif args.command == "nas-scan":
        engine.nas_refresh(args.name)
    elif args.command == "games":
        engine.rom_check(args.action, args.folder)
    elif args.command == "drives":
        for drive in engine.drives_free():
            print(f"{drive['device']:<10} {drive['size'] / 1e9:>7.1f} GB  {drive['state']:<8} {drive['fstype']:<6} "
                  f"{drive['label']} ({drive['model']})")
    elif args.command == "drive-add":
        engine.drive_add(args.device, args.name, not args.read_only)
    elif args.command == "move":
        engine.folder_move(args.what == "games", "" if args.drive == "server" else args.drive)
    elif args.command == "mister-add":
        engine.mister_add(args.name, args.host, args.user, getpass.getpass("Password on the MiSTer (normally 1): ") or "1")
    elif args.command == "mister-backup":
        engine.mister_backup(args.name, args.due)
    elif args.command == "mister-remove":
        engine.mister_remove(args.name)
    elif args.command == "drive-remove":
        engine.drive_remove(args.name)
    elif args.command == "nas-access":
        engine.nas_change(args.name, args.access == "writable")
    elif args.command == "nas-remove":
        engine.nas_remove(args.name)
    elif args.command == "password":
        if args.which == "share":
            engine.set_share_login(args.user or config.load_config(engine.system)["user"],
                                   setup.ask_password("New share password"))
        else:
            if args.user:
                engine.set_web_user(args.user)
            engine.set_web_password(setup.ask_password("New web password"))
            engine.system.systemctl("try-restart", "retrolink.service")
            print("Web password changed")
    elif args.command == "users":
        found = engine.overview()
        for title, key in (("Devices", "share_users"), ("Web app", "web_users")):
            print(title)
            for user in found[key]:
                changed = time.strftime("%Y-%m-%d %H:%M", time.localtime(user["time"])) if user["time"] else "unknown"
                print(f"  {user['name']:<24}{'' if user.get('writable', True) else 'read only, '}password changed {changed}")
    elif args.command == "user-add":
        password = setup.ask_password(f"Password for {args.name}")
        if args.which == "share":
            engine.share_user_save(args.name, password, not args.read_only)
        elif args.name in engine.web_accounts(config.load_state(engine.system)):
            engine.web_user_change(args.name, args.name, password)
        else:
            engine.web_user_add(args.name, password)
        if args.which == "web":
            engine.system.systemctl("try-restart", "retrolink.service")      # ends sessions with the old password
        print(f"{args.name} can sign in")
    elif args.command == "user-remove":
        (engine.share_user_remove if args.which == "share" else engine.web_user_remove)(args.name)
        if args.which == "web":
            engine.system.systemctl("try-restart", "retrolink.service")
        print(f"{args.name} can no longer sign in")


def main(argv=None):
    args = parser().parse_args(argv)
    try:
        dispatch(args)
    except (RetroLinkError, FileExistsError) as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1
    except KeyboardInterrupt:
        return 130
    return 0
