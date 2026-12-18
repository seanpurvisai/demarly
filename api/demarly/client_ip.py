"""Resolve the client address for IP-based rate limits."""

from ipaddress import IPv6Address, ip_address

from starlette.requests import Request

from demarly.config import get_settings


def _normalize(value: str) -> str | None:
    try:
        address = ip_address(value)
    except ValueError:
        return None
    if isinstance(address, IPv6Address) and address.ipv4_mapped:
        return str(address.ipv4_mapped)
    return str(address).split("%", 1)[0]


def client_ip(request: Request) -> str:
    # Enable only behind an ingress that strips and rewrites the configured header.
    header = get_settings().trusted_client_ip_header.strip()
    values = request.headers.getlist(header) if header else []
    if len(values) == 1 and "%" not in values[0] and (address := _normalize(values[0].strip())):
        return address
    return (_normalize(request.client.host) if request.client else None) or "::"
