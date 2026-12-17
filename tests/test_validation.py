"""Exercise actual CONNECT, TLS, echo validation and worker limits on loopback."""

import asyncio
import csv
import json
import ssl
import threading
from concurrent.futures import ThreadPoolExecutor
from contextlib import contextmanager
from itertools import takewhile
from socketserver import StreamRequestHandler, TCPServer

import pytest
import trustme

from fastProxy import (
    Gateway,
    NoGatewayAvailable,
    cli,
    fetch_proxies,
    fetch_proxies_async,
    fetch_report,
    select_gateway,
    select_gateway_async,
)
from fastProxy import fastProxy as core


class Tunnel(StreamRequestHandler):
    def handle(self):
        self.connection.settimeout(2)
        self.server.requests.append(self.rfile.readline())
        self.server.headers.append(list(takewhile(bytes.strip, iter(self.rfile.readline, b""))))
        if self.server.connect_status != 200:
            self.wfile.write(b"HTTP/1.1 %d Denied\r\n\r\n" % self.server.connect_status)
            return
        if self.server.stall:
            self.server.stall.wait(2)
            return
        self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
        try:
            with self.server.context.wrap_socket(self.connection, server_side=True) as tls:
                with tls.makefile("rb") as stream:
                    self.server.requests.append(stream.readline())
                    self.server.headers.append(
                        list(takewhile(bytes.strip, iter(stream.readline, b"")))
                    )
                tls.sendall(
                    b"HTTP/1.1 %d OK\r\nConnection: close\r\nContent-Length: %d\r\n\r\n"
                    % (self.server.status, len(self.server.body) + self.server.extra_length)
                    + self.server.body
                )
        except ssl.SSLError:
            # The client intentionally rejects invalid certificates.
            pass


@contextmanager
def tunnel(
    body=b'{"ip":"1.1.1.1"}',
    hostname="api.ipify.org",
    status=200,
    stall=None,
    connect_status=200,
    headers=None,
    extra_length=0,
    attempts=1,
):
    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ca = trustme.CA()
    ca.issue_cert(hostname).configure_cert(context)
    with TCPServer(("127.0.0.1", 0), Tunnel) as server, ca.cert_pem.tempfile() as cert:
        server.context, server.requests = context, []
        server.status, server.body, server.stall = status, body, stall
        server.headers = [] if headers is None else headers
        server.connect_status = connect_status
        server.extra_length = extra_length
        server.timeout = 3

        def serve():
            for _ in range(attempts):
                server.handle_request()

        thread = threading.Thread(target=serve)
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


@pytest.mark.parametrize(
    "kwargs,code",
    [
        ({"extra_length": 7}, "invalid_echo"),
        ({"body": b'{"ip":"9.9.9.9","ip":"1.1.1.1"}'}, "invalid_echo"),
        ({"body": b'{"ip":"192.168.1.1"}'}, "invalid_echo"),
        ({"body": b'{"ip":"224.0.0.2"}'}, "invalid_echo"),
        ({"body": b'{"ip":"::ffff:127.0.0.1"}'}, "invalid_echo"),
        ({"body": b'{"ip":"2606:4700:4700::1111%en0"}'}, "invalid_echo"),
        ({"body": b'{"ip":"127.0.0.1"}'}, "invalid_echo"),
        ({"body": b'{"ip":"169.254.1.1"}'}, "invalid_echo"),
        ({"body": b'{"ip":"100.64.0.1"}'}, "invalid_echo"),
        ({"body": b'{"ip":"::"}'}, "invalid_echo"),
        ({"body": b'{"ip":"fec0::1"}'}, "invalid_echo"),
        ({"hostname": "another.test"}, "tls"),
        ({"connect_status": 407}, "auth_required"),
        ({"connect_status": 403}, "connect_rejected"),
        ({"status": 429}, "echo_status"),
    ],
)
def test_stable_failure_codes(monkeypatch, kwargs, code):
    with tunnel(**kwargs) as (proxy, cert, _):
        trust_test_ca(monkeypatch, cert)
        report = fetch_report(proxies=proxy)
    assert report.rows == [] and report.checked == 1
    assert report.failures == {code: 1}
    assert report.error == "no_verified_proxies"


def local_gateway(proxy, name="local"):
    return Gateway(
        "127.0.0.1", int(proxy.split(":")[1]), name=name, username="alice", password="p@ss:word"
    )


def test_gateway_sends_auth_only_on_connect_and_never_continues_on_success(monkeypatch):
    headers = []
    with (
        tunnel(connect_status=407) as (bad, _, bad_requests),
        tunnel(attempts=2, headers=headers, body=b'{"ip":"2606:4700:4700::1111"}') as (
            good,
            cert,
            requests,
        ),
    ):
        trust_test_ca(monkeypatch, cert)
        selected = local_gateway(good)
        route = select_gateway(
            local_gateway(bad, "bad"), selected, Gateway("unused.test", 80), checks=2
        )
        assert route.provider == "local" and route.latency_ms > 0
        assert route.exit_ip == "2606:4700:4700::1111"
        assert route.as_requests()["https"] == f"http://alice:p%40ss%3Aword@{good}"
        assert "alice" not in repr(route) and "word" not in repr(route)
        assert len(requests) == 4 and len(bad_requests) == 1
        for connect, get in zip(headers[::2], headers[1::2]):
            assert connect.count(b"Proxy-Authorization: " + selected.authorization() + b"\r\n") == 1
            assert b"uthorization" not in b"".join(get)


def test_async_gateway_no_credentials(monkeypatch):
    headers = []
    with tunnel(headers=headers) as (proxy, cert, _):
        trust_test_ca(monkeypatch, cert)
        gateway = Gateway("127.0.0.1", int(proxy.split(":")[1]))
        result = asyncio.run(select_gateway_async(gateway))
        assert result.gateway == gateway
        assert b"uthorization" not in b"".join(headers[0])


def test_no_direct_fallback_when_every_gateway_fails(monkeypatch):
    with tunnel(connect_status=407) as (bad, _, _), tunnel(stall=threading.Event()) as (slow, _, _):
        with pytest.raises(NoGatewayAvailable) as error:
            select_gateway(local_gateway(bad, "first"), local_gateway(slow, "last"), timeout=0.25)
    assert str(error.value) == "no_gateway_available"
    assert error.value.failures == {"first": "auth_required", "last": "timeout"}


@pytest.mark.parametrize("status", [200, 407])
@pytest.mark.parametrize("fmt", ["text", "json"])
def test_gateway_cli_never_prints_credentials(monkeypatch, capsys, fmt, status):
    with tunnel(connect_status=status) as (proxy, cert, _):
        trust_test_ca(monkeypatch, cert)
        monkeypatch.setenv("FASTPROXY_HOST", "127.0.0.1")
        monkeypatch.setenv("FASTPROXY_PORT", proxy.split(":")[1])
        monkeypatch.setenv("FASTPROXY_USERNAME", "alice")
        monkeypatch.setenv("FASTPROXY_PASSWORD", "p@ss:word")
        result = cli.main(["--provider", "custom", "--format", fmt])
    out, err = capsys.readouterr()
    assert result == int(status != 200)
    assert all(value not in out + err for value in ("alice", "word", "Basic", proxy))
    if status == 200:
        assert not err and "custom" in out and "1.1.1.1" in out
        if fmt == "json":
            assert set(json.loads(out)) == {"provider", "exit_ip", "latency_ms"}
    elif fmt == "json":
        assert json.loads(out) == {
            "error": "no_gateway_available",
            "failures": {"custom": "auth_required"},
        }
    else:
        assert not out and "custom=auth_required" in err


@pytest.mark.parametrize("checks", [0, 4, True, "2"])
def test_checks_rejected_before_connecting(checks):
    with pytest.raises(ValueError, match="checks"):
        select_gateway("custom", checks=checks)
    with pytest.raises(ValueError, match="checks"):
        fetch_proxies(checks=checks)


@pytest.mark.parametrize("routes", [(), (None,), (Gateway("localhost", 123),) * 2])
def test_invalid_routes(routes):
    with pytest.raises(ValueError):
        select_gateway(*routes)


def test_repeated_public_checks(monkeypatch):
    with tunnel(attempts=2) as (proxy, cert, requests):
        trust_test_ca(monkeypatch, cert)
        report = fetch_report(proxies=[proxy], checks=2)
    assert len(requests) == 4
    assert report.rows[0]["proxy"] == proxy and report.error is None


def test_flaky_candidate_fails_confirmation(monkeypatch):
    from fastProxy.verification import CheckFailed

    calls = []

    def verify(host, port, *args):
        calls.append(port)
        if port == 81 and calls.count(port) > 1:
            raise CheckFailed("network")
        return "1.1.1.1", calls.count(port)

    monkeypatch.setattr(core, "verify", verify)
    report = fetch_report(proxies=["127.0.0.1:80", "127.0.0.1:81"], checks=3, c=1)
    assert calls == [80, 80, 80, 81, 81]
    assert report.error is None and report.failures == {"network": 1}
    assert len(report.rows) == 1 and report.rows[0]["latency_ms"] == 2


def test_shared_connect_budget_across_many_addresses(monkeypatch):
    from unittest.mock import MagicMock

    from fastProxy import verification

    addresses = [(2, 1, 6, "", ("127.0.0.1", 9999))] * 3
    sock = MagicMock()
    sock.connect.side_effect = ConnectionRefusedError
    clock = iter([1.0, 1.5, 2.0])
    monkeypatch.setattr(verification, "perf_counter", lambda: next(clock))
    monkeypatch.setattr(verification.socket, "getaddrinfo", lambda *a, **kw: addresses)
    monkeypatch.setattr(verification.socket, "socket", lambda *a: sock)
    with pytest.raises(TimeoutError):
        verification._connect("proxy.test", 9999, 2.0)
    assert [call.args[0] for call in sock.settimeout.call_args_list] == [1.0, 0.5]
    assert sock.close.call_count == 2


@pytest.mark.parametrize("error,code", [(OSError, "network"), (ValueError, "invalid_response")])
def test_no_raw_exceptions_in_report(monkeypatch, error, code):
    from fastProxy import verification

    def fail(*args):
        raise error("private upstream details")

    monkeypatch.setattr(verification, "_connect", fail)
    report = fetch_report(proxies=["127.0.0.1:80"])
    assert report.failures == {code: 1}
    assert "private" not in repr(report)


def test_async_cancel_stops_followup_gateway_probes(monkeypatch):
    from fastProxy import routing

    started = threading.Event()
    release = threading.Event()
    attempts = []

    def verify(host, *args):
        attempts.append(host)
        started.set()
        assert release.wait(3)
        raise routing.CheckFailed("network")

    monkeypatch.setattr(routing, "verify", verify)

    async def cancel():
        task = asyncio.create_task(
            select_gateway_async(Gateway("one.test", 80), Gateway("two.test", 81, name="backup"))
        )
        try:
            assert await asyncio.to_thread(started.wait, 3)
            task.cancel()
            with pytest.raises(asyncio.CancelledError):
                await task
        finally:
            release.set()

    asyncio.run(cancel())
    assert attempts == ["one.test"]


def test_numeric_connections_skip_name_resolution(monkeypatch):
    from fastProxy import verification

    with tunnel() as (proxy, cert, _):
        trust_test_ca(monkeypatch, cert)
        monkeypatch.setattr(
            verification.socket, "getaddrinfo", lambda *a, **kw: pytest.fail("resolver called")
        )
        assert fetch_proxies(proxies=proxy)[0]["proxy"] == proxy


@pytest.mark.parametrize("phase", ["handshake", "headers", "body"])
def test_deadline_spans_tls_and_streamed_response(monkeypatch, phase):
    import time

    context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ca = trustme.CA()
    ca.issue_cert("api.ipify.org").configure_cert(context)
    started = threading.Event()
    done = threading.Event()

    class SlowOrigin(StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(2)
            while self.rfile.readline().strip():
                pass
            self.wfile.write(b"HTTP/1.1 200 OK\r\n\r\n")
            if phase == "handshake":
                started.set()
                done.wait(2)
                return
            with context.wrap_socket(self.connection, server_side=True) as tls:
                with tls.makefile("rb") as stream:
                    while stream.readline().strip():
                        pass
                headers = b"HTTP/1.1 200 OK\r\nContent-Length: 16\r\n\r\n"
                body = b'{"ip":"1.1.1.1"}'
                if phase == "body":
                    tls.sendall(headers)
                started.set()
                for byte in body if phase == "body" else headers + body:
                    if done.wait(0.08):
                        return
                    try:
                        tls.sendall(bytes([byte]))
                    except OSError:
                        return

    with TCPServer(("127.0.0.1", 0), SlowOrigin) as server, ca.cert_pem.tempfile() as pem:
        trust_test_ca(monkeypatch, pem)
        server.timeout = 3
        thread = threading.Thread(target=server.handle_request)
        thread.start()
        try:
            start = time.monotonic()
            report = fetch_report(proxies=f"127.0.0.1:{server.server_address[1]}", t=0.35)
            assert time.monotonic() - start < 1.1
            assert started.is_set() and report.failures == {"timeout": 1}
        finally:
            done.set()
            thread.join(4)
            assert not thread.is_alive()


def test_connect_response_has_a_total_size_limit():
    class LargeHeaders(StreamRequestHandler):
        def handle(self):
            while self.rfile.readline().strip():
                pass
            large_header = b"X-Info: " + b"a" * 1024 + b"\r\n"
            self.wfile.write(b"HTTP/1.1 407 Denied\r\n" + large_header * 70 + b"\r\n")

    with TCPServer(("127.0.0.1", 0), LargeHeaders) as server:
        server.timeout = 3
        thread = threading.Thread(target=server.handle_request)
        thread.start()
        report = fetch_report(proxies=f"127.0.0.1:{server.server_address[1]}")
        thread.join(4)
        assert report.failures == {"invalid_response": 1}


def test_top_keeps_global_rank_and_counts_failures(monkeypatch):
    from fastProxy.verification import CheckFailed

    def check(row, timeout, context):
        port = int(row["port"])
        if port % 3 == 0:
            raise CheckFailed("network")
        return {**row, "latency_ms": port % 5}

    monkeypatch.setattr(core, "_check", check)
    addresses = [f"127.0.0.1:{i}" for i in range(250, 0, -1)]
    full = fetch_report(proxies=addresses, c=1)
    limited = fetch_report(proxies=addresses, top=7, c=4)
    assert limited.rows == full.rows[:7]
    assert full.checked == limited.checked == 250
    assert full.failures == limited.failures == {"network": 83}


def test_worker_error_stops_followup_checks(monkeypatch):
    def broken(*args):
        raise RuntimeError("unexpected worker failure")

    monkeypatch.setattr(core, "_check", broken)
    with pytest.raises(RuntimeError, match="unexpected worker failure"):
        fetch_report(proxies=["127.0.0.1:81", "127.0.0.1:82"], c=2)
