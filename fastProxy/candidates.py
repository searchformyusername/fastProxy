"""One normalization boundary for public feeds and caller-supplied rows."""

from __future__ import annotations

import re
from collections.abc import Iterable, Iterator, Mapping
from ipaddress import IPv4Address

ENDPOINT = re.compile(r"(?:http://)?([0-9.]{7,15}):([0-9]{1,5})", re.IGNORECASE)


def country_code(value: str) -> str:
    if not isinstance(value, str) or not re.fullmatch(r"[a-zA-Z]{2}", value):
        raise ValueError("country must be a two-letter code, e.g. US")
    return value.upper()


def _label(value) -> str:
    # Feed metadata can reach both terminals and spreadsheet programs.
    if isinstance(value, str) and value.isprintable() and value[:1].isalpha():
        return value[:80].strip()
    return ""


def normalize(row, source: str) -> dict | None:
    if isinstance(row, str):
        row = {"proxy": row}
    if not isinstance(row, Mapping):
        return None
    raw = row.get("proxy", f"{row.get('ip')}:{row.get('port')}")
    match = ENDPOINT.fullmatch(raw.strip()) if isinstance(raw, str) else None
    if not match:
        return None
    try:
        ip = IPv4Address(match[1])
    except ValueError:
        return None
    port = int(match[2])
    if not 1 <= port <= 65535 or ip.is_multicast or ip.is_unspecified or ip.is_reserved:
        return None
    # Only explicit input can address the user's own LAN or loopback servers.
    if ip.is_link_local or (source != "input" and not ip.is_global):
        return None
    country = _label(row.get("country"))
    code = _label(row.get("code") or country)
    if not re.fullmatch("[A-Za-z]{2}", code):
        code = ""
    return {
        "ip": str(ip),
        "port": str(port),
        "proxy": f"{ip}:{port}",
        "code": code.upper(),
        "country": country or code.upper(),
        "anonymity": _label(row.get("anonymity")) or "unknown",
        "source": source,
    }


def candidates(rows: Iterable, source: str, country: str | None = None) -> Iterator[dict]:
    seen = set()
    for item in rows:
        row = normalize(item, source)
        if not row or (country and row["code"] != country) or row["proxy"] in seen:
            continue
        seen.add(row["proxy"])
        yield row
