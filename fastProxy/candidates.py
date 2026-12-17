"""One normalization boundary for public feeds and caller-supplied rows."""

from __future__ import annotations

import re
import socket
from collections.abc import Iterable, Iterator, Mapping
from ipaddress import IPv4Address

from .defaults import PROXIFLY_SOCKS

# Accept canonical decimal octets only, even on platforms with permissive inet_pton.
_OCTET = r"(?:0|[1-9][0-9]{0,2})"
_ADDRESS = rf"({_OCTET}(?:\.{_OCTET}){{3}}):([0-9]{{1,5}})"
ENDPOINT = re.compile(r"(?:http://)?" + _ADDRESS, re.IGNORECASE | re.ASCII)
_SOCKS_ENDPOINT = re.compile(r"socks5h?://" + _ADDRESS, re.IGNORECASE | re.ASCII)
_COUNTRY = re.compile("[a-zA-Z]{2}")


def country_code(value: str) -> str:
    if not isinstance(value, str) or not _COUNTRY.fullmatch(value):
        raise ValueError("country must be a two-letter code, e.g. US")
    return value.upper()


def _label(value) -> str:
    # Feed metadata can reach both terminals and spreadsheet programs.
    if isinstance(value, str) and value.isprintable() and value[:1].isalpha():
        return value[:80].strip()
    return ""


def normalize(row, source: str, *, requested=None, seen=None) -> dict | None:
    if isinstance(row, str):
        raw = row
        row = None
    elif isinstance(row, Mapping):
        raw = row["proxy"] if "proxy" in row else f"{row.get('ip')}:{row.get('port')}"
        if not isinstance(raw, str):
            return None
    else:
        return None

    raw = raw.strip()
    # Bind a public feed to its registered protocol. Only trusted input may mix.
    socks = source == PROXIFLY_SOCKS
    match = (_SOCKS_ENDPOINT if socks else ENDPOINT).fullmatch(raw)
    if not match and source == "input":
        match = _SOCKS_ENDPOINT.fullmatch(raw)
        socks = True
    if not match:
        return None
    host = match[1]
    port = int(match[2])
    if not 1 <= port <= 65535:
        return None
    proxy = f"socks5h://{host}:{port}" if socks else f"{host}:{port}"
    if seen is not None and proxy in seen:
        return None

    code = country = ""
    if row is not None:
        country = _label(row.get("country"))
        code = _label(row.get("code") or country)
        code = code.upper() if _COUNTRY.fullmatch(code) else ""
    if requested and requested != code:
        return None

    try:
        ip = IPv4Address(socket.inet_pton(socket.AF_INET, host))
    except OSError:
        return None
    if ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return None
    # Only explicit input can address the user's own LAN or loopback servers.
    if ip.is_link_local or (source != "input" and not ip.is_global):
        return None
    return {
        "ip": host,
        "port": str(port),
        "proxy": proxy,
        "code": code,
        "country": country or code,
        "anonymity": (row is not None and _label(row.get("anonymity"))) or "unknown",
        "source": source,
    }


def candidates(rows: Iterable, source: str, country: str | None = None) -> Iterator[dict]:
    seen = set()
    for item in rows:
        row = normalize(item, source, requested=country, seen=seen)
        if row:
            seen.add(row["proxy"])
            yield row
