"""Synchronous and async APIs. Each call owns its workers, TLS context and results."""

from __future__ import annotations

import ssl
import sys
from collections import Counter
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from dataclasses import dataclass
from itertools import islice
from threading import Event

from .candidates import candidates, country_code
from .output import save_rows, write_rows
from .proxy_sources import ProxySourceManager
from .verification import CheckFailed, validate_options, verify

THREAD_COUNT = 8
REQUEST_TIMEOUT = 4
DEFAULT_LIMIT = 20


@dataclass
class ProxyReport:
    """Diagnostics are separate from output rows, including on partial success."""

    rows: list[dict]
    checked: int
    failures: dict[str, int]
    source_errors: dict[str, str]

    error: str | None


def _check(row: dict, timeout: float, context: ssl.SSLContext) -> dict:
    _, elapsed = verify(row["ip"], int(row["port"]), timeout, context)
    return {**row, "type": "https", "latency_ms": elapsed}


def _confirm(row, timeout, context, checks, stop):
    elapsed = 0.0
    for _ in range(checks):
        if stop.is_set():
            return None
        result = _check(row, timeout, context)
        if result is None:
            return None
        elapsed += result["latency_ms"]
    if checks > 1:
        result["latency_ms"] = round(elapsed / checks, 2)
    return result


def _validate(rows, workers, timeout, stop, checks, failures):
    """Refill idle slots immediately without scheduling the whole input at once."""
    if not rows or stop.is_set():
        return
    context = ssl.create_default_context()
    remaining = iter(rows)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {
            pool.submit(_confirm, row, timeout, context, checks, stop)
            for row in islice(remaining, workers)
        }
        while pending:
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            if stop.is_set():
                return
            for row in islice(remaining, len(done)):
                pending.add(pool.submit(_confirm, row, timeout, context, checks, stop))
            for future in done:
                try:
                    result = future.result()
                except CheckFailed as exc:
                    failures[str(exc)] += 1
                    continue
                if result is not None:
                    yield result


def fetch_proxies(
    c=None,
    t=None,
    g=False,
    a=False,
    proxies=None,
    max_proxies=None,
    *,
    country=None,
    sources=None,
    top=None,
    checks=1,
) -> list[dict]:
    """Check up to max_proxies unique candidates, then return the fastest top successes.

    c sets concurrent workers, t sets the per-proxy deadline in seconds. With explicit
    proxies (IP:port strings or mappings), no feeds are contacted. g exports working
    proxies and a exports all selected candidates before validation. checks sets
    the number of consecutive successful connections each candidate must make.
    """
    return fetch_report(
        c, t, g, a, proxies, max_proxies, country=country, sources=sources, top=top, checks=checks
    ).rows


def fetch_report(*args, **kwargs) -> ProxyReport:
    """Like fetch_proxies, with per-feed errors and failure counts by reason."""
    return _fetch(Event(), *args, **kwargs)


async def fetch_proxies_async(*args, **kwargs) -> list[dict]:
    """Await fetch_proxies with the same options while the event loop stays responsive.

    Cancellation stops new checks. In-flight socket operations finish under their
    configured timeouts. A file replacement already in progress can complete.
    """
    import asyncio

    stop = Event()
    try:
        report = await asyncio.to_thread(_fetch, stop, *args, **kwargs)
        return report.rows
    except asyncio.CancelledError:
        stop.set()
        raise


def _fetch(
    stop,
    c=None,
    t=None,
    g=False,
    a=False,
    proxies=None,
    max_proxies=None,
    *,
    country=None,
    sources=None,
    top=None,
    checks=1,
):
    workers = THREAD_COUNT if c is None else c
    timeout = REQUEST_TIMEOUT if t is None else t
    if type(workers) is not int or not 1 <= workers <= 64:
        raise ValueError("workers must be an integer from 1 to 64")
    validate_options(timeout, checks)
    for name, value in (("max_proxies", max_proxies), ("top", top)):
        if value is not None and (type(value) is not int or not 1 <= value <= sys.maxsize):
            raise ValueError(f"{name} must be a positive integer")
    if country is not None:
        country = country_code(country)
    source_errors = {}
    unavailable = False
    if proxies is None:
        manager = ProxySourceManager(sources)
        rows = manager.fetch_all(max_proxies or DEFAULT_LIMIT, country=country)
        source_errors = {r.name: r.error for r in manager.results if r.error}
        unavailable = len(source_errors) == len(manager.results)
    else:
        if sources is not None:
            raise ValueError("choose either explicit proxies or sources")
        if isinstance(proxies, str):
            proxies = proxies.splitlines()
        rows = list(islice(candidates(proxies, "input", country), max_proxies))
    if a and not stop.is_set():
        save_rows(rows, "proxy_list/all_proxies.csv", "csv")

    failures = Counter()
    working = sorted(
        _validate(rows, workers, timeout, stop, checks, failures),
        key=lambda row: (row["latency_ms"], row["proxy"]),
    )[:top]
    if g and not stop.is_set():
        save_rows(working, "proxy_list/working_proxies.csv", "csv")
    error = None
    if not working:
        error = "no_verified_proxies" if rows else "no_candidates"
        if unavailable:
            error = "sources_unavailable"
    return ProxyReport(working, len(rows), dict(failures), source_errors, error)


def printer(proxies=()):
    """Print one usable proxy URL per line."""
    write_rows(proxies, sys.stdout, "text")
