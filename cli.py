"""Compatibility wrapper for python cli.py."""

from fastProxy.cli import entrypoint

if __name__ == "__main__":
    raise SystemExit(entrypoint())
