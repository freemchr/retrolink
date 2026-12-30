"""Finds out whether there is a newer RetroLink. Only looks: it never downloads or installs anything."""

import http.client
import re
import time

from . import __version__, config

HOST, LATEST = "github.com", "/freemchr/retrolink/releases/latest"
DAY = 24 * 3600


def number(version):
    return tuple(map(int, version.split(".")))


def ask():
    """The newest version. GitHub answers with the address of its page, so nothing about this machine is sent."""
    connection = http.client.HTTPSConnection(HOST, timeout=8)
    try:
        connection.request("HEAD", LATEST, headers={"User-Agent": "RetroLink"})
        target = connection.getresponse().getheader("Location") or ""
    finally:
        connection.close()
    found = re.fullmatch(r"https://github\.com/[\w./-]+/releases/tag/v(\d{1,4}\.\d{1,4}\.\d{1,4})", target)
    if not found:
        raise OSError("GitHub gave an unexpected answer")
    return found[1]


class Updates:
    def __init__(self, system):
        self.system, self.latest, self.checked, self.failed = system, "", 0, False

    def wanted(self):
        return config.load_state(self.system)["update_check"]

    def check(self):
        try:
            self.latest, self.checked, self.failed = ask(), int(time.time()), False
        except (OSError, http.client.HTTPException):
            self.failed = True

    def check_if_due(self):
        if self.wanted() and time.time() - self.checked > DAY:
            self.check()

    def describe(self):
        newer = bool(self.latest) and number(self.latest) > number(__version__)
        return {"newer": self.latest if newer else "", "checked": self.checked, "failed": self.failed}
