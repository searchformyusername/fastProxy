"""Authenticated tunnel setup and TLS-verified exit checks."""

from __future__ import annotations

import json
import socket
import ssl
from http.client import HTTPException, HTTPResponse
from io import BufferedReader, RawIOBase
from ipaddress import ip_address
from time import perf_counter

from .transport import read_bounded

CHECK_HOST = "api.ipify.org"
CONNECT = f"CONNECT {CHECK_HOST}:443 HTTP/1.1\r\nHost: {CHECK_HOST}:443\r\n".encode()
# Host, path, IP field, network membership field, maximum body size.
_DEFAULT_CHECK = (CHECK_HOST, "/?format=json", "ip", None, 256)
_NETWORK_CHECKS = {
    "tor": ("check.torproject.org", "/api/ip", "IP", "IsTor", 1024),
    "mullvad": ("am.i.mullvad.net", "/json", "ip", "mullvad_exit_ip", 4096),
}


class CheckFailed(ValueError):
    """The only argument is a stable code, never an upstream error or credential."""


def validate_options(timeout, checks):
    if type(timeout) not in (int, float) or not 0 < timeout <= 300:
        raise ValueError("timeout must be between 0 (exclusive) and 300 seconds")
    if type(checks) is not int or not 1 <= checks <= 3:
        raise ValueError("checks must be an integer from 1 to 3")


def _unique_keys(pairs):
    fields = dict(pairs)
    if len(fields) != len(pairs):
        raise ValueError("duplicate JSON field")
    return fields


def _exit_ip(response, field, membership, limit):
    try:
        body = read_bounded(response, limit)
        echo = json.loads(body.decode("utf-8"), object_pairs_hook=_unique_keys)
        value = echo.get(field) if isinstance(echo, dict) else None
        if not isinstance(value, str) or "%" in value:
            raise ValueError
        ip = ip_address(value)
        ip = getattr(ip, "ipv4_mapped", None) or ip
        if (
            not ip.is_global
            or ip.is_multicast
            or ip.is_reserved
            or ip.is_link_local
            or getattr(ip, "is_site_local", False)
        ):
            raise ValueError
    except (ValueError, RecursionError):
        raise CheckFailed("invalid_echo") from None
    if membership and echo.get(membership) is not True:
        if echo.get(membership) is False:
            raise CheckFailed("not_tor" if membership == "IsTor" else "not_mullvad")
        raise CheckFailed("invalid_echo")
    return str(ip)


def _remaining(end):
    remaining = end - perf_counter()
    if remaining <= 0:
        raise TimeoutError
    return remaining


class _DeadlineReader(RawIOBase):
    """Give HTTPResponse a buffered stream whose raw reads share a time budget."""

    def __init__(self, sock, end):
        self.sock = sock
        self.end = end
        # Cap cumulative headers, informational responses and chunk framing too.
        self.budget = 64 * 1024

    def makefile(self, mode):
        # CONNECT headers and short JSON checks rarely need a larger read.
        return BufferedReader(self, buffer_size=4096)

    def readable(self):
        return True

    def readinto(self, buffer):
        self.sock.settimeout(_remaining(self.end))
        received = self.sock.recv_into(buffer)
        self.budget -= received
        if self.budget < 0:
            raise HTTPException("response exceeds 64 KiB")
        return received


def _http_connect(sock, authorization, end):
    header = b"Proxy-Authorization: " + authorization + b"\r\n" if authorization else b""
    sock.settimeout(_remaining(end))
    sock.sendall(CONNECT + header + b"\r\n")
    with HTTPResponse(_DeadlineReader(sock, end), method="CONNECT") as tunnel:
        tunnel.begin()
        if tunnel.status == 407:
            raise CheckFailed("auth_required")
        if tunnel.status != 200 or tunnel.headers.defects:
            raise CheckFailed("connect_rejected")


def _socks_connect(sock, host, auth, end):
    """RFC 1928 CONNECT with remote DNS and optional RFC 1929 authentication."""

    def send(data):
        sock.settimeout(_remaining(end))
        sock.sendall(data)

    def read(size):
        parts = bytearray()
        while len(parts) < size:
            sock.settimeout(_remaining(end))
            chunk = sock.recv(size - len(parts))
            if not chunk:
                raise CheckFailed("invalid_response")
            parts.extend(chunk)
        return bytes(parts)

    # Offer exactly one method so the gateway cannot downgrade authentication.
    method = 2 if auth else 0
    send(bytes((5, 1, method)))
    version, selected = read(2)
    if version != 5:
        raise CheckFailed("invalid_response")
    if selected != method:
        raise CheckFailed("auth_required" if selected in (0, 2, 255) else "invalid_response")
    if auth:
        send(auth)
        version, status = read(2)
        if version != 1:
            raise CheckFailed("invalid_response")
        if status:
            raise CheckFailed("auth_required")

    domain = host.encode("ascii")
    send(bytes((5, 1, 0, 3, len(domain))) + domain + (443).to_bytes(2, "big"))
    version, status, reserved, kind = read(4)
    if version != 5 or reserved != 0:
        raise CheckFailed("invalid_response")
    if status:
        raise CheckFailed("connect_rejected")
    # Consume exactly BND.ADDR and BND.PORT before the TLS handshake.
    length = read(1)[0] if kind == 3 else {1: 4, 4: 16}.get(kind)
    if not length:
        raise CheckFailed("invalid_response")
    read(length + 2)


def _probe(sock, context, gateway, protocol, end):
    name = gateway.name if gateway else None
    host, path, field, membership, limit = _NETWORK_CHECKS.get(name, _DEFAULT_CHECK)
    if protocol == "socks5":
        _socks_connect(sock, host, gateway._socks_auth() if gateway else b"", end)
    else:
        _http_connect(sock, gateway.authorization() if gateway else b"", end)
    sock.settimeout(_remaining(end))
    with context.wrap_socket(sock, server_hostname=host) as tls:
        pending = f"GET {path} HTTP/1.1\r\nHost: {host}\r\nConnection: close\r\n\r\n".encode()
        while pending:
            tls.settimeout(_remaining(end))
            sent = tls.send(pending)
            if not sent:
                raise ConnectionError
            pending = pending[sent:]
        with HTTPResponse(_DeadlineReader(tls, end)) as response:
            response.begin()
            if response.status != 200:
                raise CheckFailed("echo_status")
            return _exit_ip(response, field, membership, limit)


def _addresses(host, port):
    # Numeric addresses from discovery need no resolver or IDNA processing.
    try:
        socket.inet_pton(socket.AF_INET, host)
    except OSError:
        return socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    return ((socket.AF_INET, socket.SOCK_STREAM, 0, "", (host, port)),)


def _connect(host, port, end):
    # A hostname can resolve to several addresses. Share one budget across them.
    last_error = OSError("no addresses")
    for family, kind, proto, _, address in _addresses(host, port):
        remaining = _remaining(end)
        try:
            sock = socket.socket(family, kind, proto)
            try:
                sock.settimeout(remaining)
                sock.connect(address)
                return sock
            except BaseException:
                sock.close()
                raise
        except OSError as exc:
            last_error = exc
    raise last_error


def verify(host, port, timeout, context, gateway=None, *, protocol="http"):
    """Verify a fresh connection. Only the gateway receives proxy credentials."""
    if gateway is not None:
        protocol = gateway.protocol
    start = perf_counter()
    end = start + timeout
    try:
        with _connect(host, port, end) as sock:
            exit_ip = _probe(sock, context, gateway, protocol, end)
            _remaining(end)
    except CheckFailed:
        raise
    except (TimeoutError, socket.timeout):
        raise CheckFailed("timeout") from None
    except ssl.SSLError:
        raise CheckFailed("tls") from None
    except (HTTPException, ValueError):
        raise CheckFailed("invalid_response") from None
    except OSError:
        raise CheckFailed("network") from None
    return exit_ip, round((perf_counter() - start) * 1000, 2)
