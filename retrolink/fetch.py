"""Downloads: HTTPS only, pinned to a SHA-256, unpacked safely."""

import hashlib
import platform
import shutil
import stat
import tarfile
import urllib.error
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path

from .system import RetroLinkError

MAX_SIZE = 200 * 1024 * 1024


@dataclass(frozen=True)
class Download:
    url: str
    sha256: str


def architecture():
    machine = platform.machine()
    names = {"x86_64": "amd64", "aarch64": "arm64"}
    if machine not in names:
        raise RetroLinkError(f"{machine} is not supported, RetroLink needs a 64-bit PC or Raspberry Pi")
    return names[machine]


def fetch(download, target, log=print):
    if not download.url.startswith("https://"):
        raise RetroLinkError(f"Refusing an insecure download: {download.url}")
    log(f"Downloading {download.url}")
    digest, size = hashlib.sha256(), 0
    request = urllib.request.Request(download.url, headers={"User-Agent": "RetroLink"})
    try:
        with urllib.request.urlopen(request, timeout=60) as response, open(target, "wb") as out:
            while chunk := response.read(1 << 16):
                size += len(chunk)
                if size > MAX_SIZE:
                    raise RetroLinkError("The download is far larger than expected")
                digest.update(chunk)
                out.write(chunk)
    except (urllib.error.URLError, TimeoutError, ConnectionError) as exc:
        raise RetroLinkError(f"Download failed: {exc}") from None
    if digest.hexdigest() != download.sha256:
        Path(target).unlink(missing_ok=True)
        raise RetroLinkError("The download does not match its known checksum, so it was not installed")
    log("Checksum verified")


def from_tar(archive, name):
    """One program out of a tar.gz, without unpacking anything else."""
    with tarfile.open(archive, "r:gz") as source:
        for member in source:
            if member.isfile() and member.name.rsplit("/", 1)[-1] == name and member.size <= MAX_SIZE:
                return source.extractfile(member).read()
    raise RetroLinkError(f"The download has no {name} in it")


def unzip(archive, folder):
    """Extract regular files only, refusing anything that would land outside folder."""
    folder = Path(folder).resolve()
    with zipfile.ZipFile(archive) as source:
        if sum(info.file_size for info in source.infolist()) > MAX_SIZE * 4:
            raise RetroLinkError("The archive is far larger than expected")
        for info in source.infolist():
            target = (folder / info.filename).resolve()
            if not target.is_relative_to(folder) or stat.S_ISLNK(info.external_attr >> 16):
                raise RetroLinkError(f"Unsafe path in archive: {info.filename}")
            if info.is_dir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            with source.open(info) as data, open(target, "wb") as out:
                shutil.copyfileobj(data, out)
