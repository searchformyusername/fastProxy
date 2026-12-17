"""Verify explicit routes in priority order before a caller sends application traffic."""

from __future__ import annotations

import ssl
from dataclasses import dataclass
from threading import Event

from .defaults import REQUEST_TIMEOUT
from .gateway import Gateway
from .verification import CheckFailed, validate_options, verify


class NoGatewayAvailable(Exception):
    """Every configured route failed. failures maps provider names to safe codes."""

    def __init__(self, failures):
        self.failures = failures
        super().__init__("no_gateway_available")


@dataclass(frozen=True)
class Route:
    """The first verified gateway, its last observed exit IP and mean probe latency."""

    gateway: Gateway
    exit_ip: str
    latency_ms: float

    @property
    def provider(self) -> str:
        return self.gateway.name

    def as_requests(self) -> dict[str, str]:
        """Return a credential-bearing Requests mapping. Never log this value."""
        return self.gateway.as_requests()


def select_gateway(
    *gateways: str | Gateway, timeout=REQUEST_TIMEOUT, checks=1, protocol=None
) -> Route:
    """Choose the first verified preset or Gateway. Never fall back to public feeds."""
    return _select(Event(), gateways, timeout, checks, protocol)


async def select_gateway_async(
    *gateways: str | Gateway, timeout=REQUEST_TIMEOUT, checks=1, protocol=None
) -> Route:
    """Run selection off the event loop. Cancellation stops subsequent connections."""
    import asyncio

    stop = Event()
    try:
        return await asyncio.to_thread(_select, stop, gateways, timeout, checks, protocol)
    except asyncio.CancelledError:
        stop.set()
        raise


def _select(stop, gateways, timeout, checks, protocol):
    validate_options(timeout, checks)
    choices = [
        Gateway.from_env(g, protocol=protocol) if isinstance(g, str) else g for g in gateways
    ]
    if not choices or not all(isinstance(g, Gateway) for g in choices):
        raise ValueError("provide at least one gateway or provider name")
    if protocol is not None and any(g.protocol != protocol for g in choices):
        raise ValueError("protocol conflicts with the supplied gateway")
    if len({g.name for g in choices}) != len(choices):
        raise ValueError("gateway names must be unique")

    context = ssl.create_default_context()
    failures = {}
    for gateway in choices:
        elapsed = 0.0
        try:
            for _ in range(checks):
                if stop.is_set():
                    return
                exit_ip, ms = verify(gateway.host, gateway.port, timeout, context, gateway)
                elapsed += ms
        except CheckFailed as exc:
            failures[gateway.name] = str(exc)
            continue
        return Route(gateway, exit_ip, round(elapsed / checks, 2))
    raise NoGatewayAvailable(failures)
