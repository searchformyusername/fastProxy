# Using fastProxy

## Pick what to check

Run `python3 -m fastProxy` from the clone. Installing with `python3 -m pip install .` adds the equivalent `fastproxy` command. No API key or third-party package is required.

| Goal | Options |
| --- | --- |
| Get one quick result | `--limit 8 --top 1` |
| Check 40 candidates and return up to five | `--limit 40 --top 5` |
| Pick feeds by name | `--source geonode --source proxyscrape` |
| Include every available feed | `--source all` |
| Select by reported country code | `--country DE` |
| Read your own list or standard input | `--input list.txt` or `--input -` |
| Set parallel checks and per-proxy deadline | `--workers 8 --timeout 4` |
| Send JSON to a pipeline | `--format json` |
| Replace a file with this run's results | `-o results.csv`, `-o results.json` or `-o results.txt` |

The default budget is 20 distinct candidates. Filtering and deduplication happen before the limit. Each source contributes in turn. The fastest results are chosen after all selected checks finish. Allow up to 64 workers. The timeout covers each proxy’s entire check, including TCP, CONNECT, TLS and the echo response. The whole run can take longer when there are several rounds of checks.

The CLI accepts one IPv4 address and port per line, with an optional `http://` prefix. It skips invalid entries, hostnames, credentials, IPv6 and SOCKS. Use a trusted file because explicit input can include local addresses. Public feeds cannot direct checks to local or private addresses. Link-local addresses are always excluded.

## Understand the results

fastProxy opens an HTTP CONNECT tunnel to `api.ipify.org:443`, verifies the site's TLS certificate and checks the JSON response for a valid IP. It rejects redirects, malformed bodies, certificate errors and plaintext-only proxies. The test covers one destination at one point in time. It cannot establish anonymity, future uptime or reachability of another site.

- Text output gives one `http://IPv4:port` URL per line. Use this scheme to connect to the HTTP proxy even for an HTTPS destination.
- JSON includes `proxy`, `ip`, `port`, `type`, `latency_ms`, `code`, `country`, `anonymity` and `source`. The `type` field describes the verified HTTPS capability. Latency includes CONNECT, TLS and the echo request.
- CSV includes the same data with IP and port combined in `proxy`. Country and anonymity come from the selected feed and can be missing or inaccurate.
- Files are opt-in. An empty run writes an empty list, a header-only CSV or empty text. A failed file replacement preserves the previous file.
- Exit codes are `0` for results, `1` for no successes, `2` for invalid arguments or file errors and `130` for interruption. Diagnostics go to standard error.

## Diagnose feed problems

```sh
python3 -m fastProxy --check-sources
python3 -m fastProxy --check-sources --source geonode
```

These commands download feeds without contacting listed proxies. **Rows** counts valid distinct entries per feed. **Exclusive** counts entries found only in that feed among the selected feeds. Times include downloading and parsing. A failed or empty feed makes this diagnostic exit with code 1. Normal checks continue with the remaining feeds.

| Selection | With country codes | Addresses only |
| --- | --- | --- |
| Default | `geonode`, `proxyscrape`, `free-proxy-list` | `monosans`, `dahono` |
| Additional feeds | `proxifly`, `spys` | `iplocate`, `speedx`, `proxyspace`, `openproxylist`, `roosterkid` |

Country filtering skips address-only feeds. Each feed request has a six-second socket timeout and a 2 MiB body limit. See the [registry and parsers](fastProxy/proxy_sources/feeds.py) for the exact HTTPS URLs.

If feeds are healthy but checks fail, check whether your network permits outbound connections to proxy ports and whether the echo service is reachable. An empty list is a normal outcome. Never turn off TLS verification to obtain results.

## Python API and migration from 1.x

```python
from fastProxy import ProxySourceManager, fetch_proxies

# Fetch unverified candidates without connecting to them.
candidates = ProxySourceManager(["geonode", "proxyscrape"]).fetch_all(20, country="US")

# Validate just those candidates. A list of IP:port strings also works.
results = fetch_proxies(proxies=candidates, c=8, t=4, top=3)
```

`fetch_proxies` accepts the CLI options as `max_proxies`, `top`, `country`, `sources`, `c` and `t`. With `proxies=`, it checks the entire supplied iterable unless you set `max_proxies`. The source label becomes `input`. Invalid settings raise `ValueError`. File errors propagate to the caller.

- Replace `alter_globals` with keyword arguments on each call. Imports no longer create logs or start network operations.
- `python cli.py` and `--c`, `--t`, `--g`, `--a` and `--max_proxies` still work. The old standalone scripts have been retired.
- `g=True` saves verified results to `proxy_list/working_proxies.csv`. `a=True` independently saves selected, unverified candidates to `proxy_list/all_proxies.csv`. Both default to false. Update readers for the new CSV columns.
- The old HTTP fallback is gone. Successful results must pass the HTTPS check.

## Async applications

```python
import asyncio

from fastProxy import fetch_proxies_async


async def main():
    rows = await fetch_proxies_async(country="DE", max_proxies=20, top=3)
    print(rows)


asyncio.run(main())
```

Inside a running event loop, call `await fetch_proxies_async(...)` directly. It uses [asyncio.to_thread](https://docs.python.org/3/library/asyncio-task.html#asyncio.to_thread) to run the same bounded checker off the event loop. Each call has its own worker limit, so prefer one call for a list of addresses. Cancellation stops dispatching new checks. In-flight network operations can finish under their configured timeouts and writes already started can complete.

## Development

In a virtual environment, run

```sh
python -m pip install -U ".[dev]"
python -m pytest -q --cov=fastProxy --cov-report=term-missing
ruff check .
ruff format --check .
python -m build
```

The suite uses local TLS servers and feed fixtures. Network access outside loopback is disabled. To test on Alpine Linux, run

```sh
docker build --target test -t fastproxy:test .
docker run --rm --network none fastproxy:test
```

The runtime container runs as a non-root user. Redirect output on the host to persist results, for example `docker run --rm fastproxy --format json > results.json`. Use `docker run --rm -i fastproxy --input - < proxies.txt` to pass a trusted list.

When adding a feed, add a parser sample to [the feed tests](tests/test_feeds.py), check the feed with `--check-sources` and compare its overlap. Keep live checks separate from CI. See [the benchmark](benchmarks/README.md) for performance comparisons.
