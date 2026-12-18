"""The VPS connector release this Demarly instance hands out.

The binaries live in one directory (the hosted image builds them from `vps-connector/` source; a
local checkout uses `vps-connector/dist`). Their SHA-256 digests are computed from the files at first
use, so the digest pinned in the setup message always matches the bytes served here."""

import hashlib
from functools import lru_cache
from pathlib import Path

from demarly.config import REPO_ROOT, get_settings

from .schemas import Release

ARCHES = ("amd64", "arm64")
_ARTIFACTS = {f"demarly-vps-linux-{arch}": arch for arch in ARCHES}


def release_dir() -> Path:
    configured = get_settings().vps_release_dir
    return Path(configured) if configured else REPO_ROOT / "vps-connector" / "dist"


def artifact_path(version: str, name: str) -> Path | None:
    """The file to serve for `/releases/vps/{version}/{name}`, or None."""
    arch = _ARTIFACTS.get(name)
    if version != get_settings().vps_release_version or arch is None:
        return None
    path = release_dir() / f"demarly-vps-linux-{arch}"
    return path if path.is_file() else None


def _file_key(path: Path) -> tuple[int, int] | None:
    try:
        stat = path.stat()
    except OSError:
        return None
    return (stat.st_mtime_ns, stat.st_size)


@lru_cache(maxsize=8)
def _digests(directory: str, version: str, keys: tuple) -> Release:
    """Hash the binaries. Keyed on each file's mtime and size, so replacing a file re-hashes it and
    the pinned digest always matches the bytes served."""
    digests: dict[str, str] = {}
    for arch in ARCHES:
        with (Path(directory) / f"demarly-vps-linux-{arch}").open("rb") as f:
            digests[arch] = hashlib.file_digest(f, "sha256").hexdigest()
    return Release(version=version, amd64_sha256=digests["amd64"], arm64_sha256=digests["arm64"])


def default_release() -> Release | None:
    """The release served by this instance, or None when no binaries are installed."""
    settings = get_settings()
    if not settings.public_api_url.startswith("https://"):
        return None
    directory = release_dir()
    keys = tuple(_file_key(directory / f"demarly-vps-linux-{arch}") for arch in ARCHES)
    if None in keys:
        return None  # not cached: binaries installed later are picked up on the next request
    return _digests(str(directory), settings.vps_release_version, keys)
