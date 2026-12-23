"""SSRF-safe HTTP fetching and URL validation helpers."""

from __future__ import annotations

import ipaddress
import socket
from urllib.parse import urljoin, urlparse

import httpx

from backend.config import settings

MAX_RESPONSE_BYTES = 5 * 1024 * 1024  # 5 MiB
MAX_REDIRECTS = 5

_BLOCKED_HOSTNAMES = {"localhost", "localhost.localdomain"}
_BLOCKED_SUFFIXES = (".localhost", ".local", ".internal")


def _is_disallowed_ip(ip_obj: ipaddress.IPv4Address | ipaddress.IPv6Address) -> bool:
    """Return True if an IP address is loopback, private, link-local, multicast, or reserved."""
    return bool(
        not ip_obj.is_global
        or ip_obj.is_private
        or ip_obj.is_loopback
        or ip_obj.is_link_local
        or ip_obj.is_multicast
        or ip_obj.is_reserved
        or ip_obj.is_unspecified
    )


def validate_url_syntax(url: str) -> str:
    """Validate URL scheme, hostname, and literal IP without performing DNS resolution."""
    cleaned = url.strip()
    parsed = urlparse(cleaned)
    if parsed.scheme.lower() not in {"http", "https"}:
        raise ValueError("URL must use http or https.")
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    if not hostname:
        raise ValueError("URL must include a valid hostname.")
    if hostname in _BLOCKED_HOSTNAMES or any(hostname.endswith(sfx) for sfx in _BLOCKED_SUFFIXES):
        raise ValueError(f"Host {hostname!r} is not allowed.")

    try:
        ip_obj = ipaddress.ip_address(hostname)
    except ValueError:
        ip_obj = None

    if ip_obj is not None and _is_disallowed_ip(ip_obj):
        raise ValueError(f"Target IP {hostname} is not allowed.")

    return cleaned


def validate_external_url(url: str) -> str:
    """Validate URL syntax and ensure all resolved DNS addresses are public/global."""
    cleaned = validate_url_syntax(url)
    parsed = urlparse(cleaned)
    hostname = (parsed.hostname or "").strip().lower().rstrip(".")
    port = parsed.port or (443 if parsed.scheme.lower() == "https" else 80)

    try:
        addr_infos = socket.getaddrinfo(hostname, port, type=socket.SOCK_STREAM)
    except socket.gaierror as exc:
        raise ValueError(f"Unable to resolve host {hostname!r}: {exc}") from exc

    if not addr_infos:
        raise ValueError(f"Host {hostname!r} did not resolve to any addresses.")

    for info in addr_infos:
        raw_ip = info[4][0].split("%", 1)[0]
        ip_obj = ipaddress.ip_address(raw_ip)
        if _is_disallowed_ip(ip_obj):
            raise ValueError(f"Target host {hostname!r} resolves to disallowed IP {raw_ip}.")

    return cleaned


async def safe_fetch_text(
    url: str,
    *,
    headers: dict[str, str] | None = None,
    timeout: float | None = None,
    max_bytes: int = MAX_RESPONSE_BYTES,
) -> str:
    """Fetch text from an external URL with SSRF checks on every redirect and bounded size."""
    current_url = url.strip()
    effective_timeout = timeout or settings.http_timeout

    async with httpx.AsyncClient(timeout=effective_timeout, follow_redirects=False) as client:
        for _ in range(MAX_REDIRECTS + 1):
            validate_external_url(current_url)
            async with client.stream("GET", current_url, headers=headers) as resp:
                if resp.status_code in {301, 302, 303, 307, 308}:
                    location = resp.headers.get("location")
                    if not location:
                        raise ValueError("Redirect response missing Location header.")
                    current_url = urljoin(current_url, location.strip())
                    continue

                resp.raise_for_status()
                content_length = resp.headers.get("content-length")
                if content_length:
                    try:
                        if int(content_length) > max_bytes:
                            raise ValueError(f"Response exceeds maximum allowed size of {max_bytes} bytes.")
                    except ValueError as exc:
                        if "maximum allowed size" in str(exc):
                            raise

                chunks: list[bytes] = []
                total = 0
                async for chunk in resp.aiter_bytes():
                    total += len(chunk)
                    if total > max_bytes:
                        raise ValueError(f"Response exceeds maximum allowed size of {max_bytes} bytes.")
                    chunks.append(chunk)

                encoding = resp.encoding or "utf-8"
                return b"".join(chunks).decode(encoding, errors="replace")

    raise ValueError(f"Exceeded maximum redirects ({MAX_REDIRECTS}).")
