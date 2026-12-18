"""Blob storage behind one interface, with disk and private R2 backends.

    store = get_blob_store()
    ref = await store.put(tenant_id, new_blob_key("sources", "report.pdf"), data, content_type="application/pdf")
    data = await store.get(tenant_id, ref.key)

Keys are relative POSIX paths chosen by the caller. The tenant id is part of the location, so a
key can never reach another tenant's files.
"""

from __future__ import annotations

import asyncio
import hashlib
import os
import re
import secrets as _stdlib_secrets
from dataclasses import dataclass
from functools import lru_cache
from io import BytesIO
from pathlib import Path, PurePosixPath
from typing import Protocol
from urllib.parse import urlsplit
from uuid import UUID

from demarly.config import get_settings, is_loopback

_SAFE_SEGMENT = re.compile(r"^[A-Za-z0-9._\-]{1,200}$")
_UNSAFE_CHARS = re.compile(r"[^A-Za-z0-9._\-]+")
# Windows refuses these as file names, with or without an extension.
_RESERVED = {"con", "prn", "aux", "nul", *(f"com{i}" for i in range(1, 10)), *(f"lpt{i}" for i in range(1, 10))}


class BlobNotFound(KeyError):
    pass


class InvalidBlobKey(ValueError):
    pass


@dataclass(frozen=True)
class BlobRef:
    key: str
    size: int
    sha256: str
    content_type: str | None = None


class BlobStore(Protocol):
    async def put(self, tenant_id: UUID, key: str, data: bytes, *, content_type: str | None = None) -> BlobRef: ...
    async def get(self, tenant_id: UUID, key: str) -> bytes: ...
    async def exists(self, tenant_id: UUID, key: str) -> bool: ...
    async def delete(self, tenant_id: UUID, key: str) -> None: ...
    async def delete_prefix(self, tenant_id: UUID, prefix: str) -> int: ...
    async def url(self, tenant_id: UUID, key: str, *, expires_in: int = 300) -> str | None: ...


def safe_filename(name: str, default: str = "file") -> str:
    """Reduce an uploaded file name to one safe path segment, keeping the extension."""
    base = PurePosixPath(name.replace("\\", "/")).name
    cleaned = _UNSAFE_CHARS.sub("-", base).strip("-.")[:120]
    if not cleaned or cleaned.split(".")[0].lower() in _RESERVED:
        cleaned = f"{default}-{cleaned}".strip("-") if cleaned else default
    return cleaned


def new_blob_key(prefix: str, filename: str = "") -> str:
    """`new_blob_key("sources", "Q3 report.pdf")` -> `sources/3f9c…/Q3-report.pdf` (unique per call)."""
    return f"{prefix.strip('/')}/{_stdlib_secrets.token_hex(8)}/{safe_filename(filename)}"


def validate_key(key: str) -> tuple[str, ...]:
    if not key or key.startswith("/") or "\\" in key or ":" in key:
        raise InvalidBlobKey(f"invalid blob key: {key!r}")
    parts = tuple(key.split("/"))
    for part in parts:
        if (
            part in ("", ".", "..")
            or not _SAFE_SEGMENT.fullmatch(part)
            or part.endswith(".")
            or part.split(".")[0].lower() in _RESERVED
        ):
            raise InvalidBlobKey(f"invalid blob key: {key!r}")
    return parts


class LocalBlobStore:
    def __init__(self, root: Path) -> None:
        self.root = Path(root)

    def _path(self, tenant_id: UUID, key: str) -> Path:
        parts = validate_key(key)
        base = self.root.resolve() / str(UUID(str(tenant_id)))
        path = base.joinpath(*parts).resolve()
        if base.resolve() != base or not path.is_relative_to(base):
            raise InvalidBlobKey(f"invalid blob key: {key!r}")
        return path

    async def put(self, tenant_id: UUID, key: str, data: bytes, *, content_type: str | None = None) -> BlobRef:
        path = self._path(tenant_id, key)

        def write() -> None:
            path.parent.mkdir(parents=True, exist_ok=True)
            tmp = path.with_name(f".{path.name}.{_stdlib_secrets.token_hex(4)}.tmp")
            try:
                with open(tmp, "xb", opener=lambda name, flags: os.open(name, flags, 0o600)) as handle:
                    handle.write(data)
                os.replace(tmp, path)  # atomic on the same volume, also on Windows
            finally:
                tmp.unlink(missing_ok=True)

        await asyncio.to_thread(write)
        return BlobRef(key=key, size=len(data), sha256=hashlib.sha256(data).hexdigest(), content_type=content_type)

    async def get(self, tenant_id: UUID, key: str) -> bytes:
        path = self._path(tenant_id, key)
        try:
            return await asyncio.to_thread(path.read_bytes)
        except (FileNotFoundError, IsADirectoryError, PermissionError) as exc:
            raise BlobNotFound(key) from exc

    async def exists(self, tenant_id: UUID, key: str) -> bool:
        return await asyncio.to_thread(self._path(tenant_id, key).is_file)

    async def delete(self, tenant_id: UUID, key: str) -> None:
        path = self._path(tenant_id, key)
        await asyncio.to_thread(lambda: path.unlink(missing_ok=True))

    async def delete_prefix(self, tenant_id: UUID, prefix: str) -> int:
        """Delete every blob under `prefix/`. Returns the number of files removed."""
        base = self._path(tenant_id, prefix.strip("/"))

        def remove() -> int:
            if not base.is_dir():
                return 0
            count = 0
            for path in sorted(base.rglob("*"), reverse=True):
                if path.is_file():
                    path.unlink(missing_ok=True)
                    count += 1
                elif path.is_dir():
                    path.rmdir()
            base.rmdir()
            return count

        return await asyncio.to_thread(remove)

    async def url(self, tenant_id: UUID, key: str, *, expires_in: int = 300) -> str | None:
        """Local blobs have no direct URL; serve them through an authenticated API route."""
        return None


class R2BlobStore:
    def __init__(self, bucket: str, endpoint_url: str, access_key_id: str, secret_access_key: str) -> None:
        endpoint = urlsplit(endpoint_url)
        if (
            endpoint.scheme not in ("http", "https")
            or not endpoint.hostname
            or (endpoint.scheme == "http" and not is_loopback(endpoint.hostname))
            or endpoint.username is not None
            or endpoint.path not in ("", "/")
            or endpoint.query
            or endpoint.fragment
        ):
            raise ValueError("R2_ENDPOINT_URL must be an HTTPS origin or an HTTP loopback origin")
        from minio import Minio
        from urllib3 import PoolManager, Retry, Timeout

        self.bucket = bucket
        self.client = Minio(
            endpoint.netloc,
            access_key=access_key_id,
            secret_key=secret_access_key,
            secure=endpoint.scheme == "https",
            region="auto",
            http_client=PoolManager(
                timeout=Timeout(connect=5, read=30),
                retries=Retry(total=2, backoff_factor=0.2, status_forcelist=(500, 502, 503, 504)),
            ),
        )

    @staticmethod
    def _key(tenant_id: UUID, key: str) -> str:
        return f"{UUID(str(tenant_id))}/{'/'.join(validate_key(key))}"

    async def put(self, tenant_id: UUID, key: str, data: bytes, *, content_type: str | None = None) -> BlobRef:
        await asyncio.to_thread(
            self.client.put_object,
            self.bucket,
            self._key(tenant_id, key),
            BytesIO(data),
            len(data),
            content_type=content_type or "application/octet-stream",
        )
        return BlobRef(key=key, size=len(data), sha256=hashlib.sha256(data).hexdigest(), content_type=content_type)

    async def get(self, tenant_id: UUID, key: str) -> bytes:
        from minio.error import S3Error

        object_key = self._key(tenant_id, key)

        def read() -> bytes:
            try:
                result = self.client.get_object(self.bucket, object_key)
            except S3Error as exc:
                if exc.code == "NoSuchKey":
                    raise BlobNotFound(key) from exc
                raise
            try:
                return result.read()
            finally:
                result.close()
                result.release_conn()

        return await asyncio.to_thread(read)

    async def exists(self, tenant_id: UUID, key: str) -> bool:
        from minio.error import S3Error

        try:
            await asyncio.to_thread(self.client.stat_object, self.bucket, self._key(tenant_id, key))
        except S3Error as exc:
            if exc.code == "NoSuchKey":
                return False
            raise
        return True

    async def delete(self, tenant_id: UUID, key: str) -> None:
        await asyncio.to_thread(self.client.remove_object, self.bucket, self._key(tenant_id, key))

    async def delete_prefix(self, tenant_id: UUID, prefix: str) -> int:
        object_prefix = self._key(tenant_id, prefix.strip("/")) + "/"

        def remove() -> int:
            count = 0
            for item in self.client.list_objects(self.bucket, prefix=object_prefix, recursive=True):
                self.client.remove_object(self.bucket, item.object_name)
                count += 1
            return count

        return await asyncio.to_thread(remove)

    async def url(self, tenant_id: UUID, key: str, *, expires_in: int = 300) -> str | None:
        """Blob downloads use the existing authenticated API routes."""
        return None


@lru_cache(maxsize=1)
def _r2_store(bucket: str, endpoint_url: str, access_key_id: str, secret_access_key: str) -> R2BlobStore:
    return R2BlobStore(bucket, endpoint_url, access_key_id, secret_access_key)


def get_blob_store() -> BlobStore:
    settings = get_settings()
    if settings.storage_backend == "disk":
        return LocalBlobStore(settings.blobs_dir)
    fields = {
        "R2_BUCKET": settings.r2_bucket,
        "R2_ENDPOINT_URL": settings.r2_endpoint_url,
        "R2_ACCESS_KEY_ID": settings.r2_access_key_id,
        "R2_SECRET_ACCESS_KEY": settings.r2_secret_access_key,
    }
    missing = [name for name, value in fields.items() if not value.strip()]
    if missing:
        raise ValueError(f"STORAGE_BACKEND=r2 requires {', '.join(missing)}")
    return _r2_store(
        settings.r2_bucket, settings.r2_endpoint_url, settings.r2_access_key_id, settings.r2_secret_access_key
    )
