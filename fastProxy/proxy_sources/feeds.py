"""Small, offline-testable adapters for each published wire format."""

from __future__ import annotations

import json
from collections.abc import Iterable
from dataclasses import dataclass
from html.parser import HTMLParser
from typing import Callable


class _Table(HTMLParser):
    """Keep text inside nested cells, e.g. an IP followed by a span for the port."""

    def __init__(self):
        super().__init__()
        self.rows = []
        self.cells = []
        self.cell = None

    def handle_starttag(self, tag, attrs):
        if tag == "tr":
            self.cells = []
        elif tag == "td":
            self.cell = ""

    def handle_data(self, data):
        if self.cell is not None:
            self.cell += data

    def handle_endtag(self, tag):
        if tag == "td" and self.cell is not None:
            self.cells.append(self.cell.strip())
            self.cell = None
        elif tag == "tr" and self.cells:
            self.rows.append(self.cells)


def free_proxy_list(text: str):
    table = _Table()
    try:
        table.feed(text)
        table.close()
    except (AssertionError, NotImplementedError) as exc:
        # Older HTMLParser versions fail on malformed marked sections.
        raise ValueError("invalid HTML") from exc
    for cells in table.rows:
        if len(cells) >= 7 and cells[1].lower() in ("http", "https"):
            endpoint = cells[0]
        elif len(cells) == 8 and cells[1].isdigit():  # Original split IP and port
            endpoint = f"{cells[0]}:{cells[1]}"
        else:
            continue
        yield dict(proxy=endpoint, code=cells[2], country=cells[3], anonymity=cells[4])


def _objects(text, key=None):
    data = json.loads(text)
    if key and isinstance(data, dict):
        data = data.get(key)
    if not isinstance(data, list):
        raise ValueError("unexpected feed format")
    return (item for item in data if isinstance(item, dict))


def geonode(text: str):
    for item in _objects(text, "data"):
        protocols = item.get("protocols")
        if isinstance(protocols, str):
            protocols = protocols.split(",")
        if isinstance(protocols, list) and any(
            str(p).strip().lower() in ("http", "https") for p in protocols
        ):
            yield dict(
                ip=item.get("ip"),
                port=item.get("port"),
                country=item.get("country"),
                anonymity=item.get("anonymityLevel"),
            )


def proxyscrape(text: str):
    for item in _objects(text, "proxies"):
        if item.get("protocol") == "http" and item.get("alive") is not False:
            geo = item.get("ip_data")
            geo = geo if isinstance(geo, dict) else {}
            yield dict(
                ip=item.get("ip"),
                port=item.get("port"),
                code=geo.get("countryCode"),
                country=geo.get("country"),
                anonymity=item.get("anonymity"),
            )


def proxifly(text: str):
    for item in _objects(text):
        if item.get("protocol") == "http":
            geo = item.get("geolocation")
            yield dict(
                proxy=item.get("proxy"),
                anonymity=item.get("anonymity"),
                country=geo.get("country") if isinstance(geo, dict) else "",
            )


def spys(text: str):
    levels = {"N": "transparent", "A": "anonymous", "H": "elite"}
    for line in text.splitlines():
        parts = line.split()
        if len(parts) >= 2:
            code, _, flags = parts[1].partition("-")
            yield {"proxy": parts[0], "code": code, "anonymity": levels.get(flags[:1])}


@dataclass(frozen=True)
class Source:
    url: str
    parse: Callable[[str], Iterable] = str.splitlines


RAW = "https://raw.githubusercontent.com/"
SOURCES = {
    "monosans": Source(RAW + "monosans/proxy-list/main/proxies/http.txt"),
    "proxyscrape": Source(
        "https://api.proxyscrape.com/v4/free-proxy-list/get?"
        "request=display_proxies&proxy_format=protocolipport&format=json&protocol=http",
        proxyscrape,
    ),
    "geonode": Source(
        "https://proxylist.geonode.com/api/proxy-list?"
        "protocols=http%2Chttps&limit=500&page=1&sort_by=lastChecked&sort_type=desc",
        geonode,
    ),
    "free-proxy-list": Source("https://free-proxy-list.net/", free_proxy_list),
    "dahono": Source(RAW + "Dahono-com/free-proxy-list/main/proxies/http.txt"),
    "proxifly": Source(
        RAW + "proxifly/free-proxy-list/main/proxies/protocols/http/data.json", proxifly
    ),
    "iplocate": Source(RAW + "iplocate/free-proxy-list/main/protocols/http.txt"),
    "speedx": Source(RAW + "TheSpeedX/PROXY-List/master/http.txt"),
    "spys": Source("https://spys.me/proxy.txt", spys),
    "proxyspace": Source("https://proxyspace.pro/http.txt"),
    "openproxylist": Source("https://api.openproxylist.xyz/http.txt"),
    "roosterkid": Source(RAW + "roosterkid/openproxylist/main/HTTPS_RAW.txt"),
}
DEFAULT_SOURCES = ("monosans", "proxyscrape", "geonode", "free-proxy-list", "dahono")
