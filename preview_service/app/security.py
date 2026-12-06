import asyncio
import ipaddress
import socket
from urllib.parse import urlsplit


class UnsafeURLError(Exception):
    pass


async def validate_url(url: str) -> None:
    parts = urlsplit(url)
    if parts.scheme not in ("http", "https"):
        raise UnsafeURLError(f"Invalid URL scheme: {parts.scheme}")

    try:
        port = parts.port or 443
    except ValueError as e:
        raise UnsafeURLError("Invalid port") from e

    host = parts.hostname
    if host is None:
        raise UnsafeURLError(f"Invalid URL host: {host}")

    loop = asyncio.get_running_loop()
    try:
        infos = await loop.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except socket.gaierror as e:
        raise UnsafeURLError(f"Could not resolve host: {host}") from e

    for info in infos:
        ip_str = info[4][0].split("%")[0]
        ip = ipaddress.ip_address(ip_str)
        if not ip.is_global:
            raise UnsafeURLError(f"Blocked non-public address: {ip}")
