"""Bound network reads for both proxy checks and feed downloads."""

from __future__ import annotations

import socket
import ssl
from contextlib import contextmanager, nullcontext, suppress
from http.client import HTTPException, HTTPResponse
from threading import Timer
from time import perf_counter


@contextmanager
def deadline(sock, end):
    """Interrupt a slow stream at an absolute perf_counter deadline."""
    # wrap_socket takes ownership of a raw socket, so hold a duplicate. A feed's
    # socket is already wrapped and SSLSocket doesn't support dup().
    guard_context = nullcontext(sock) if isinstance(sock, ssl.SSLSocket) else sock.dup()
    with guard_context as guard:

        def interrupt():
            with suppress(OSError):
                # Leave TLS state to the reader thread while interrupting the TCP stream.
                socket.socket.shutdown(guard, socket.SHUT_RDWR)

        remaining = end - perf_counter()
        if remaining <= 0:
            raise TimeoutError
        timer = Timer(remaining, interrupt)
        timer.start()
        try:
            yield
        except (OSError, HTTPException, ValueError):
            # A shutdown can look like EOF, a reset, or an incomplete body.
            if perf_counter() < end:
                raise
            raise TimeoutError from None
        finally:
            timer.cancel()
            timer.join()
        if perf_counter() >= end:
            raise TimeoutError


def read_bounded(response: HTTPResponse, limit: int) -> bytes:
    """Read a complete identity-encoded HTTP body without exceeding limit + 1 bytes."""
    # getheader combines duplicates with commas. Reject ambiguous lengths and
    # unsupported encodings before HTTPResponse can silently ignore them.
    length = response.getheader("Content-Length")
    transfer = response.getheader("Transfer-Encoding")
    encoding = response.getheader("Content-Encoding")
    if response.headers.defects or (encoding is not None and encoding.lower() != "identity"):
        raise ValueError("invalid headers or unsupported content encoding")
    if transfer is not None and (
        length is not None or transfer.lower() != "chunked" or not response.chunked
    ):
        raise ValueError("invalid transfer encoding")
    expected = None
    if length is not None:
        length = length.strip(" \t")
        if not length.isascii() or not length.isdecimal():
            raise ValueError("invalid content length")
        expected = int(length)
        if expected > limit:
            raise ValueError("response too large")
    try:
        body = response.read(limit + 1)
    except HTTPException as exc:
        raise ValueError("invalid body framing") from exc
    if len(body) > limit:
        raise ValueError("response too large")
    # HTTPResponse.read(n) may return a short body without raising IncompleteRead.
    if expected is not None and len(body) != expected:
        raise ValueError("incomplete response")
    return body
