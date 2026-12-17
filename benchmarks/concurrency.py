"""Compare concurrency models against the same 32 loopback TLS endpoints."""

import asyncio
import ipaddress
import multiprocessing
import os
import ssl
import statistics
import sys
import time
from concurrent.futures import ProcessPoolExecutor
from contextlib import ExitStack
from functools import lru_cache

from fastProxy import fetch_proxies, fetch_proxies_async
from fastProxy.candidates import candidates
from fastProxy.fastProxy import _check

WORKERS = 8


@lru_cache(maxsize=1)
def process_context():
    return ssl.create_default_context()


def process_check(row):
    return _check(row, 3, process_context())


def processes(items):
    context = multiprocessing.get_context("spawn")
    with ProcessPoolExecutor(max_workers=WORKERS, mp_context=context) as pool:
        return list(pool.map(process_check, candidates(items, "input")))


async def native_async(items):
    import aiohttp

    connector = aiohttp.TCPConnector(limit=WORKERS, ssl=ssl.create_default_context())
    async with aiohttp.ClientSession(connector=connector) as client:

        async def check(row):
            async with client.get(
                "https://api.ipify.org/?format=json",
                proxy="http://" + row["proxy"],
                allow_redirects=False,
                timeout=aiohttp.ClientTimeout(total=3),
            ) as response:
                assert response.status == 200
                ipaddress.ip_address((await response.json(content_type=None))["ip"])
                return row

        return await asyncio.gather(*(check(row) for row in candidates(items, "input")))


def compare(items):
    cases = {
        "threads": lambda: fetch_proxies(c=WORKERS, t=3, proxies=items),
        "async API": lambda: asyncio.run(fetch_proxies_async(c=WORKERS, t=3, proxies=items)),
    }
    if "--threads-only" not in sys.argv:
        cases["native aiohttp"] = lambda: asyncio.run(native_async(items))
        cases["processes"] = lambda: processes(items)
    times = {name: [] for name in cases}
    expected = {"127.0.0.1:" + item["port"] for item in items}
    for _ in range(6):
        for name, run in cases.items():
            start = time.perf_counter()
            rows = run()
            times[name].append((time.perf_counter() - start) * 1000)
            assert {row["proxy"] for row in rows} == expected
    print(sys.version)
    print("GIL enabled:", getattr(sys, "_is_gil_enabled", lambda: True)())
    for name, samples in times.items():
        print(f"{name}: {statistics.median(samples[1:]):.1f} ms median", samples[1:])


if __name__ == "__main__":
    from benchmark import loopback_servers

    with ExitStack() as stack:
        delay = 0 if "--no-delay" in sys.argv else 0.025
        items, os.environ["SSL_CERT_FILE"] = loopback_servers(stack, delay=delay)
        compare(items)
