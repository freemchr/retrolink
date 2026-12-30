"""Web password hashing and sessions."""

import base64
import contextlib
import hashlib
import hmac
import json
import os
import secrets
import threading
import time

SESSIONS = "/var/lib/retrolink/sessions.json"
LIFETIME = 12 * 3600
REMEMBERED = 30 * 24 * 3600


def _scrypt(password, salt):
    return hashlib.scrypt(password.encode(), salt=salt, n=2 ** 15, r=8, p=1, maxmem=64 * 2 ** 20)


def hash_password(password):
    salt = os.urandom(16)
    return ":".join(base64.b64encode(part).decode() for part in (salt, _scrypt(password, salt)))


def verify(password, stored):
    if not stored or not isinstance(password, str) or len(password) > 128:
        return False
    salt, digest = (base64.b64decode(part) for part in stored.split(":"))
    return hmac.compare_digest(_scrypt(password, salt), digest)


class Sessions:
    """Who is signed in. Kept on disk, so that an update or a restart signs nobody out.

    The file holds no passwords, and only fingerprints of the tokens, which can't be used to sign in.
    """

    def __init__(self, clock=time.time, system=None, accounts=None):
        self.clock, self.lock, self.system = clock, threading.Lock(), system
        self.tokens, self.failures, self.blocked_until = {}, 0, 0
        if system:
            with contextlib.suppress(ValueError, TypeError, AttributeError):
                # Changing or removing a user on the command line ends their sessions here
                self.tokens = {str(key): (float(end), user, mark)
                               for key, (end, user, mark) in json.loads(system.read(SESSIONS) or b"{}").items()
                               if end > clock() and user in accounts and mark == self.mark(accounts[user])}

    @staticmethod
    def mark(stored):
        return hashlib.sha256(stored.encode()).hexdigest()[:16]

    def save(self):
        if self.system:
            self.system.write(SESSIONS, json.dumps(self.tokens), 0o600)

    def login(self, user, password, accounts, remember=False):
        """'accounts' has the stored password of each user. Returns a token or None. Slows down after repeated wrong attempts."""
        with self.lock:     # also stops parallel guesses
            if self.clock() < self.blocked_until:
                return None
            wanted = user.strip().casefold() if isinstance(user, str) else None
            name = next((name for name in accounts if name.casefold() == wanted), None)
            # Always checked against something, so the time taken doesn't tell which users exist
            right = verify(password, accounts[name] if name else next(iter(accounts.values())))
            if not (name and right):
                self.failures += 1
                if self.failures >= 5:
                    self.blocked_until = self.clock() + min(60, 2 ** (self.failures - 4))
                return None
            self.failures = 0
            now = self.clock()
            self.tokens = {t: entry for t, entry in self.tokens.items() if entry[0] > now}
            token = secrets.token_urlsafe(32)
            self.tokens[self.key(token)] = now + (REMEMBERED if remember else LIFETIME), name, self.mark(accounts[name])
            self.save()
            return token

    @staticmethod
    def key(token):
        return hashlib.sha256(str(token).encode()).hexdigest()

    def valid(self, token):
        with self.lock:
            return self.tokens.get(self.key(token), (0,))[0] > self.clock()

    def user(self, token):
        with self.lock:
            return self.tokens.get(self.key(token), (0, ""))[1]

    def logout_user(self, name):
        with self.lock:
            self.tokens = {t: entry for t, entry in self.tokens.items() if entry[1] != name}
            self.save()

    def logout(self, token=None):
        with self.lock:
            if token is None:
                self.tokens.clear()
            else:
                self.tokens.pop(self.key(token), None)
            self.save()
