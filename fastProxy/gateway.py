"""Explicit HTTP gateways, separate from public feed input and output."""

from __future__ import annotations

import os
import re
from base64 import b64encode
from ipaddress import ip_address
from urllib.parse import quote

# None means the user supplies the host and port, e.g. from a provider dashboard.
PROVIDERS = {
    "proxyfield": ("gate.proxyfield.io", 7000),
    "oxylabs": ("pr.oxylabs.io", 7777),
    "iproyal": ("geo.iproyal.com", 12321),
    "webshare": None,
    "custom": None,
}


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
    """A trusted HTTP endpoint with optional raw Basic credentials."""

    __slots__ = ("_credentials", "_host", "_name", "_port")

    def __init__(
        self,
        host: str,
        port: int,
        *,
        username: str | None = None,
        password: str | None = None,
        name: str = "custom",
    ):
        if not isinstance(name, str) or not re.fullmatch(r"[A-Za-z][A-Za-z0-9_.-]{0,63}", name):
            raise ValueError("gateway name must be a short identifier starting with a letter")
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
                if any(ord(char) > 255 for char in value):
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

    def __repr__(self) -> str:
        return f"Gateway(name={self.name!r})"

    @classmethod
    def from_env(cls, name: str) -> Gateway:
        """Read only the named provider's environment variables, without networking."""
        if not isinstance(name, str) or name not in PROVIDERS:
            raise ValueError("unknown gateway provider")
        prefix = "FASTPROXY" if name == "custom" else name.upper()
        endpoint = PROVIDERS[name]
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
        return cls(*endpoint, username=username, password=password, name=name)

    def authorization(self) -> bytes:
        """Return the Proxy-Authorization value for CONNECT only."""
        if not self._credentials:
            return b""
        return b"Basic " + b64encode(":".join(self._credentials).encode("latin-1"))

    def as_requests(self) -> dict[str, str]:
        """Return a Requests proxies mapping. It contains credentials, so keep it private."""
        host = f"[{self.host}]" if ":" in self.host else self.host
        auth = ""
        if self._credentials:
            auth = ":".join(quote(value, safe="") for value in self._credentials) + "@"
        url = f"http://{auth}{host}:{self.port}"
        return {"http": url, "https": url}
