"""Compare two checkouts against the same local servers. No feeds are downloaded."""

import json
import os
import subprocess
import sys
import threading
import time
import tracemalloc
from contextlib import ExitStack
from pathlib import Path
from statistics import median

REPEATS = 9


def feed_workload(case):
    from fastProxy.proxy_sources import manager

    def endpoint(i):
        return f"8.1.{i // 256}.{i % 256}:{80 + i % 1000}"

    name, limit = "monosans", 20
    if case == "html":
        name = "free-proxy-list"
        body = (
            "<table>"
            + "".join(
                f"<tr><td>{endpoint(i)}</td><td>HTTP</td><td>AU</td><td>Australia</td>"
                "<td>Elite</td><td>No</td><td>now</td></tr>"
                for i in range(1, 301)
            )
            + "</table>"
        )
    else:
        limit = None if case == "full" else 20
        body = "".join(f"{endpoint(i)}\r\n" for i in range(1, 12001 if limit is None else 32001))
    manager._download = lambda url, context: body
    expected = [endpoint(i) for i in range(1, (limit or 12000) + 1)]

    def check(result):
        assert not result.error and [row["proxy"] for row in result.rows] == expected

    return lambda: manager._fetch(name, None, limit, None), check


def workload(case, addresses):
    from fastProxy import fetch_report

    if case in ("full", "sample", "html"):
        return feed_workload(case)
    workers = None if case == "default" else 8
    selected = addresses[:20] if workers is None else addresses

    def check(report):
        assert report.checked == len(selected)
        if case == "reject":
            assert not report.rows and report.failures == {"auth_required": len(selected)}
        else:
            assert not report.failures
            assert sorted(row["proxy"] for row in report.rows) == sorted(selected)

    return lambda: fetch_report(proxies=selected, c=workers, t=3), check


def client():
    import fastProxy

    assert Path(fastProxy.__file__).resolve().parent.parent == Path.cwd().resolve()
    case = sys.argv[2]
    run, check = workload(case, sys.argv[3:])
    check(run())
    # Measure allocation peaks separately. Tracing would skew wall and CPU times.
    if case == "memory":
        tracemalloc.start()
    for _line in sys.stdin:
        if case == "memory":
            tracemalloc.reset_peak()
            before = tracemalloc.get_traced_memory()[0]
        start = time.perf_counter_ns()
        cpu = time.process_time_ns()
        result = run()
        used = time.process_time_ns() - cpu
        elapsed = time.perf_counter_ns() - start
        if case == "memory":
            values = [(tracemalloc.get_traced_memory()[1] - before) / 1024]
        else:
            values = [elapsed / 1e6, used / 1e6]
        check(result)
        del result
        assert threading.active_count() == 1
        print(json.dumps(values), flush=True)


def compare(case, roots):
    from benchmark import loopback_servers

    with ExitStack() as stack:
        addresses = []
        env = dict(os.environ)
        if case not in ("full", "sample", "html"):
            delay = 0.025 if case in ("delayed", "default", "memory") else 0
            endpoints, env["SSL_CERT_FILE"] = loopback_servers(
                stack, delay=delay, reject=case == "reject"
            )
            addresses = ["127.0.0.1:" + row["port"] for row in endpoints]
        clients = []
        for root in roots:
            proc = stack.enter_context(
                subprocess.Popen(
                    [sys.executable, str(Path(__file__).resolve()), "--client", case, *addresses],
                    cwd=root,
                    env=dict(env, PYTHONPATH=str(root)),
                    text=True,
                    stdin=subprocess.PIPE,
                    stdout=subprocess.PIPE,
                )
            )
            clients.append(proc)
        samples = [[], []]
        for i in range(REPEATS + 1):
            for j in (i % 2, 1 - i % 2):
                proc = clients[j]
                proc.stdin.write("run\n")
                proc.stdin.flush()
                values = json.loads(proc.stdout.readline())
                if i:
                    samples[j].append(values)
        for proc in clients:
            proc.stdin.close()
            assert proc.wait(timeout=10) == 0
    medians = [[round(median(v), 4) for v in zip(*runs)] for runs in samples]
    print(case, *medians, flush=True)


if __name__ == "__main__":
    if sys.argv[1:2] == ["--client"]:
        client()
    else:
        if len(sys.argv) != 3:
            sys.exit("Usage: python benchmarks/compare.py BASELINE CHECKOUT")
        print(sys.version, "median [wall ms, CPU ms] or [peak KiB] for memory")
        paths = [Path(arg).resolve() for arg in sys.argv[1:]]
        for scenario in ("reject", "tls", "delayed", "default", "memory", "sample", "full", "html"):
            compare(scenario, paths)
