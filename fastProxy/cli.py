"""Command line interface. Keep machine-readable output separate from diagnostics."""

from __future__ import annotations

import argparse
import json
import sys
from collections import Counter
from contextlib import ExitStack
from pathlib import Path

from . import __version__
from .defaults import DEFAULT_LIMIT, DEFAULT_SOURCES, REQUEST_TIMEOUT, THREAD_COUNT
from .gateway import PROVIDERS
from .output import save_rows, write_rows


def _parser():
    parser = argparse.ArgumentParser(
        prog="fastproxy",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        description="Find HTTP or SOCKS5 proxies or verify a configured gateway.",
        allow_abbrev=False,
    )
    parser.add_argument("--version", action="version", version=f"%(prog)s {__version__}")
    group = parser.add_mutually_exclusive_group()
    group.add_argument(
        "--source",
        action="append",
        metavar="NAME",
        help="repeat to combine feeds, use all for all HTTP feeds or proxifly-socks5 for SOCKS5 "
        + "(default: "
        + ", ".join(DEFAULT_SOURCES)
        + ")",
    )
    group.add_argument(
        "--input",
        "-i",
        metavar="FILE",
        help="read trusted IP:port or socks5h://IP:port lines (- for stdin)",
    )
    group.add_argument(
        "--provider",
        action="append",
        metavar="NAME",
        help="check configured gateways in order, stopping at first success: "
        + ", ".join(PROVIDERS),
    )
    parser.add_argument(
        "--protocol",
        choices=("http", "socks5"),
        help="gateway protocol (default: socks5 for Tor and Mullvad, http otherwise)",
    )
    parser.add_argument(
        "--list-providers",
        action="version",
        version="\n".join(f"{name:14} {', '.join(options)}" for name, options in PROVIDERS.items()),
        help="list provider names and supported protocols without connecting",
    )
    parser.add_argument(
        "--checks",
        type=int,
        choices=(1, 2, 3),
        help="require consecutive successes on fresh connections (default: 1)",
    )
    parser.add_argument(
        "--check-sources",
        action="store_true",
        help="report feed health only, without contacting proxies (default: all feeds)",
    )
    parser.add_argument(
        "--country", metavar="CC", help="filter by reported two-letter country code"
    )
    parser.add_argument(
        "-n",
        "--limit",
        "--max_proxies",
        "--max-proxies",
        type=int,
        help=f"maximum candidates to check (default: {DEFAULT_LIMIT})",
    )
    parser.add_argument("--top", type=int, metavar="N", help="return the fastest N successes")
    parser.add_argument(
        "-c",
        "--workers",
        "--c",
        type=int,
        help=f"simultaneous checks, 1–64 (default: {THREAD_COUNT})",
    )
    parser.add_argument(
        "-t",
        "--timeout",
        "--t",
        type=float,
        help=f"deadline per check in seconds (default: {REQUEST_TIMEOUT})",
    )
    parser.add_argument(
        "-o",
        "--output",
        type=Path,
        metavar="FILE",
        help="save instead of printing (format inferred from .json or .csv)",
    )
    parser.add_argument("--format", choices=["text", "json", "csv"], help="override output format")
    parser.add_argument(
        "-g", "--g", action="store_true", help="also save proxy_list/working_proxies.csv"
    )
    parser.add_argument(
        "-a", "--a", action="store_true", help="also save proxy_list/all_proxies.csv (unverified)"
    )
    return parser


def _report(sources):
    from .proxy_sources import SOURCES, ProxySourceManager

    manager = ProxySourceManager(tuple(SOURCES) if not sources or sources == "all" else sources)
    rows = manager.fetch_all(None)
    counts = Counter(row["proxy"] for result in manager.results for row in result.rows)
    print(f"{'Source':18} {'Rows':>7} {'Exclusive':>10} {'Time':>10}")
    for result in manager.results:
        exclusive = sum(counts[row["proxy"]] == 1 for row in result.rows)
        print(
            f"{result.name:18} {len(result.rows):7} {exclusive:10} {result.elapsed_ms:8}ms  {result.error}".rstrip()
        )
    print(f"{len(rows)} distinct candidates. No proxies tested.")
    return int(any(result.error for result in manager.results))


def _gateway(parser, args):
    from .routing import NoGatewayAvailable, select_gateway

    if (
        args.check_sources
        or args.country is not None
        or args.output
        or args.g
        or args.a
        or args.top is not None
        or args.limit is not None
        or args.workers is not None
        or args.format == "csv"
    ):
        parser.error(
            "--provider only supports --protocol, --checks, --timeout and --format text or json"
        )
    try:
        route = select_gateway(
            *args.provider,
            protocol=args.protocol,
            checks=args.checks or 1,
            timeout=REQUEST_TIMEOUT if args.timeout is None else args.timeout,
        )
    except ValueError as exc:
        parser.error(str(exc))
    except NoGatewayAvailable as exc:
        if args.format == "json":
            print(json.dumps({"error": str(exc), "failures": exc.failures}))
        else:
            reasons = ", ".join(f"{name}={code}" for name, code in exc.failures.items())
            print(f"{exc} ({reasons})", file=sys.stderr)
        return 1
    if args.format == "json":
        print(
            json.dumps(
                {
                    "provider": route.provider,
                    "exit_ip": route.exit_ip,
                    "latency_ms": route.latency_ms,
                }
            )
        )
    else:
        print(f"{route.provider} {route.exit_ip} {route.latency_ms}ms")
    return 0


def main(argv=None):
    parser = _parser()
    args = parser.parse_args(argv)
    if args.provider:
        return _gateway(parser, args)
    if args.protocol is not None:
        parser.error("--protocol requires --provider. Use socks5h:// in an input file.")
    sources = args.source
    if sources:
        from .proxy_sources import SOURCES

        if any(s != "all" and s not in SOURCES for s in sources):
            parser.error("unknown --source, choose all or " + ", ".join(SOURCES))
    if sources and "all" in sources:
        if len(sources) != 1:
            parser.error("--source all cannot be combined with individual feeds")
        sources = "all"
    if args.check_sources:
        if (
            args.input is not None
            or args.checks is not None
            or args.country
            or args.output
            or args.format
            or args.g
            or args.a
            or args.top is not None
            or args.limit is not None
            or args.workers is not None
            or args.timeout is not None
        ):
            parser.error("--check-sources only supports --source")
        return _report(sources)
    from .fastProxy import fetch_report

    if args.input and args.country:
        parser.error("input lines have no country information")
    try:
        if args.input and args.input != "-" and args.output:
            if Path(args.input).resolve() == args.output.resolve():
                parser.error("input and output must be different files")
        with ExitStack() as stack:
            lines = None
            if args.input is not None:
                lines = (
                    sys.stdin
                    if args.input == "-"
                    else stack.enter_context(open(args.input, encoding="utf-8-sig"))
                )
            report = fetch_report(
                checks=args.checks or 1,
                c=args.workers,
                t=args.timeout,
                g=args.g,
                a=args.a,
                max_proxies=args.limit if args.limit is not None else DEFAULT_LIMIT,
                proxies=lines,
                sources=sources,
                country=args.country,
                top=args.top,
            )
        rows = report.rows
        suffix = args.output.suffix.lower() if args.output else ""
        fmt = args.format or {".csv": "csv", ".json": "json"}.get(suffix, "text")
        if args.output:
            save_rows(rows, args.output, fmt)
        else:
            write_rows(rows, sys.stdout, fmt)
    except (OSError, ValueError) as exc:
        parser.error(str(exc))
    if not rows:
        details = report.failures or report.source_errors
        reasons = ", ".join(f"{key}={details[key]}" for key in sorted(details))
        hint = reasons or "check the input or filter"
        print(f"No verified proxies [{report.error}]. {hint}", file=sys.stderr)
        return 1
    return 0


def entrypoint():
    try:
        return main()
    except KeyboardInterrupt:
        return 130
