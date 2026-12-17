# Measuring fastProxy

## HTTP performance after adding SOCKS5

I ran [compare.py](compare.py) against v2.2.0 and 2.3.0 on macOS arm64 with CPython 3.14.11. The table shows medians of nine runs with the same local servers or generated feed in both versions.

| Workload | 2.2.0 | 2.3.0 |
| --- | ---: | ---: |
| 20 proxies with 25 ms delay, default workers | 35.28 ms | 35.11 ms |
| 32 TLS successes, eight workers | 10.06 ms | 10.50 ms |
| 32 TLS successes with 25 ms delay, eight workers | 119.43 ms | 119.63 ms |
| Peak Python allocations for that delayed batch | 127.9 KiB | 122.8 KiB |
| Parse 12,000 text entries | 39.23 ms | 39.42 ms |

The largest wall-time change here was 0.44 ms slower for 32 local TLS checks. These measurements cover the existing HTTP path. Latency through a live SOCKS5 gateway or Tor circuit depends on the route.

## 2.2 versus 2.1

On December 17, 2026, I compared the 2.2 checkout with [v2.1.0](https://github.com/searchformyusername/fastProxy/releases/tag/v2.1.0) on macOS arm64 with CPython 3.14.11. These are local measurements. Network delay, failure rates and feed availability will vary in production.

| Workload | 2.1.0 | 2.2.0 |
| --- | ---: | ---: |
| 20 proxies with 25 ms delay, default workers | 91.00 ms | 33.69 ms |
| 32 TLS successes, eight workers | 15.71 ms | 10.37 ms |
| 32 TLS successes with 25 ms delay, eight workers | 122.99 ms | 120.92 ms |
| Client CPU time for that delayed batch | 28.98 ms | 24.47 ms |
| Peak Python allocations for that delayed batch | 1,165 KiB | 129 KiB |
| 32 CONNECT rejections (407), eight workers | 9.62 ms | 4.94 ms |
| First 20 rows from 32,000 text entries | 0.596 ms | 0.066 ms |
| All 12,000 text entries | 54.09 ms | 35.97 ms |
| First 20 rows from a 300-row HTML table | 4.73 ms | 0.67 ms |

**Concurrency matters.** The default 20-candidate run was 2.70× faster. Most of that gain comes from raising the default worker limit from 8 to 20. This can open more connections at once. At the same eight-worker limit, the immediate TLS batch was 1.51× faster and the delayed batch improved by only 1.7%. The delay dominates the second case.

Workers pull the next candidate directly. Each socket operation uses the remaining time budget, eliminating a timer thread and duplicate socket per connected proxy. HTTP parsing still uses `http.client` with a 4 KiB read buffer and a 64 KiB response budget for each CONNECT and echo response. The smaller buffer accounts for much of the allocation reduction on Python 3.14.

[compare.py](compare.py) runs both clients in separate processes against the same local TLS servers. Each case has two warm-ups and nine timed samples per client, alternating which version goes first. Every sample checks the complete expected endpoint list or error counts. The table gives medians. Memory uses a separate `tracemalloc` run and measures incremental peak Python allocations, excluding process RSS, native TLS allocations and server memory. The feed cases parse generated responses in memory and exclude downloads.

### Docker startup

| Fresh command inside an existing Alpine container | 2.1.0 | 2.2.0 |
| --- | ---: | ---: |
| `fastproxy --help` | 273.80 ms | 34.81 ms |
| Read stdin and verify one local TLS proxy | 284.61 ms | 59.32 ms |
| Uncompressed image size, decimal MB | 77.36 | 81.74 |

The runtime image caches bytecode for the CLI and public APIs at build time. This costs 4.38 MB and reduced the first verified check by 79%. [docker_startup.py](docker_startup.py) runs the image entrypoint in a new process for each sample. It reports the median of nine runs after one warm-up in a read-only container with external networking disabled. Timings exclude building, pulling and starting the container.

### Reproduce the measurements

From the repository root in a virtual environment, run

```sh
python -m pip install ".[dev]"
base=$(mktemp -d)
git archive v2.1.0 | tar -x -C "$base"
python benchmarks/compare.py "$base" "$PWD"
docker build -t fastproxy:baseline "$base"
docker build -t fastproxy:local .
python benchmarks/docker_startup.py fastproxy:baseline fastproxy:local
```

### Alternatives tested

At eight workers on 32 loopback TLS endpoints, the synchronous API, async wrapper, native aiohttp 3.14.5 and a new process pool had these median wall times. Each case used five measured batches after one warm-up. This separate experiment runs the servers inside the benchmark process, which changes scheduling compared with `compare.py`.

| Implementation | No added delay | 25 ms response delay |
| --- | ---: | ---: |
| Standard library threads | 19.7 ms | 123.7 ms |
| Async wrapper | 19.1 ms | 123.6 ms |
| Native aiohttp | 25.1 ms | 128.5 ms |
| Spawned processes | 95.8 ms | 217.1 ms |

The aiohttp prototype checks the HTTP status and IP on valid responses. It does not implement the full verifier's failure handling. The process timings include pool startup. Neither alternative showed a speed advantage on these workloads. Free-threaded Python 3.14.11 took 113.2 ms for the delayed threaded batch. To repeat, install `aiohttp==3.14.5` in the benchmark environment only, then run `python benchmarks/concurrency.py` with and without `--no-delay`. Pass `--threads-only` to compare the synchronous and async APIs on a free-threaded build.

## Historical results for 2.0

Measured December 17, 2026 on macOS arm64 with CPython 3.14.11. The baseline is the source tree at [55cf238](https://github.com/searchformyusername/fastProxy/commit/55cf238dd20a45219f1aa7303f8095bbfad869d3). Its wheel omitted the source subpackage and failed to import.

| Measurement | Baseline | 2.0 |
| --- | ---: | ---: |
| 32 local checks, 1 worker | 952 ms | 957 ms |
| 32 local checks, 8 workers | 952 ms | 123 ms |
| Import time | 96.4 ms | 44.7 ms |
| Peak process memory at import | 43.0 MiB | 27.6 MiB |
| Required third-party packages, including transitive dependencies | 18 | 0 |

The eight-worker run finished **7.7× faster**. The baseline started one thread and waited for it before starting the next. With one worker the new version took slightly longer. It verifies a TLS certificate and parses an IP response, while the old version accepted a plain HTTP 200 for these inputs.

The [benchmark](benchmark.py) starts 32 loopback servers, each with a 25 ms response delay. Both implementations must return all 32 distinct addresses. The new implementation uses CONNECT and a temporary test certificate. Each timing is the median of five runs after a warm-up. Feed downloads, terminal logging and CSV output are excluded. Import figures use 11 fresh processes and the OS peak resident set size. macOS reports bytes and Linux reports KiB. Import memory includes the interpreter.

## Repeat the comparison

From the repository root, use a POSIX shell and the same Python version for both environments.

```sh
work=$(mktemp -d)
mkdir "$work/original"
git archive 55cf238 | tar -xf - -C "$work/original"
python3 -m venv "$work/old"
python3 -m venv "$work/new"
"$work/old/bin/python" -m pip install -r "$work/original/requirements.txt"
"$work/new/bin/python" -m pip install ".[dev]"
"$work/new/bin/python" benchmarks/benchmark.py "$work/original" "$work/old/bin/python"
"$work/new/bin/python" benchmarks/benchmark.py "$PWD" "$work/new/bin/python"
```

The dependency count comes from installing each wheel in a separate clean environment and counting distributions other than fastProxy and environment tools. It excludes optional development dependencies.

## Live observations

On December 17, both original adapters produced zero rows. The HTML feed had combined IP and port in one cell, and the old GeoNode query returned an empty list. The new `--check-sources` run found 11,467 distinct candidates across 12 feeds on macOS. A separate Docker run found 11,504.

A default run verified 5 of 20 candidates in 7.37 seconds with a four-second deadline per check. An earlier run before deadline enforcement verified 8 of 20 in 9.83 seconds. These snapshots depend on network conditions and the lists at the time. The repeatable speed comparison above uses only loopback servers.

## Choosing a concurrency model

A second experiment ran the same 32 local TLS checks with a concurrency limit of eight. Each method had one warm-up and five interleaved runs. Both the server and client used the listed CPython build. The shared checker includes a deadline timer for every connected socket. Timings include starting and stopping each pool or event loop.

| Method | CPython 3.14.11 median | Free-threaded 3.14.11 median |
| --- | ---: | ---: |
| Bounded thread pool | 129.5 ms | 125.0 ms |
| Async API backed by the same pool | 130.2 ms | 127.8 ms |
| Native asyncio with aiohttp 3.14.5 | 132.9 ms | — |
| Eight spawned worker processes | 239.4 ms | — |

For this workload, extra processes cost more to start than they saved. Native async offered no speed gain at eight concurrent connections. The shared checker keeps the runtime dependency-free and lets event-loop applications await results. The small differences between Python builds may reflect run-to-run variation. This experiment does not predict throughput for higher concurrency or a long-lived process pool.

To reproduce on a POSIX system, install the checkout with `python -m pip install ".[dev]"` in each environment. For regular CPython, add `python -m pip install aiohttp==3.14.5` and run `python benchmarks/concurrency.py`. With free-threaded CPython, run `python benchmarks/concurrency.py --threads-only`. The script reports whether the GIL is enabled.

## Cost of the 2.1 checks

On December 17, 2026, I ran the same loopback benchmark against the `v2.0.0` tag and the 2.1 implementation on the same macOS arm64 host with CPython 3.14.11. Each run checked 32 addresses once. No external providers were involved.

| Median | 2.0.0 | 2.1.0 |
| --- | ---: | ---: |
| One worker | 990.8 ms | 1,005.4 ms |
| Eight workers | 131.2 ms | 131.3 ms |
| Import | 29.4 ms | 29.1 ms |
| Peak process memory at import | 27.3 MiB | 27.5 MiB |

The eight-worker difference was smaller than the run-to-run variation. The single-worker run took 1.5% longer. These numbers describe the default one-check path only. Selecting `--checks 2` adds a second connection for each candidate that passes the first check.

## Proxifly SOCKS5 feed in 2.4

On December 17, 2026 the [text list](https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/socks5/data.txt) and [JSON list](https://raw.githubusercontent.com/proxifly/free-proxy-list/main/proxies/protocols/socks5/data.json) contained the same 7,011 URLs in the same order. Text took 199,152 bytes versus 1,876,834 bytes for JSON, a reduction of 89.4% in uncompressed response size. Text omits country and anonymity fields. Both lists change over time.

On CPython 3.14.11, extracting the first 20 URLs took 0.004 ms from text and 6.04 ms from JSON. These medians use three warm-ups and 21 runs of `list(islice(plain_rows(text), 20))` and `[row["proxy"] for row in json.loads(payload)[:20]]`. They exclude downloads, address validation and connection tests. They measure parsing only.
