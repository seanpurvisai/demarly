"""safe_client: HTTPS only, loopback only by flag, no private ranges, no redirects, pinned address."""

from __future__ import annotations

import asyncio

import httpx
import pytest

from demarly import net
from demarly.errors import ApiError


def _resolver(*addresses: str):
    async def resolve(host: str, port: int) -> list[str]:
        return list(addresses)

    return resolve


def _echo_transport(seen: list[httpx.Request]) -> httpx.MockTransport:
    def handler(request: httpx.Request) -> httpx.Response:
        seen.append(request)
        return httpx.Response(200, json={"ok": True})

    return httpx.MockTransport(handler)


@pytest.mark.parametrize(
    "url",
    [
        "http://example.com/hook",  # plain http to a public host
        "ftp://example.com/x",
        "https://user:pass@example.com/x",  # credentials in the URL
        "https://10.0.0.8/x",
        "https://192.168.1.20:8443/x",
        "https://172.16.5.5/x",
        "https://169.254.169.254/latest/meta-data",  # cloud metadata
        "https://100.64.1.1/x",  # carrier-grade NAT
        "https://[fd00::1]/x",
        "https://[::ffff:10.0.0.1]/x",  # IPv4-mapped private address
        "https://0.0.0.0/x",
        "not a url",
        "https:///nohost",
    ],
)
def test_static_check_refuses(url):
    with pytest.raises(net.UnsafeUrlError):
        net.check_url(url)


def test_static_check_allows_public_https_and_local_by_flag():
    assert net.check_url("https://agent.example.com/v1/runs").host == "agent.example.com"
    assert net.check_url("https://8.8.8.8/x").host == "8.8.8.8"
    for url in ("http://localhost:8642/v1/runs", "http://127.0.0.1:9000/", "http://[::1]:9000/", "https://localhost/x"):
        net.check_url(url, allow_local=True)
        with pytest.raises(net.UnsafeUrlError):
            net.check_url(url, allow_local=False)
    assert issubclass(net.UnsafeUrlError, ApiError)
    assert net.UnsafeUrlError("x").status_code == 400 and net.UnsafeUrlError("x").code == "unsafe_url"


async def test_public_name_resolving_to_private_address_is_refused_before_sending():
    seen: list[httpx.Request] = []
    for answer in (["10.1.2.3"], ["93.184.216.34", "192.168.0.1"], ["169.254.169.254"], ["127.0.0.1"]):
        async with net.safe_client(
            transport=_echo_transport(seen), resolver=_resolver(*answer), allow_local=False
        ) as c:
            with pytest.raises(net.UnsafeUrlError):
                await c.get("https://rebind.example.com/x")
    assert seen == []


async def test_local_opt_in_never_authorizes_arbitrary_dns_or_transition_addresses():
    seen = []
    for address in ("127.0.0.1", "::1", "64:ff9b::a9fe:a9fe", "2002:7f00:1::1", "fec0::1"):
        async with net.safe_client(
            allow_local=True, resolver=_resolver(address), transport=_echo_transport(seen)
        ) as client:
            with pytest.raises(net.UnsafeUrlError):
                await client.get("https://agent.example.com/")
    assert not seen


async def test_embedding_endpoint_rejects_nonpublic_address(monkeypatch):
    from demarly.config import reset_settings
    from demarly.features.knowledge.retrieval import EmbeddingError, embed

    monkeypatch.setenv("EMBEDDINGS_MODEL", "test-model")
    monkeypatch.setenv("EMBEDDINGS_BASE_URL", "https://192.0.2.1")
    reset_settings()
    try:
        with pytest.raises(EmbeddingError) as exc:
            await embed(["private"])
        assert isinstance(exc.value.__cause__, net.UnsafeUrlError)
    finally:
        reset_settings()


async def test_http_to_a_name_that_is_not_loopback_is_refused_even_with_local_allowed():
    seen: list[httpx.Request] = []
    async with net.safe_client(
        transport=_echo_transport(seen), resolver=_resolver("93.184.216.34"), allow_local=True
    ) as c:
        with pytest.raises(net.UnsafeUrlError):
            await c.post("http://agent.example.com/hook", json={})
    assert seen == []


async def test_connection_is_pinned_to_the_checked_address_with_original_host_and_sni():
    seen: list[httpx.Request] = []
    async with net.safe_client(transport=_echo_transport(seen), resolver=_resolver("93.184.216.34")) as c:
        response = await c.post("https://agent.example.com:8443/v1/runs?x=1", json={"a": 1})
    assert response.status_code == 200
    (sent,) = seen
    assert sent.url.host == "93.184.216.34" and sent.url.port == 8443 and sent.url.path == "/v1/runs"
    assert sent.headers["host"] == "agent.example.com:8443"
    assert sent.extensions["sni_hostname"] == "agent.example.com"
    assert sent.headers["user-agent"].startswith("Demarly/")
    assert response.request.url.host == "agent.example.com"  # callers still see the URL they asked for


async def test_next_approved_address_is_tried_when_the_first_refuses_the_connection():
    attempts: list[str] = []

    def handler(request: httpx.Request) -> httpx.Response:
        attempts.append(request.url.host)
        if request.url.host == "93.184.216.34":
            raise httpx.ConnectError("refused", request=request)
        return httpx.Response(204)

    async with net.safe_client(
        transport=httpx.MockTransport(handler), resolver=_resolver("93.184.216.34", "93.184.216.35")
    ) as c:
        assert (await c.get("https://agent.example.com/")).status_code == 204
    assert attempts == ["93.184.216.34", "93.184.216.35"]


async def test_redirects_are_not_followed_and_cannot_be_enabled():
    def handler(request: httpx.Request) -> httpx.Response:
        return httpx.Response(302, headers={"Location": "http://169.254.169.254/latest/meta-data"})

    async with net.safe_client(transport=httpx.MockTransport(handler), resolver=_resolver("93.184.216.34")) as c:
        response = await c.get("https://agent.example.com/")
        assert response.status_code == 302 and not c.follow_redirects
        with pytest.raises(net.UnsafeUrlError):  # following by hand goes through the same guard
            await c.get(response.headers["location"])
    with pytest.raises(ValueError):
        net.safe_client(follow_redirects=True)
    with pytest.raises(ValueError):
        net.safe_client(verify=False)


async def test_timeouts_are_set_and_env_proxies_ignored():
    async with net.safe_client() as c:
        assert c.timeout.connect == 10.0 and c.timeout.read == 30.0
        assert c.trust_env is False
    async with net.safe_client(timeout=5.0, headers={"Authorization": "Bearer k"}) as c:
        assert c.timeout.read == 5.0 and c.headers["authorization"] == "Bearer k"


async def test_real_request_to_a_local_server_over_plain_http(monkeypatch):
    """End to end through the real transport: `localhost` is resolved, checked and reached."""
    received: list[bytes] = []

    async def handle(reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        received.append(await reader.readuntil(b"\r\n\r\n"))
        writer.write(b"HTTP/1.1 200 OK\r\nContent-Length: 2\r\nConnection: close\r\n\r\nok")
        await writer.drain()
        writer.close()

    server = await asyncio.start_server(handle, "127.0.0.1", 0)
    port = server.sockets[0].getsockname()[1]
    try:
        async with net.safe_client(allow_local=True) as c:
            response = await c.get(f"http://localhost:{port}/ping")
        assert response.text == "ok"
        assert f"host: localhost:{port}".encode() in received[0].lower()

        async with net.safe_client(allow_local=False) as c:
            with pytest.raises(net.UnsafeUrlError):
                await c.get(f"http://localhost:{port}/ping")
        assert len(received) == 1
    finally:
        server.close()
        await server.wait_closed()


async def test_setting_controls_the_default(monkeypatch):
    from demarly.config import reset_settings

    monkeypatch.setenv("ALLOW_LOCAL_AGENT_URLS", "false")
    reset_settings()
    try:
        with pytest.raises(net.UnsafeUrlError):
            net.check_url("http://localhost:8642/")
    finally:
        monkeypatch.setenv("ALLOW_LOCAL_AGENT_URLS", "true")
        reset_settings()
    net.check_url("http://localhost:8642/")
