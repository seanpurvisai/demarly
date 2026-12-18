import hashlib

import pytest

from demarly.config import get_settings
from demarly.features.vps_connector import releases


@pytest.fixture
def release_files(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "vps_release_dir", str(tmp_path))
    monkeypatch.setattr(settings, "vps_release_version", "9.9.9")
    monkeypatch.setattr(settings, "public_api_url", "https://demarly.example")
    releases._digests.cache_clear()
    files = {}
    for arch in releases.ARCHES:
        data = f"binary-{arch}".encode()
        (tmp_path / f"demarly-vps-linux-{arch}").write_bytes(data)
        files[arch] = (data, hashlib.sha256(data).hexdigest())
    yield files
    releases._digests.cache_clear()


def test_artifact_requires_exact_filename(release_files):
    assert releases.artifact_path("9.9.9", "demarly-vps-linux-amd64") is not None
    assert releases.artifact_path("9.9.9", "demarly-vps-linux-amd64\n") is None


async def test_setup_message_pins_served_release(client, release_files):
    response = await client.post("/api/connect-attempts", json={"product": "hermes"})
    assert response.status_code == 201, response.text
    message = response.json()["setup_message"]
    assert "https://demarly.example/releases/vps/9.9.9/demarly-vps-linux-<arch>" in message
    for _data, digest in release_files.values():
        assert digest in message

    for arch, (data, digest) in release_files.items():
        download = await client.get(f"/releases/vps/9.9.9/demarly-vps-linux-{arch}")
        assert download.status_code == 200
        assert hashlib.sha256(download.content).hexdigest() == digest == hashlib.sha256(data).hexdigest()


@pytest.mark.parametrize(
    "path",
    [
        "/releases/vps/0.0.1/demarly-vps-linux-amd64",
        "/releases/vps/9.9.9/SHA256SUMS",
        "/releases/vps/9.9.9/..%2Fsecret",
    ],
)
async def test_download_refuses_unknown_files(client, release_files, path):
    assert (await client.get(path)).status_code == 404


async def test_no_binaries_means_no_pinned_release(client, tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "vps_release_dir", str(tmp_path / "empty"))
    monkeypatch.setattr(settings, "public_api_url", "https://demarly.example")
    releases._digests.cache_clear()
    assert releases.default_release() is None
    response = await client.post("/api/connect-attempts", json={"product": "hermes"})
    assert response.status_code == 201, response.text
    assert "/releases/vps/" not in response.json()["setup_message"]


async def test_release_pins_follow_replaced_and_late_binaries(tmp_path, monkeypatch):
    settings = get_settings()
    monkeypatch.setattr(settings, "vps_release_dir", str(tmp_path))
    monkeypatch.setattr(settings, "public_api_url", "https://demarly.example")
    releases._digests.cache_clear()
    assert releases.default_release() is None  # nothing installed yet
    for arch in releases.ARCHES:
        (tmp_path / f"demarly-vps-linux-{arch}").write_bytes(b"one")
    first = releases.default_release()
    assert first is not None and first.amd64_sha256 == hashlib.sha256(b"one").hexdigest()
    (tmp_path / "demarly-vps-linux-amd64").write_bytes(b"replaced binary")
    second = releases.default_release()
    assert second.amd64_sha256 == hashlib.sha256(b"replaced binary").hexdigest()
