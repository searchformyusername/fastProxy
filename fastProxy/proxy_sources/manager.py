"""Concurrent discovery, with per-source failures and fair sampling."""

from __future__ import annotations

import socket
import ssl
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPException, HTTPSConnection
from itertools import chain, islice, zip_longest
from time import perf_counter
from urllib.parse import urlsplit

from ..candidates import candidates, country_code, normalize
from ..defaults import PROXIFLY_SOCKS
from ..transport import deadline, read_bounded
from .feeds import DEFAULT_SOURCES, SOURCES, plain_rows

FEED_TIMEOUT = 6
MAX_BYTES = 2 * 1024 * 1024


@dataclass
class SourceResult:
    name: str
    rows: list[dict]
    elapsed_ms: int
    error: str = ""


class _FeedStatus(Exception):
    """A non-success status from a feed's HTTPS origin."""


def _download(url: str, context: ssl.SSLContext) -> str:
    # Connect only to the configured HTTPS origin. Do not follow feed redirects.
    parsed = urlsplit(url)
    path = parsed.path + ("?" + parsed.query if parsed.query else "")
    end = perf_counter() + FEED_TIMEOUT
    with closing(
        HTTPSConnection(parsed.hostname, port=parsed.port, timeout=FEED_TIMEOUT, context=context)
    ) as conn:
        conn.connect()
        with deadline(conn.sock, end):
            conn.request("GET", path, headers={"User-Agent": "fastProxy/2"})
            with conn.getresponse() as response:
                if response.status != 200:
                    raise _FeedStatus(response.status)
                body = read_bounded(response, MAX_BYTES)
    return body.decode("utf-8-sig")


def _fetch(name, context, limit, country):
    source = SOURCES[name]
    start = perf_counter()
    error = ""
    rows = []
    try:
        text = _download(source.url, context)
    except _FeedStatus as exc:
        error = f"http_{exc.args[0]}"
    except (TimeoutError, socket.timeout):
        error = "timeout"
    except ssl.SSLError:
        error = "tls"
    except (HTTPException, ValueError):
        error = "invalid_response"
    except OSError:
        error = "network"
    else:
        try:
            # An empty source is an error. A healthy source with no matches
            # for the requested country is a normal result.
            if source.parse is str.splitlines and limit is not None:
                data = plain_rows(text)
            else:
                data = iter(source.parse(text))
            first = next((item for item in data if normalize(item, name)), None)
            if first is None:
                error = "empty_feed"
            else:
                selected = candidates(chain((first,), data), name, country)
                rows = list(islice(selected, limit))
        except (ValueError, RecursionError):
            error = "invalid_feed"
    return SourceResult(name, rows, round((perf_counter() - start) * 1000), error)


class ProxySourceManager:
    def __init__(self, sources=None):
        if sources is None:
            sources = DEFAULT_SOURCES
        elif sources == "all":
            # Preserve the HTTP-only output expected by existing callers.
            sources = [name for name in SOURCES if name != PROXIFLY_SOCKS]
        elif isinstance(sources, str):
            sources = [sources]
        self.sources = tuple(dict.fromkeys(sources))
        if not self.sources or any(name not in SOURCES for name in self.sources):
            raise ValueError("unknown or empty source selection")
        self.results: list[SourceResult] = []

    def fetch_all(self, max_proxies: int | None = 50, *, country: str | None = None) -> list[dict]:
        """Return unverified candidates. Pass None to sample every available row."""
        if max_proxies is not None and (
            type(max_proxies) is not int or not 1 <= max_proxies <= sys.maxsize
        ):
            raise ValueError("max_proxies must be a positive integer")
        if country is not None:
            country = country_code(country)
        names = self.sources
        if country:
            names = [name for name in names if SOURCES[name].parse != str.splitlines]
        if not names:
            raise ValueError("selected sources have no country data")
        context = ssl.create_default_context()
        with ThreadPoolExecutor(max_workers=min(6, len(names))) as pool:
            tasks = [pool.submit(_fetch, name, context, max_proxies, country) for name in names]
            self.results = [task.result() for task in tasks]

        # A slow or large first source must not monopolize a small candidate budget.
        unique = {}
        for group in zip_longest(*(r.rows for r in self.results)):
            for row in group:
                if row:
                    unique.setdefault(row["proxy"], row)
                    if len(unique) == max_proxies:
                        return list(unique.values())
        return list(unique.values())
