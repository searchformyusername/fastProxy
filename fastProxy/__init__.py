"""Discover HTTP and SOCKS5 proxies or verify trusted HTTP, SOCKS5 and Tor routes."""

from importlib import import_module as _import_module

__version__ = "2.4.0"
_EXPORTS = {
    "Gateway": ".gateway",
    "NoGatewayAvailable": ".routing",
    "ProxyReport": ".fastProxy",
    "ProxySourceManager": ".proxy_sources",
    "Route": ".routing",
    "fetch_proxies": ".fastProxy",
    "fetch_proxies_async": ".fastProxy",
    "fetch_report": ".fastProxy",
    "logger": ".fastProxy",
    "printer": ".fastProxy",
    "select_gateway": ".routing",
    "select_gateway_async": ".routing",
}
# Preserve module attributes previously created by eager imports.
_SUBMODULES = {
    "fastProxy",
    "gateway",
    "routing",
    "candidates",
    "output",
    "proxy_sources",
    "transport",
    "verification",
}
__all__ = list(_EXPORTS)


def __getattr__(name):
    """Load the original public object on demand without wrapping its signature."""
    if name in _SUBMODULES:
        return _import_module(f".{name}", __name__)
    if name not in _EXPORTS:
        raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
    value = getattr(_import_module(_EXPORTS[name], __name__), name)
    globals()[name] = value
    return value


def __dir__():
    return sorted(set(globals()) | set(__all__) | _SUBMODULES)
