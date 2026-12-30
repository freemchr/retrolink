"""Every change to the machine goes through System, so tests can redirect it."""

import contextlib
import os
import shutil
import subprocess
import tempfile
from pathlib import Path


class RetroLinkError(Exception):
    """A problem worth showing to the user as plain text."""


class System:
    def __init__(self, root="/", log=print):
        self.root = Path(root)
        self.log = log

    def path(self, path):
        return self.root / str(path).lstrip("/")

    # -- files ---------------------------------------------------------------

    def read(self, path):
        """Contents as bytes, or None if there is no such file."""
        try:
            return self.path(path).read_bytes()
        except FileNotFoundError:
            return None

    def write(self, path, content, mode=0o644):
        """Atomically replace a file. Returns True if it changed."""
        target = self.path(path)
        if isinstance(content, str):
            content = content.encode()
        if self.read(path) == content and target.stat().st_mode & 0o777 == mode:
            return False
        target.parent.mkdir(parents=True, exist_ok=True)
        fd, temp = tempfile.mkstemp(dir=target.parent, prefix=".retrolink-")
        try:
            with os.fdopen(fd, "wb") as handle:
                handle.write(content)
                handle.flush()
                os.fsync(handle.fileno())
            os.chmod(temp, mode)
            os.replace(temp, target)
        except BaseException:
            Path(temp).unlink(missing_ok=True)
            raise
        return True

    def delete(self, path):
        self.path(path).unlink(missing_ok=True)

    # -- commands ------------------------------------------------------------

    def run(self, *command, input=None, check=True, quiet=False, **kwargs):
        """Run a command, logging its output line by line."""
        if not quiet:
            self.log("$ " + " ".join(map(str, command)))
        env = {**os.environ, "LC_ALL": "C.UTF-8", "DEBIAN_FRONTEND": "noninteractive",
               **kwargs.pop("env", {})}
        try:
            process = subprocess.Popen(
                [str(part) for part in command], text=not isinstance(input, bytes), env=env,
                errors=None if isinstance(input, bytes) else "replace",
                stdin=subprocess.PIPE if input is not None else subprocess.DEVNULL,
                stdout=subprocess.PIPE, stderr=subprocess.STDOUT, **kwargs)
        except FileNotFoundError:
            raise RetroLinkError(f"'{command[0]}' is not installed") from None
        lines = []
        with process:
            if input is not None:
                with contextlib.suppress(BrokenPipeError):      # it stopped early, its exit code says why
                    process.stdin.write(input)
                    process.stdin.close()
            for line in process.stdout:
                line = line.decode(errors="replace") if isinstance(line, bytes) else line
                lines.append(line.rstrip("\n"))
                if not quiet:
                    self.log("  " + lines[-1])
        if check and process.returncode:
            detail = f": {lines[-1]}" if lines else ""
            raise RetroLinkError(f"'{command[0]}' failed (exit {process.returncode}){detail}")
        return process.returncode, "\n".join(lines)

    def has(self, command):
        return shutil.which(command) is not None

    # -- systemd -------------------------------------------------------------

    def has_systemd(self):
        return Path("/run/systemd/system").is_dir()

    def systemctl(self, *args, check=True):
        if not self.has_systemd():
            self.log(f"systemd is not running, skipped: systemctl {' '.join(args)}")
            return
        self.run("systemctl", *args, check=check)

    def unit_states(self, units):
        """The state of many units with one command."""
        if not units:
            return {}
        if not self.has_systemd():
            return dict.fromkeys(units, "unknown")
        lines = self.run("systemctl", "is-active", *units, check=False, quiet=True)[1].splitlines()
        return dict(zip(units, lines, strict=True)) if len(lines) == len(units) \
            else {unit: self.unit_state(unit) for unit in units}

    def unit_state(self, unit):
        if not self.has_systemd():
            return "unknown"
        return self.run("systemctl", "is-active", unit, check=False, quiet=True)[1] or "unknown"
