# Measuring fastProxy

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
