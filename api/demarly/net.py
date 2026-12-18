"""Outbound HTTP to user-supplied URLs (agent gateways, wake webhooks). Always use `safe_client()`.

    async with safe_client() as client:
        response = await client.post(url, json=payload)

Rules enforced on every request, including each hop if a caller follows a redirect by hand:

* `https` only. Plain `http` is accepted only for loopback (`localhost`, `127.0.0.0/8`, `::1`) and
  only when `ALLOW_LOCAL_AGENT_URLS=true` (the default in the local build).
* The host must resolve to public addresses. Loopback needs the flag above; private, link-local
  (cloud metadata), carrier-grade NAT and other reserved ranges are always refused.
* The connection is pinned to the address that was checked, with the original name kept for the
  `Host` header and TLS, so a second DNS answer cannot redirect it (DNS rebinding).
* No credentials in the URL, redirects are not followed, timeouts are set, proxy environment
  variables are ignored.

A refused URL raises `UnsafeUrlError` (an `ApiError`, HTTP 400, code `unsafe_url`) before any byte
is sent. Use `check_url()` to validate a URL when the user saves it.

The idea follows Paperclip's `server/src/services/remote-http-fetch.ts`; no code was copied.
"""

from __future__ import annotations

import asyncio
import ipaddress
import socket
from collections.abc import Awaitable, Callable
from typing import Any

import httpx

from demarly.config import get_settings
from demarly.errors import ApiError

IPAddress = ipaddress.IPv4Address | ipaddress.IPv6Address
Resolver = Callable[[str, int], Awaitable[list[str]]]

DEFAULT_TIMEOUT = httpx.Timeout(30.0, connect=10.0)
USER_AGENT = "Demarly/0.1 (+agent-adapter)"


class UnsafeUrlError(ApiError):
    status_code = 400
    code = "unsafe_url"


def _allow_local(explicit: bool | None) -> bool:
    return get_settings().allow_local_agent_urls if explicit is None else explicit


def _parse_ip(host: str) -> IPAddress | None:
    try:
        ip = ipaddress.ip_address(host.strip("[]"))
    except ValueError:
        return None
    mapped = getattr(ip, "ipv4_mapped", None)
    return mapped or ip


def _is_local_name(host: str) -> bool:
    host = host.rstrip(".").lower()
    return host == "localhost" or host.endswith(".localhost")


def _check_ip(ip: IPAddress, *, allow_local: bool, host: str) -> None:
    if ip.is_loopback:
        if not allow_local:
            raise UnsafeUrlError(
                f"Local addresses are not allowed ({host}). Set ALLOW_LOCAL_AGENT_URLS=true to allow them."
            )
        return
    if not ip.is_global or ip.is_multicast or (
        isinstance(ip, ipaddress.IPv6Address) and (ip.is_reserved or ip.sixtofour or ip.teredo or ip.is_site_local)
    ):
        raise UnsafeUrlError(f"{host} resolves to a private or reserved address, which is not allowed.")


def check_url(url: str | httpx.URL, *, allow_local: bool | None = None) -> httpx.URL:
    """Static checks: scheme, host, credentials and literal addresses. Does not resolve names."""
    allow = _allow_local(allow_local)
    try:
        parsed = httpx.URL(str(url))
    except (httpx.InvalidURL, TypeError, ValueError) as exc:
        raise UnsafeUrlError("That is not a valid URL.") from exc
    if parsed.scheme not in ("http", "https"):
        raise UnsafeUrlError("The URL must start with https://.")
    host = parsed.host
    if not host:
        raise UnsafeUrlError("The URL has no host.")
    if parsed.userinfo:
        raise UnsafeUrlError("Do not put credentials in the URL.")
    ip = _parse_ip(host)
    if ip is not None:
        _check_ip(ip, allow_local=allow, host=host)
    elif _is_local_name(host) and not allow:
        raise UnsafeUrlError(
            f"Local addresses are not allowed ({host}). Set ALLOW_LOCAL_AGENT_URLS=true to allow them."
        )
    if parsed.scheme == "http":
        loopback = ip.is_loopback if ip is not None else _is_local_name(host)
        if not (allow and loopback):
            raise UnsafeUrlError("The URL must use https://. Plain http is allowed only for localhost.")
    return parsed


async def _system_resolver(host: str, port: int) -> list[str]:
    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise UnsafeUrlError(f"Could not resolve {host}.") from exc
    seen: dict[str, int] = {}
    for family, _type, _proto, _canon, sockaddr in infos:
        # IPv4 first: a server bound to 127.0.0.1 is the common case for "localhost" on Windows.
        seen.setdefault(str(sockaddr[0]), 0 if family == socket.AF_INET else 1)
    return sorted(seen, key=lambda address: seen[address])


async def resolve_and_check(
    url: str | httpx.URL, *, allow_local: bool | None = None, resolver: Resolver | None = None
) -> list[str] | None:
    """Full check. Returns the approved addresses to connect to, or None when the host is an IP literal."""
    allow = _allow_local(allow_local)
    parsed = check_url(url, allow_local=allow)
    host = parsed.host
    if _parse_ip(host) is not None:
        return None
    port = parsed.port or (443 if parsed.scheme == "https" else 80)
    addresses = await (resolver or _system_resolver)(host, port)
    if not addresses:
        raise UnsafeUrlError(f"Could not resolve {host}.")
    ips = [_parse_ip(a.split("%", 1)[0]) for a in addresses]
    for ip in ips:
        if ip is None:
            raise UnsafeUrlError(f"Could not resolve {host}.")
        _check_ip(ip, allow_local=allow and _is_local_name(host), host=host)
    if parsed.scheme == "http" and not all(ip is not None and ip.is_loopback for ip in ips):
        raise UnsafeUrlError("The URL must use https://. Plain http is allowed only for localhost.")
    return addresses


class GuardedTransport(httpx.AsyncBaseTransport):
    """Checks each request's URL, then sends it to the approved address only."""

    def __init__(
        self, inner: httpx.AsyncBaseTransport, *, allow_local: bool | None = None, resolver: Resolver | None = None
    ) -> None:
        self._inner = inner
        self._allow_local = allow_local
        self._resolver = resolver

    async def handle_async_request(self, request: httpx.Request) -> httpx.Response:
        addresses = await resolve_and_check(request.url, allow_local=self._allow_local, resolver=self._resolver)
        if addresses is None:
            return await self._inner.handle_async_request(request)
        hostname = request.url.host
        last_error: Exception | None = None
        for address in addresses:
            pinned = httpx.Request(
                request.method,
                request.url.copy_with(host=address),
                headers=request.headers,  # already carries the original Host header
                stream=request.stream,
                extensions={**request.extensions, "sni_hostname": hostname},
            )
            try:
                return await self._inner.handle_async_request(pinned)
            except (httpx.ConnectError, httpx.ConnectTimeout) as exc:
                last_error = exc  # nothing was sent; try the next approved address
        assert last_error is not None
        raise last_error

    async def aclose(self) -> None:
        await self._inner.aclose()


def safe_client(
    *,
    timeout: httpx.Timeout | float | None = None,
    allow_local: bool | None = None,
    transport: httpx.AsyncBaseTransport | None = None,
    resolver: Resolver | None = None,
    **kwargs: Any,
) -> httpx.AsyncClient:
    """An `httpx.AsyncClient` for calling user-supplied URLs. See the module docstring for the rules.

    `transport` and `resolver` exist for tests (`httpx.MockTransport`, a fake DNS answer); the guard
    still wraps them. Extra keyword arguments go to `httpx.AsyncClient` (`headers`, `base_url`, ...).
    """
    if kwargs.pop("follow_redirects", False):
        raise ValueError("safe_client never follows redirects; re-check and request each Location yourself")
    for forbidden in ("proxy", "proxies", "mounts", "trust_env", "verify"):
        if forbidden in kwargs:
            raise ValueError(f"safe_client does not accept {forbidden!r}")
    headers = httpx.Headers({"User-Agent": USER_AGENT})
    headers.update(kwargs.pop("headers", None) or {})
    inner = transport or httpx.AsyncHTTPTransport(trust_env=False, retries=0)
    return httpx.AsyncClient(
        transport=GuardedTransport(inner, allow_local=allow_local, resolver=resolver),
        timeout=DEFAULT_TIMEOUT if timeout is None else timeout,
        follow_redirects=False,
        trust_env=False,
        headers=headers,
        **kwargs,
    )
