"""Discover and verify HTTP proxies with HTTPS CONNECT support."""

import logging

from .fastProxy import fetch_proxies, fetch_proxies_async, printer
from .proxy_sources import ProxySourceManager

__version__ = "2.0.0"
logger = logging.getLogger(__name__)
logger.addHandler(logging.NullHandler())
__all__ = ["ProxySourceManager", "fetch_proxies", "fetch_proxies_async", "logger", "printer"]
