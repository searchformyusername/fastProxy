"""Explicit HTTP and SOCKS5 gateways, separate from public feed input and output."""

from __future__ import annotations

import os
import re
from base64 import b64encode
from ipaddress import ip_address
from urllib.parse import quote, unquote, urlsplit

# Each provider's first protocol is its default. None means a supplied endpoint.
PROVIDERS = {
    "tor": {"socks5": ("127.0.0.1", 9050)},
    "mullvad": {"socks5": ("10.64.0.1", 1080)},
    "proxyfield": {"http": ("gate.proxyfield.io", 7000), "socks5": ("gate.proxyfield.io", 7000)},
    "oxylabs": {"http": ("pr.oxylabs.io", 7777), "socks5": ("pr.oxylabs.io", 7777)},
    "iproyal": {"http": ("geo.iproyal.com", 12321), "socks5": ("geo.iproyal.com", 32325)},
    "webshare": {"http": None, "socks5": None},
    "decodo": {"http": ("gate.decodo.com", 7000), "socks5": ("gate.decodo.com", 7000)},
    "rayobyte": {
        "http": ("us-east.gw.rayobyte.com", 8000),
        "socks5": ("us-east.gw.rayobyte.com", 1080),
    },
    "fixie": {"http": None},
    "quotaguard": {"http": None},
    "custom": {"http": None, "socks5": None},
}
_URL_SETTINGS = {"fixie": "FIXIE_URL", "quotaguard": "QUOTAGUARDSTATIC_URL"}


def _from_http_url(setting):
    value = os.getenv(setting, "")
    # Validate before urlsplit can discard controls. Never echo the value on failure.
    try:
        if not value.isprintable() or any(c.isspace() for c in value):
            raise ValueError
        parsed = urlsplit(value)
        if (
            parsed.scheme != "http"
            or parsed.path not in ("", "/")
            or "?" in value
            or "#" in value
            or parsed.netloc.count("@") != 1
            or not parsed.username
            or not parsed.password
            or not parsed.port
            or re.search(r"%(?![a-fA-F0-9]{2})", value)
        ):
            raise ValueError
        return (
            parsed.hostname,
            parsed.port,
            unquote(parsed.username, errors="strict"),
            unquote(parsed.password, errors="strict"),
        )
    except ValueError:
        raise ValueError(f"set {setting} to the authenticated HTTP URL from your account") from None


def _valid_host(host: str) -> bool:
    if not isinstance(host, str) or len(host) > 253 or "%" in host:
        return False
    if ":" in host or re.fullmatch(r"[0-9.]+", host):
        try:
            ip_address(host)
        except ValueError:
            return False
        return True
    label = r"[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?"
    return all(re.fullmatch(label, part) for part in host.split("."))


class Gateway:
    """A trusted HTTP or SOCKS5 endpoint with optional raw credentials."""

    __slots__ = ("_credentials", "_host", "_name", "_port", "_protocol")

    def __init__(
        self,
        host: str,
        port: int,
        *,
        username: str | None = None,
        password: str | None = None,
        name: str = "custom",
        protocol: str = "http",
    ):
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", name):
            raise ValueError("gateway name must be a short identifier starting with a letter")
        if protocol not in ("http", "socks5"):
            raise ValueError("protocol must be http or socks5")
        if name in ("tor", "mullvad") and protocol != "socks5":
            raise ValueError("tor and mullvad require socks5")
        self._protocol = protocol
        if not _valid_host(host):
            raise ValueError("gateway host must be a bare hostname or IP address")
        if type(port) is not int or not 1 <= port <= 65535:
            raise ValueError("gateway port must be an integer from 1 to 65535")
        self._name, self._host, self._port = name, host, port
        self._credentials = None
        if username is not None or password is not None:
            for value in (username, password):
                if not isinstance(value, str) or not value or not value.isprintable():
                    raise ValueError("gateway requires both a printable username and password")
                # Match the Basic auth encoding used by Requests.
                if protocol == "socks5" and len(value.encode("utf-8")) > 255:
                    raise ValueError("SOCKS5 credentials are limited to 255 bytes per field")
                if protocol == "http" and any(ord(char) > 255 for char in value):
                    raise ValueError("gateway credentials must use Latin-1 characters")
            if ":" in username:
                raise ValueError("gateway username cannot contain a colon")
            self._credentials = username, password

    @property
    def name(self) -> str:
        return self._name

    @property
    def host(self) -> str:
        return self._host

    @property
    def port(self) -> int:
        return self._port

    @property
    def protocol(self) -> str:
        return self._protocol

    def __repr__(self) -> str:
        return f"Gateway(name={self.name!r})"

    @classmethod
    def from_env(cls, name: str, *, protocol: str | None = None) -> Gateway:
        """Read only the named provider's settings. No connections are opened."""
        if not isinstance(name, str) or name not in PROVIDERS:
            raise ValueError("unknown gateway provider")
        options = PROVIDERS[name]
        if protocol is None:
            protocol = next(iter(options))
        if not isinstance(protocol, str) or protocol not in options:
            raise ValueError(f"{name} supports " + ", ".join(options))
        endpoint = options[protocol]
        if name in _URL_SETTINGS:
            host, port, user, password = _from_http_url(_URL_SETTINGS[name])
            return cls(host, port, name=name, username=user, password=password)
        if name == "tor":
            port = os.getenv("TOR_SOCKS_PORT", str(endpoint[1]))
            if not re.fullmatch("[0-9]{1,5}", port):
                raise ValueError("set TOR_SOCKS_PORT to a port number")
            return cls(endpoint[0], int(port), name=name, protocol=protocol)
        if name == "mullvad":
            return cls(*endpoint, name=name, protocol=protocol)

        prefix = "FASTPROXY" if name == "custom" else name.upper()
        if endpoint is None:
            host = os.getenv(f"{prefix}_HOST")
            port = os.getenv(f"{prefix}_PORT", "")
            if not host or not re.fullmatch("[0-9]{1,5}", port):
                raise ValueError(f"set {prefix}_HOST and {prefix}_PORT")
            endpoint = host, int(port)
        username = os.getenv(f"{prefix}_USERNAME")
        password = os.getenv(f"{prefix}_PASSWORD")
        if name != "custom" or username is not None or password is not None:
            if not username or not password:
                raise ValueError(f"set {prefix}_USERNAME and {prefix}_PASSWORD")
        return cls(*endpoint, username=username, password=password, name=name, protocol=protocol)

    def _socks_auth(self) -> bytes:
        """RFC 1929 username/password subnegotiation, sent only after method selection."""
        if not self._credentials:
            return b""
        fields = (part.encode("utf-8") for part in self._credentials)
        return b"\x01" + b"".join(bytes([len(field)]) + field for field in fields)

    def authorization(self) -> bytes:
        """Return the Proxy-Authorization value for CONNECT only."""
        if self.protocol != "http" or not self._credentials:
            return b""
        return b"Basic " + b64encode(":".join(self._credentials).encode("latin-1"))

    def as_requests(self) -> dict[str, str]:
        """Return a Requests proxies mapping. It contains credentials, so keep it private."""
        host = f"[{self.host}]" if ":" in self.host else self.host
        auth = ""
        if self._credentials:
            auth = ":".join(quote(value, safe="") for value in self._credentials) + "@"
        scheme = "socks5h" if self.protocol == "socks5" else "http"
        url = f"{scheme}://{auth}{host}:{self.port}"
        return {"http": url, "https": url}
