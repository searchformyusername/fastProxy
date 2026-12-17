"""Synchronous and async APIs. Each call owns its workers, TLS context and results."""

from __future__ import annotations

import logging
import ssl
import sys
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from heapq import nsmallest
from itertools import islice
from threading import Event, Lock

from .candidates import candidates, country_code
from .defaults import DEFAULT_LIMIT, REQUEST_TIMEOUT, THREAD_COUNT
from .output import save_rows, write_rows
from .verification import CheckFailed, validate_options, verify

logger = logging.getLogger(__package__)
logger.addHandler(logging.NullHandler())


@dataclass
class ProxyReport:
    """Diagnostics are separate from output rows, including on partial success."""

    rows: list[dict]
    checked: int
    failures: dict[str, int]
    source_errors: dict[str, str]
    error: str | None


def _rank(row):
    return row["latency_ms"], row["proxy"]


def _check(row: dict, timeout: float, context: ssl.SSLContext) -> dict:
    endpoint = row["ip"], int(row["port"]), timeout, context
    if row["proxy"].startswith("socks5h://"):
        _, elapsed = verify(*endpoint, protocol="socks5")
    else:
        _, elapsed = verify(*endpoint)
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


def _validate(rows, workers, timeout, stop, checks, failures, top):
    """Each worker takes the next candidate as soon as its previous check finishes."""
    if not rows or stop.is_set():
        return
    context = ssl.create_default_context()
    remaining = iter(rows)
    lock = Lock()

    def consume(errors):
        while not stop.is_set():
            with lock:
                row = next(remaining, None)
            if row is None:
                break
            try:
                result = _confirm(row, timeout, context, checks, stop)
            except CheckFailed as exc:
                errors[str(exc)] += 1
            else:
                if result is not None:
                    yield result

    count = min(workers, len(rows))

    def worker():
        errors = Counter()
        results = consume(errors)
        # A global top-N result must also be in its worker's top N.
        if top is not None and top * count < len(rows):
            return nsmallest(top, results, key=_rank), errors
        return list(results), errors

    if count == 1:
        verified, errors = worker()
        failures.update(errors)
        yield from verified
        return

    with ThreadPoolExecutor(max_workers=count) as pool:
        tasks = [pool.submit(worker) for _ in range(count)]
        try:
            for task in tasks:
                verified, errors = task.result()
                failures.update(errors)
                yield from verified
        except BaseException:
            stop.set()
            raise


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
        from .proxy_sources import ProxySourceManager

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
    verified = _validate(rows, workers, timeout, stop, checks, failures, top)
    working = sorted(verified, key=_rank)
    if top is not None:
        del working[top:]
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
