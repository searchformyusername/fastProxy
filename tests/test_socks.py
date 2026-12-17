"""Exercise SOCKS5 wire framing, remote DNS, TLS and service-specific checks on loopback."""

import asyncio
import json
import socket
import ssl
import threading
from contextlib import contextmanager
from socketserver import StreamRequestHandler, TCPServer
from time import monotonic

import pytest
import trustme

from fastProxy import (
    Gateway,
    NoGatewayAvailable,
    cli,
    fetch_report,
    select_gateway,
    select_gateway_async,
)
from fastProxy.candidates import candidates, normalize


class Socks(StreamRequestHandler):
    def handle(self):
        s = self.server
        self.connection.settimeout(3)

        def field():
            return self.rfile.read(self.rfile.read(1)[0])

        assert self.rfile.read(1) == b"\x05"
        s.methods.append(field())
        self.wfile.write(s.method)
        if s.method == b"\x05\x02":
            assert self.rfile.read(1) == b"\x01"
            s.credentials.append((field(), field()))
            self.wfile.write(s.auth_reply)
            if s.auth_reply != b"\x01\0":
                return
        elif s.method != b"\x05\0" or s.methods[-1] != b"\0":
            return
        assert self.rfile.read(4) == b"\x05\x01\0\x03"
        s.targets.append((field().decode("ascii"), int.from_bytes(self.rfile.read(2), "big")))
        if s.bad_reply is not None:
            self.wfile.write(s.bad_reply)
            return
        for byte in b"\x05\0\0" + s.bound + b"\0\0":
            if s.delay and s.done.wait(s.delay):
                return
            try:
                self.wfile.write(bytes([byte]))
            except OSError:
                return
        try:
            with s.ctx.wrap_socket(self.connection, server_side=True) as tls:
                with tls.makefile("rb") as stream:
                    request = [stream.readline()]
                    while line := stream.readline().strip():
                        request.append(line)
                    s.requests.append(b"\n".join(request))
                tls.sendall(
                    b"HTTP/1.1 200 OK\r\nContent-Length: %d\r\nConnection: close\r\n\r\n"
                    % len(s.body)
                    + s.body
                )
        except ssl.SSLError:
            pass


@contextmanager
def proxy(
    monkeypatch,
    *,
    method=b"\x05\0",
    auth_reply=b"\x01\0",
    bound=b"\x01" + bytes(4),
    hostname="api.ipify.org",
    body=b'{"ip":"1.1.1.1"}',
    bad_reply=None,
    delay=0,
):
    ca = trustme.CA()
    server_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ca.issue_cert(hostname).configure_cert(server_ctx)
    client_ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ca.configure_trust(client_ctx)
    with TCPServer(("127.0.0.1", 0), Socks) as server, ca.cert_pem.tempfile() as cert:
        server.cert = cert
        server.ctx, server.body, server.bound = server_ctx, body, bound
        server.method, server.auth_reply = method, auth_reply
        server.bad_reply, server.delay = bad_reply, delay
        server.credentials, server.methods, server.targets, server.requests = [], [], [], []
        server.done = threading.Event()
        server.port = server.server_address[1]
        monkeypatch.setattr(ssl, "create_default_context", lambda: client_ctx)
        thread = threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True)
        thread.start()
        try:
            yield server
        finally:
            server.done.set()
            server.shutdown()
            thread.join(4)
            assert not thread.is_alive()


def gateway(server, **kwargs):
    return Gateway("127.0.0.1", server.port, protocol="socks5", **kwargs)


@pytest.mark.parametrize("bound", [b"\x01" + bytes(4), b"\x04" + bytes(16), b"\x03\x04test"])
def test_remote_resolution_and_bound_addresses(monkeypatch, bound):
    with proxy(monkeypatch, bound=bound) as server:
        monkeypatch.setattr(
            socket, "getaddrinfo", lambda *args, **kw: pytest.fail("unexpected DNS")
        )
        route = asyncio.run(select_gateway_async(gateway(server), checks=2))
        assert route.exit_ip == "1.1.1.1"
        assert route.as_requests()["https"] == f"socks5h://127.0.0.1:{server.port}"
        assert server.targets == [("api.ipify.org", 443)] * 2
        assert server.methods == [b"\0"] * 2


def test_authenticated_socks_and_requests_interoperate(monkeypatch):
    import requests

    with proxy(monkeypatch, method=b"\x05\x02") as server:
        route = select_gateway(gateway(server, username="demo", password="p@ss:word"))
        with requests.Session() as session:
            session.trust_env = False
            result = session.get(
                "https://api.ipify.org", proxies=route.as_requests(), verify=server.cert, timeout=3
            )
        assert result.json()["ip"] == route.exit_ip
        assert server.methods[0] == b"\x02"
        assert server.credentials == [(b"demo", b"p@ss:word")] * 2
        assert server.targets == [("api.ipify.org", 443)] * 2
        assert all(b"demo" not in r and b"uthorization" not in r for r in server.requests)
        assert "demo" not in repr(route)


@pytest.mark.parametrize(
    "options,code",
    [
        ({"method": b"\x04\0"}, "invalid_response"),
        ({"method": b"\x05\xff"}, "auth_required"),
        ({"method": b"\x05\x01"}, "invalid_response"),
        ({"bad_reply": b"\x05\x02\0\x01"}, "connect_rejected"),
        ({"bad_reply": b"\x04\0\0\x01"}, "invalid_response"),
        ({"bad_reply": b"\x05\0\x01\x01"}, "invalid_response"),
        ({"bad_reply": b"\x05\0\0\x09"}, "invalid_response"),
        ({"bad_reply": b"\x05\0\0\x03\x00"}, "invalid_response"),
        ({"bad_reply": b"\x05\0\0\x04abc"}, "invalid_response"),
        ({"hostname": "another.test"}, "tls"),
        ({"body": b'{"ip":"192.168.0.2"}'}, "invalid_echo"),
    ],
)
def test_wrong_method_rejected_connection_and_malformed_frames(monkeypatch, options, code):
    with proxy(monkeypatch, **options) as server:
        with pytest.raises(NoGatewayAvailable) as exc:
            select_gateway(gateway(server))
        assert exc.value.failures == {"custom": code}


@pytest.mark.parametrize(
    "method,auth_reply,code",
    [
        (b"\x05\x00", b"", "auth_required"),
        (b"\x05\x02", b"\x01\x01", "auth_required"),
        (b"\x05\x02", b"\x05\x00", "invalid_response"),
    ],
)
def test_no_auth_downgrade(monkeypatch, method, auth_reply, code):
    with proxy(monkeypatch, method=method, auth_reply=auth_reply) as server:
        with pytest.raises(NoGatewayAvailable) as exc:
            select_gateway(gateway(server, username="x", password="secret"))
        assert exc.value.failures == {"custom": code}
        assert not server.targets and not server.requests
        if method == b"\x05\x00":
            assert not server.credentials


def test_slow_socks_frames_cannot_extend_deadline(monkeypatch):
    with proxy(monkeypatch, delay=0.1) as server:
        start = monotonic()
        with pytest.raises(NoGatewayAvailable) as error:
            select_gateway(gateway(server), timeout=0.3)
        assert error.value.failures == {"custom": "timeout"}
        assert monotonic() - start < 0.9


@pytest.mark.parametrize(
    "provider,hostname,field,key,path",
    [
        ("tor", "check.torproject.org", "IP", "IsTor", "/api/ip"),
        ("mullvad", "am.i.mullvad.net", "ip", "mullvad_exit_ip", "/json"),
    ],
)
@pytest.mark.parametrize("member", [True, False, 1, "true", None])
def test_network_membership_requires_boolean_true(
    monkeypatch, provider, hostname, field, key, path, member
):
    body = json.dumps({field: "1.1.1.1", key: member}).encode()
    with proxy(monkeypatch, hostname=hostname, body=body) as server:
        choice = gateway(server, name=provider)
        if member is True:
            route = select_gateway(choice)
            assert route.provider == provider
        else:
            with pytest.raises(NoGatewayAvailable) as error:
                select_gateway(choice)
            code = "not_" + provider if member is False else "invalid_echo"
            assert error.value.failures == {provider: code}
        assert server.targets == [(hostname, 443)]
        assert server.requests[0].startswith(f"GET {path} HTTP/1.1".encode())


def test_tor_cli(monkeypatch, capsys):
    with proxy(
        monkeypatch, hostname="check.torproject.org", body=b'{"IsTor":true,"IP":"1.1.1.1"}'
    ) as server:
        monkeypatch.setenv("TOR_SOCKS_PORT", str(server.port))
        assert cli.main(["--provider", "tor", "--format", "json"]) == 0
        assert json.loads(capsys.readouterr().out)["provider"] == "tor"


def test_explicit_socks_input_and_output(monkeypatch, tmp_path, capsys):
    with proxy(monkeypatch) as server:
        addr = f"127.0.0.1:{server.port}"
        url = "socks5h://" + addr
        src = tmp_path / "input.txt"
        src.write_text(f"socks5://{addr}\n{url}\n")
        assert cli.main(["-i", str(src)]) == 0
        assert capsys.readouterr().out == url + "\n"
        report = fetch_report(proxies=[url, url])
        assert report.checked == 1 and report.rows[0]["proxy"] == url
        assert len(server.targets) == 2
        assert len(list(candidates([url, addr], "input"))) == 2


@pytest.mark.parametrize("line", ["socks5h://8.8.8.8:1080", "socks5://8.8.8.8:1080"])
def test_socks_never_changes_public_feed_protocol(line):
    assert not normalize(line, "feed")
    assert normalize(line, "input")
    assert not normalize("socks5://http://8.8.8.8:80", "input")
    assert not normalize("socks5://user:secret@8.8.8.8:1080", "input")
    assert not normalize("socks5h://169.254.169.254:1080", "input")


def test_only_ascii_scheme_names_are_valid():
    assert not normalize("\u017focks5://8.8.8.8:1080", "input")
    assert normalize("SOCKS5H://8.8.8.8:1080", "input")["proxy"] == "socks5h://8.8.8.8:1080"


def test_protocol_selection_does_not_override_explicit_gateways():
    with pytest.raises(ValueError, match="conflicts"):
        select_gateway(Gateway("proxy.test", 80), protocol="socks5")
    with pytest.raises(SystemExit) as error:
        cli.main(["--protocol", "socks5"])
    assert error.value.code == 2


def test_provider_catalog_never_reads_secrets(monkeypatch, capsys):
    monkeypatch.setenv("FIXIE_URL", "secret")
    with pytest.raises(SystemExit) as error:
        cli.main(["--list-providers"])
    assert error.value.code == 0
    text = capsys.readouterr().out
    assert "secret" not in text
    assert "tor socks5" in " ".join(text.split())
    assert "webshare http, socks5" in " ".join(text.split())


def test_cli_auth_and_failed_fallback_are_silent_on_success(monkeypatch, capsys):
    with proxy(monkeypatch, method=b"\x05\x02") as server:
        monkeypatch.setenv("WEBSHARE_HOST", "127.0.0.1")
        monkeypatch.setenv("WEBSHARE_PORT", str(server.port))
        monkeypatch.setenv("WEBSHARE_USERNAME", "login")
        monkeypatch.setenv("WEBSHARE_PASSWORD", "private")
        with socket.socket() as unavailable:
            unavailable.bind(("127.0.0.1", 0))
            monkeypatch.setenv("FASTPROXY_HOST", "127.0.0.1")
            monkeypatch.setenv("FASTPROXY_PORT", str(unavailable.getsockname()[1]))
            monkeypatch.delenv("FASTPROXY_USERNAME", raising=False)
            monkeypatch.delenv("FASTPROXY_PASSWORD", raising=False)
            assert (
                cli.main(
                    [
                        "--provider",
                        "custom",
                        "--provider",
                        "webshare",
                        "--protocol",
                        "socks5",
                        "--format",
                        "json",
                    ]
                )
                == 0
            )
        out, err = capsys.readouterr()
        assert not err and "private" not in out and "login" not in out
        assert json.loads(out)["provider"] == "webshare"
        assert server.credentials == [(b"login", b"private")]


def test_nested_network_reply_isolated(monkeypatch):
    body = b"[" * 1800 + b"]" * 1800
    with proxy(monkeypatch, hostname="am.i.mullvad.net", body=body) as server:
        with pytest.raises(NoGatewayAvailable) as error:
            select_gateway(gateway(server, name="mullvad"))
        assert error.value.failures == {"mullvad": "invalid_echo"}


def test_proxifly_socks_end_to_end(monkeypatch, capsys):
    from fastProxy import verification
    from fastProxy.proxy_sources import manager

    with proxy(monkeypatch) as server:
        monkeypatch.setattr(manager, "_download", lambda *_: "socks5://8.8.8.8:1080\n")
        connect = verification._connect

        def loopback(host, port, end):
            assert (host, port) == ("8.8.8.8", 1080)
            return connect("127.0.0.1", server.port, end)

        monkeypatch.setattr(verification, "_connect", loopback)
        assert cli.main(["--source", "proxifly-socks5", "--checks", "2"]) == 0
        assert capsys.readouterr().out == "socks5h://8.8.8.8:1080\n"
        assert server.targets == [("api.ipify.org", 443)] * 2
