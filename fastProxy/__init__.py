"""Discover HTTP proxies or select a verified route from trusted gateways."""

import logging

from .fastProxy import ProxyReport, fetch_proxies, fetch_proxies_async, fetch_report, printer
from .gateway import Gateway
from .proxy_sources import ProxySourceManager
from .routing import NoGatewayAvailable, Route, select_gateway, select_gateway_async

__version__ = "2.1.0"
logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())
__all__ = [
    "Gateway",
    "NoGatewayAvailable",
    "ProxyReport",
    "ProxySourceManager",
    "Route",
    "fetch_proxies",
    "fetch_proxies_async",
    "fetch_report",
    "logger",
    "printer",
    "select_gateway",
    "select_gateway_async",
]
