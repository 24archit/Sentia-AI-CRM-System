"""Fetch a public web page without letting it reach our own network (SSRF)."""

import asyncio
import ipaddress
import socket
from urllib.parse import urljoin, urlsplit

import httpx

from ..jobs import PermanentError

MAX_BYTES = 10 * 1024 * 1024
TYPES = {
    "text/html": "html", "application/xhtml+xml": "html", "application/pdf": "pdf",
    "text/plain": "txt", "text/markdown": "md", "text/csv": "csv",
}  # fmt: skip


async def _public_address(host: str, port: int) -> str:
    try:
        infos = await asyncio.get_running_loop().getaddrinfo(host, port, type=socket.SOCK_STREAM)
    except (socket.gaierror, UnicodeError) as exc:
        raise ValueError("That website address could not be found") from exc
    addresses = [ipaddress.ip_address(i[4][0]) for i in infos]
    if not addresses or any(not a.is_global or a.is_multicast for a in addresses):
        raise PermanentError("Only public websites can be added")
    return str(next((a for a in addresses if a.version == 4), addresses[0]))


def check_url(url: str) -> str:
    parts = urlsplit(url.strip())
    if parts.scheme not in {"http", "https"} or not parts.hostname:
        raise PermanentError("Enter a full http or https address")
    if parts.username or parts.password:
        raise PermanentError("Addresses with a username or password are not allowed")
    if parts.port not in {None, 80, 443}:
        raise PermanentError("Only standard web ports are allowed")
    return url.strip()


async def fetch(url: str) -> tuple[bytes, str]:
    """Return (body, extension). Each redirect hop is checked and pinned again."""
    async with httpx.AsyncClient(timeout=20, follow_redirects=False, trust_env=False) as client:
        for _ in range(6):
            parts = urlsplit(check_url(url))
            port = parts.port or (443 if parts.scheme == "https" else 80)
            address = await _public_address(parts.hostname, port)
            # Connect to the address we checked, not whatever DNS says next time.
            pinned = httpx.URL(url).copy_with(host=address)
            request = client.build_request(
                "GET", pinned,
                headers={"Host": parts.netloc, "User-Agent": "SentiaBot/1.0", "Accept": "text/html,*/*"},
                extensions={"sni_hostname": parts.hostname},
            )  # fmt: skip
            response = await client.send(request, stream=True)
            try:
                if response.is_redirect:
                    url = urljoin(url, response.headers.get("location", ""))
                    continue
                if response.status_code in {401, 403, 404, 410}:
                    raise PermanentError(f"The website answered {response.status_code} for this page")
                response.raise_for_status()
                mime = response.headers.get("content-type", "text/html").split(";")[0].strip().lower()
                if mime not in TYPES:
                    raise PermanentError(f"Pages of type {mime} are not supported")
                body = bytearray()
                async for part in response.aiter_bytes():
                    body += part
                    if len(body) > MAX_BYTES:
                        raise PermanentError("This page is larger than 10 MB")
                return bytes(body), TYPES[mime]
            finally:
                await response.aclose()
    raise PermanentError("Too many redirects")
