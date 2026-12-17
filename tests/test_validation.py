"""Exercise actual CONNECT, TLS, echo validation and worker limits on loopback."""

import asyncio
import csv
import ssl
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from socketserver import StreamRequestHandler, TCPServer

import pytest
import trustme

from fastProxy import fastProxy as core
from fastProxy import fetch_proxies, fetch_proxies_async


class Tunnel(StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(2)
        self.server.requests.append(self.rfile.readline())
        while self.rfile.readline().strip():
            pass
        if self.server.stall:
            self.server.stall.wait(2)
            return
        self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        try:
            with self.server.context.wrap_socket(self.connection, server_side=True) as tls:
                with tls.makefile("rb") as stream:
                    self.server.requests.append(stream.readline())
                    while stream.readline().strip():
                        pass
                tls.sendall(
                    b"HTTP/1.1 %d OK\r\nConnection: close\r\nContent-Length: %d\r\n\r\n"
                    % (self.server.status, len(self.server.body))
                    + self.server.body
                )
        except ssl.SSLError:
            # The client intentionally rejects invalid certificates.
            pass


@contextmanager
def tunnel(body=b'{"ip":"1.1.1.1"}', hostname="api.ipify.org", status=200, stall=None):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ca = trustme.CA()
    ca.issue_cert(hostname).configure_cert(context)
    with TCPServer(("127.0.0.1", 0), Tunnel) as server, ca.cert_pem.tempfile() as cert:
        server.context, server.requests = context, []
        server.status, server.body, server.stall = status, body, stall
        server.timeout = 3
        thread = threading.Thread(target=server.handle_request)
        thread.start()
        try:
            yield f"127.0.0.1:{server.server_address[1]}", cert, server.requests
        finally:
            if stall:
                stall.set()
            thread.join(4)
            assert not thread.is_alive()


def trust_test_ca(monkeypatch, cert):
    # Apple's LibreSSL ignores SSL_CERT_FILE. Load the test root explicitly.
    context = ssl.create_default_context(cafile=cert)
    monkeypatch.setattr(ssl, "create_default_context", lambda: context)


def test_verified_tunnel_without_environment_bypass(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("NO_PROXY", "*")
    with tunnel() as (proxy, cert, requests):
        trust_test_ca(monkeypatch, cert)
        rows = fetch_proxies(proxies=[proxy, "http://" + proxy], t=2)
        assert requests[0].startswith(b"CONNECT api.ipify.org:443 ")
        assert requests[1] == b"GET /?format=json HTTP/1.1\r\n"
        assert len(rows) == 1
        assert rows[0]["proxy"] == proxy
        assert rows[0]["type"] == "https"
        assert rows[0]["latency_ms"] > 0
    assert not list(tmp_path.iterdir())


@pytest.mark.parametrize(
    ("kwargs", "trusted"),
    [
        ({"hostname": "wrong.test"}, True),
        ({}, False),
        ({"status": 302}, True),
        ({"body": b"<html>login</html>"}, True),
        ({"body": b'{"ip":"typo"}'}, True),
        ({"body": b'{"ip":true}'}, True),
        ({"body": b'{"ip":"8.8.8.8"}' + b" " * 257}, True),
    ],
)
def test_rejects_bad_certificate_redirect_and_invalid_echo(monkeypatch, kwargs, trusted):
    with tunnel(**kwargs) as (proxy, cert, requests):
        if trusted:
            trust_test_ca(monkeypatch, cert)
        assert fetch_proxies(proxies=proxy, t=2) == []
        assert requests[0].startswith(b"CONNECT ")
        assert len(requests) == (1 if not trusted or "hostname" in kwargs else 2)


def test_stalled_connect_times_out():
    with tunnel(stall=threading.Event()) as (proxy, _, requests):
        assert fetch_proxies(proxies=[proxy], t=0.1) == []
        assert len(requests) == 1


@pytest.mark.parametrize(
    "options",
    [
        {"c": 0},
        {"c": True},
        {"c": 65},
        {"t": 0},
        {"t": -1},
        {"t": float("nan")},
        {"t": float("inf")},
        {"t": "5"},
        {"max_proxies": -1},
        {"max_proxies": False},
        {"top": 0},
        {"country": "England"},
        {"sources": "typo"},
        {"proxies": [], "sources": "geonode"},
    ],
)
def test_bad_settings_rejected_before_network(options):
    with pytest.raises(ValueError):
        fetch_proxies(**options)


def test_workers_overlap_and_respect_limit(monkeypatch):
    active = peak = 0
    lock = threading.Lock()
    barrier = threading.Barrier(2, timeout=3)

    def check(row, timeout, context):
        nonlocal active, peak
        with lock:
            active += 1
            peak = max(active, peak)
        barrier.wait()
        with lock:
            active -= 1
        return {**row, "latency_ms": int(row["port"])}

    monkeypatch.setattr(core, "_check", check)
    rows = fetch_proxies(c=2, proxies=[f"127.0.0.1:{p}" for p in range(20, 0, -1)], top=3)
    assert [r["latency_ms"] for r in rows] == [1, 2, 3]
    assert peak == 2


def test_calls_do_not_leak_settings_or_results(monkeypatch):
    barrier = threading.Barrier(2, timeout=3)

    def check(row, timeout, context):
        barrier.wait()
        return {**row, "latency_ms": timeout}

    monkeypatch.setattr(core, "_check", check)
    with ThreadPoolExecutor(2) as pool:
        a = pool.submit(fetch_proxies, c=1, t=1, proxies=["1.1.1.1:80"])
        b = pool.submit(fetch_proxies, proxies=["9.9.9.9:88"])
        assert [(r["proxy"], r["latency_ms"]) for r in a.result() + b.result()] == [
            ("1.1.1.1:80", 1),
            ("9.9.9.9:88", core.REQUEST_TIMEOUT),
        ]
    assert fetch_proxies(proxies=[]) == []


def test_csv_flags_and_empty_runs_replace_stale_data(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    def check(row, timeout, context):
        if row["port"] == "88":
            return {**row, "latency_ms": 5, "type": "https"}

    monkeypatch.setattr(core, "_check", check)
    entries = [{"ip": "1.1.1.1", "port": 80}, {"proxy": "9.9.9.9:88", "country": "DE"}]
    rows = fetch_proxies(proxies=entries, g=True, a=True)
    assert rows[0]["code"] == "DE"

    def read(kind):
        with (tmp_path / "proxy_list" / f"{kind}_proxies.csv").open() as stream:
            return list(csv.DictReader(stream))

    assert len(read("all")) == 2
    assert read("working")[0]["latency_ms"] == "5"
    fetch_proxies(proxies=[], g=True)
    assert read("working") == []
    assert len(read("all")) == 2


def test_slow_proxy_does_not_block_later_work(monkeypatch):
    last_started = threading.Event()

    def check(row, timeout, context):
        if row["port"] == "1":
            assert last_started.wait(3)
        elif row["port"] == "12":
            last_started.set()
        return None

    monkeypatch.setattr(core, "_check", check)
    assert not fetch_proxies(c=2, proxies=[f"127.0.0.1:{i}" for i in range(1, 13)])


def test_async_verified_tunnel(monkeypatch):
    with tunnel() as (proxy, cert, requests):
        trust_test_ca(monkeypatch, cert)
        rows = asyncio.run(fetch_proxies_async(proxies=proxy, t=2, top=1))
        assert len(requests) == 2 and rows[0]["proxy"] == proxy


def test_async_propagates_validation_errors():
    with pytest.raises(ValueError, match="workers"):
        asyncio.run(fetch_proxies_async(c=0))


def test_async_cancellation_keeps_loop_responsive_and_stops_new_work(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)
    started = threading.Event()
    release = threading.Event()
    checked = []

    def check(row, timeout, context):
        checked.append(row["port"])
        started.set()
        assert release.wait(3)
        return {**row, "latency_ms": 1}

    monkeypatch.setattr(core, "_check", check)

    async def cancel():
        task = asyncio.create_task(
            fetch_proxies_async(c=1, g=True, proxies=["127.0.0.1:1", "127.0.0.1:2"])
        )
        try:
            assert await asyncio.to_thread(started.wait, 3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            release.set()

    asyncio.run(cancel())
    assert checked == ["1"]
    assert not list(tmp_path.iterdir())


def test_async_concurrent_calls_keep_results_separate(monkeypatch):
    barrier = threading.Barrier(2, timeout=3)

    def check(row, timeout, context):
        barrier.wait()
        return {**row, "latency_ms": timeout}

    monkeypatch.setattr(core, "_check", check)

    async def both():
        return await asyncio.gather(
            fetch_proxies_async(proxies=["127.0.0.1:1"], t=1),
            fetch_proxies_async(proxies=["127.0.0.1:2"], t=2),
        )

    first, second = asyncio.run(both())
    assert [(row["port"], row["latency_ms"]) for row in first + second] == [("1", 1), ("2", 2)]


def test_slow_connect_bytes_cannot_extend_check_deadline():
    """Each byte arrives before the idle timeout, but the check must still end."""
    import time

    class SlowProxy(StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(2)
            while self.rfile.readline().strip():
                pass
            for byte in b"HTTP/1.1 200 Connection established\r\n\r\n":
                try:
                    self.connection.sendall(bytes([byte]))
                except OSError:
                    break
                time.sleep(0.05)

    with TCPServer(("127.0.0.1", 0), SlowProxy) as server:
        server.timeout = 3
        worker = threading.Thread(target=server.handle_request)
        worker.start()
        start = time.monotonic()
        assert fetch_proxies(proxies=[f"127.0.0.1:{server.server_address[1]}"], t=0.2) == []
        elapsed = time.monotonic() - start
        worker.join(4)
        assert elapsed < 1.0
