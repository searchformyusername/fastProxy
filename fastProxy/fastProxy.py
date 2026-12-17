"""Synchronous and async APIs. Each call owns its workers, TLS context and results."""

from __future__ import annotations

import json
import logging
import socket
import ssl
import sys
from concurrent.futures import FIRST_COMPLETED, ThreadPoolExecutor, wait
from contextlib import contextmanager, suppress
from http.client import HTTPException, HTTPResponse
from ipaddress import ip_address
from itertools import islice
from threading import Event, Timer
from time import perf_counter

from .candidates import candidates, country_code
from .output import save_rows, write_rows
from .proxy_sources import ProxySourceManager

THREAD_COUNT = 8
REQUEST_TIMEOUT = 4
DEFAULT_LIMIT = 20
CHECK_HOST = "api.ipify.org"
logger = logging.getLogger(__name__)


CONNECT = f"CONNECT {CHECK_HOST}:443 HTTP/1.1\r\nHost: {CHECK_HOST}:443\r\n\r\n".encode()
GET_IP = f"GET /?format=json HTTP/1.1\r\nHost: {CHECK_HOST}\r\nConnection: close\r\n\r\n".encode()


@contextmanager
def _deadline(sock, end):
    # A socket timeout alone resets on each read. A duplicate lets us interrupt
    # the same connection even after wrap_socket takes ownership of the original.
    with sock.dup() as guard:

        def interrupt():
            with suppress(OSError):
                guard.shutdown(socket.SHUT_RDWR)

        timer = Timer(max(0, end - perf_counter()), interrupt)
        timer.start()
        try:
            yield
        finally:
            timer.cancel()
            timer.join()


def _probe(sock, context):
    sock.sendall(CONNECT)
    with HTTPResponse(sock, method="CONNECT") as tunnel:
        tunnel.begin()
        if tunnel.status != 200:
            return False

    with context.wrap_socket(sock, server_hostname=CHECK_HOST) as tls:
        tls.sendall(GET_IP)
        with HTTPResponse(tls) as response:
            response.begin()
            if response.status != 200:
                return False
            body = response.read(257)
            if len(body) > 256:
                return False
            echo = json.loads(body)
            if not isinstance(echo, dict) or not isinstance(echo.get("ip"), str):
                return False
            ip_address(echo["ip"])
            return True


def _check(row: dict, timeout: float, context: ssl.SSLContext) -> dict | None:
    start = perf_counter()
    end = start + timeout
    try:
        with socket.create_connection((row["ip"], int(row["port"])), timeout=timeout) as sock:
            with _deadline(sock, end):
                if not _probe(sock, context) or perf_counter() > end:
                    return None
    except (HTTPException, OSError, ValueError) as exc:
        logger.debug("Check failed for %s: %s", row["proxy"], type(exc).__name__)
        return None
    return {**row, "type": "https", "latency_ms": round((perf_counter() - start) * 1000, 2)}


def _validate(rows, workers, timeout, stop):
    """Refill idle slots immediately without scheduling the whole input at once."""
    if not rows or stop.is_set():
        return
    context = ssl.create_default_context()
    remaining = iter(rows)
    with ThreadPoolExecutor(max_workers=workers) as pool:
        pending = {pool.submit(_check, row, timeout, context) for row in islice(remaining, workers)}
        while pending:
            done, pending = wait(pending, return_when=FIRST_COMPLETED)
            if stop.is_set():
                return
            for row in islice(remaining, len(done)):
                pending.add(pool.submit(_check, row, timeout, context))
            for future in done:
                result = future.result()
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
) -> list[dict]:
    """Check up to max_proxies unique candidates, then return the fastest top successes.

    c sets concurrent workers, t sets the per-proxy deadline in seconds. With explicit
    proxies (IP:port strings or mappings), no feeds are contacted. g exports working
    proxies and a exports all selected candidates before validation.
    """
    return _fetch(
        Event(), c, t, g, a, proxies, max_proxies, country=country, sources=sources, top=top
    )


async def fetch_proxies_async(*args, **kwargs) -> list[dict]:
    """Await fetch_proxies with the same options while the event loop stays responsive.

    Cancellation stops new checks. In-flight socket operations finish under their
    configured timeouts. A file replacement already in progress can complete.
    """
    import asyncio

    stop = Event()
    try:
        return await asyncio.to_thread(_fetch, stop, *args, **kwargs)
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
):
    workers = THREAD_COUNT if c is None else c
    timeout = REQUEST_TIMEOUT if t is None else t
    if type(workers) is not int or not 1 <= workers <= 64:
        raise ValueError("workers must be an integer from 1 to 64")
    if type(timeout) not in (int, float) or not 0 < timeout <= 300:
        raise ValueError("timeout must be between 0 (exclusive) and 300 seconds")
    for name, value in (("max_proxies", max_proxies), ("top", top)):
        if value is not None and (type(value) is not int or not 1 <= value <= sys.maxsize):
            raise ValueError(f"{name} must be a positive integer")
    if country is not None:
        country = country_code(country)
    if proxies is None:
        rows = ProxySourceManager(sources).fetch_all(max_proxies or DEFAULT_LIMIT, country=country)
    else:
        if sources is not None:
            raise ValueError("choose either explicit proxies or sources")
        if isinstance(proxies, str):
            proxies = proxies.splitlines()
        rows = list(islice(candidates(proxies, "input", country), max_proxies))
    if a and not stop.is_set():
        save_rows(rows, "proxy_list/all_proxies.csv", "csv")

    working = sorted(
        _validate(rows, workers, timeout, stop), key=lambda row: (row["latency_ms"], row["proxy"])
    )[:top]
    if g and not stop.is_set():
        save_rows(working, "proxy_list/working_proxies.csv", "csv")
    return working


def printer(proxies=()):
    """Print one usable proxy URL per line."""
    write_rows(proxies, sys.stdout, "text")
