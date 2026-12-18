import hashlib
from contextlib import closing

import pytest

from demarly.config import reset_settings
from demarly.storage import BlobNotFound, InvalidBlobKey, LocalBlobStore, R2BlobStore, get_blob_store


@pytest.mark.parametrize("url", ["http://storage.example", "http://127.untrusted.test", "https://user@storage.test"])
def test_remote_blob_storage_requires_tls(url):
    with pytest.raises(ValueError, match="HTTPS"):
        R2BlobStore("test", url, "local-test", "local-test")


def test_disk_is_the_default(monkeypatch):
    monkeypatch.delenv("STORAGE_BACKEND", raising=False)
    reset_settings()
    try:
        assert isinstance(get_blob_store(), LocalBlobStore)
    finally:
        reset_settings()


@pytest.fixture
def r2_store(monkeypatch):
    pytest.importorskip("minio")
    moto = pytest.importorskip("moto.server")
    boto3 = pytest.importorskip("boto3")
    server = moto.ThreadedMotoServer(ip_address="127.0.0.1", port=0, verbose=False)
    server.start()
    try:
        host, port = server.get_host_and_port()
        monkeypatch.setenv("STORAGE_BACKEND", "r2")
        monkeypatch.setenv("R2_BUCKET", "demarly-test-blobs")
        monkeypatch.setenv("R2_ENDPOINT_URL", f"http://{host}:{port}")
        monkeypatch.setenv("R2_ACCESS_KEY_ID", "local-test")
        monkeypatch.setenv("R2_SECRET_ACCESS_KEY", "local-test")
        reset_settings()
        store = get_blob_store()
        assert isinstance(store, R2BlobStore)
        with closing(
            boto3.client(
                "s3",
                endpoint_url=f"http://{host}:{port}",
                region_name="us-east-1",
                aws_access_key_id="local-test",
                aws_secret_access_key="local-test",
            )
        ) as s3:
            s3.create_bucket(Bucket=store.bucket)
        yield store
    finally:
        server.stop()
        reset_settings()


async def test_r2_round_trip_and_prefix_deletion_are_tenant_scoped(r2_store, tenant, other_tenant):
    key = "sources/report.txt"
    content = b"demarly R2 test"
    ref = await r2_store.put(tenant, key, content, content_type="text/plain")
    assert (ref.key, ref.size, ref.sha256, ref.content_type) == (
        key,
        len(content),
        hashlib.sha256(content).hexdigest(),
        "text/plain",
    )
    assert await r2_store.exists(tenant, key)
    assert await r2_store.get(tenant, key) == content
    assert await r2_store.url(tenant, key) is None
    assert not await r2_store.exists(other_tenant, key)
    with pytest.raises(BlobNotFound):
        await r2_store.get(other_tenant, key)
    with pytest.raises(InvalidBlobKey):
        await r2_store.get(tenant, "../report.txt")

    await r2_store.put(other_tenant, key, b"another workspace")
    await r2_store.put(tenant, "sources/nested/file.txt", b"nested")
    await r2_store.put(tenant, "sources-old/file.txt", b"outside the prefix")
    assert await r2_store.delete_prefix(tenant, "/sources/") == 2
    assert await r2_store.delete_prefix(tenant, "sources") == 0
    assert await r2_store.get(other_tenant, key) == b"another workspace"
    assert await r2_store.get(tenant, "sources-old/file.txt") == b"outside the prefix"
    await r2_store.delete(other_tenant, key)
    await r2_store.delete(other_tenant, key)
    assert not await r2_store.exists(other_tenant, key)
