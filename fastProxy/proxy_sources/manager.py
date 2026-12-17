"""Concurrent discovery, with per-source failures and fair sampling."""

from __future__ import annotations

import logging
import ssl
import sys
from concurrent.futures import ThreadPoolExecutor
from contextlib import closing
from dataclasses import dataclass
from http.client import HTTPException, HTTPSConnection
from itertools import islice, zip_longest
from time import perf_counter
from urllib.parse import urlsplit

from ..candidates import candidates, country_code
from .feeds import DEFAULT_SOURCES, SOURCES

logger = logging.getLogger(__name__)
MAX_BYTES = 2 * 1024 * 1024


@dataclass
class SourceResult:
    name: str
    rows: list[dict]
    elapsed_ms: int
    error: str = ""


def _download(url: str, context: ssl.SSLContext) -> str:
    # Connect only to the configured HTTPS origin. Do not follow feed redirects.
    parsed = urlsplit(url)
    path = parsed.path + ("?" + parsed.query if parsed.query else "")
    with closing(HTTPSConnection(parsed.hostname, timeout=6, context=context)) as conn:
        conn.request("GET", path, headers={"User-Agent": "fastProxy/2"})
        with conn.getresponse() as response:
            if response.status != 200:
                raise OSError(f"HTTP {response.status}")
            body = response.read(MAX_BYTES + 1)
            if len(body) > MAX_BYTES:
                raise ValueError("feed exceeds 2 MiB")
            return body.decode("utf-8-sig")


def _fetch(name, context, limit, country):
    source = SOURCES[name]
    start = perf_counter()
    error = ""
    try:
        data = source.parse(_download(source.url, context))
        rows = list(islice(candidates(data, name, country), limit))
        if not rows and not country:
            error = "no usable HTTP rows"
    except (HTTPException, OSError, ValueError, RecursionError) as exc:
        error = str(exc)
        rows = []
    if error:
        logger.warning("%s: %s", name, error)
    return SourceResult(name, rows, round((perf_counter() - start) * 1000), error)


class ProxySourceManager:
    def __init__(self, sources=None):
        if sources is None:
            sources = DEFAULT_SOURCES
        elif sources == "all":
            sources = SOURCES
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
