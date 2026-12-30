"""Configuration (what the user chose) and state (what RetroLink did)."""

import json
import re

from .system import RetroLinkError

CONFIG = "/etc/retrolink/config.json"
STATE = "/var/lib/retrolink/state.json"
BACKUPS = "/var/lib/retrolink/backup"

DEFAULTS = {"storage": "/srv/retrolink", "user": "retro", "web_port": 8480}

# Storage ends up inside config files and unit files, so keep it plain.
STORAGE_PATTERN = re.compile(r"/[A-Za-z0-9_-][A-Za-z0-9._-]*(/[A-Za-z0-9_-][A-Za-z0-9._-]*)*")
USER_PATTERN = re.compile(r"[a-z_][a-z0-9_-]{0,31}")
SYSTEM_DIRS = {"bin", "boot", "dev", "etc", "lib", "lib64", "proc", "root", "run", "sbin",
               "sys", "tmp", "usr", "var"}
WEB_USER_PATTERN = re.compile(r"[A-Za-z0-9][A-Za-z0-9._@-]{0,31}")
WEB_GROUP = "retrolink-web"


def _load(system, path, default):
    raw = system.read(path)
    if raw is None:
        return default
    try:
        return {**default, **json.loads(raw)}
    except ValueError as exc:
        raise RetroLinkError(f"{path} is damaged: {exc}") from None


def _save(system, path, data):
    system.write(path, json.dumps(data, indent=2, sort_keys=True) + "\n", 0o600)


def validate(config):
    storage, port = config["storage"], config["web_port"]
    if not STORAGE_PATTERN.fullmatch(storage):
        raise RetroLinkError("Storage must be a full path using only letters, digits, '.', '_' and '-'")
    if storage.split("/")[1] in SYSTEM_DIRS or storage in ("/home", "/srv", "/mnt", "/media", "/opt"):
        raise RetroLinkError(f"{storage} is a system folder, choose a dedicated one such as /srv/retrolink")
    if not USER_PATTERN.fullmatch(config["user"]) or config["user"] == "root":
        raise RetroLinkError("The share user must be a normal lower-case Linux user name, not root")
    if not isinstance(port, int) or not 1024 <= port <= 65535:
        raise RetroLinkError("The web port must be between 1024 and 65535")


def load_config(system):
    config = _load(system, CONFIG, dict(DEFAULTS))
    validate(config)
    return config


def save_config(system, config):
    validate(config)
    _save(system, CONFIG, config)


def load_state(system):
    return _load(system, STATE, {"services": {}, "layouts": [], "backups": [], "nas": {}, "shares": {}, "access": {}, "discs": {},
                                 "logs_cleared": 0, "drives": {}, "misters": {}, "places": {}, "update_check": True, "machine_folders": {},
                                 "web_user": "admin", "web_password": "", "share_password_set": False,
                                 # More sign-ins, and when each password was last changed
                                 "share_users": {}, "web_users": {}, "share_password_time": 0, "web_password_time": 0})


def save_state(system, state):
    _save(system, STATE, state)
