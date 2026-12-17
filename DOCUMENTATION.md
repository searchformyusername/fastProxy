# Using fastProxy

## Pick what to check

Run `python3 -m fastProxy` from the clone. Installing with `python3 -m pip install .` adds the equivalent `fastproxy` command. No API key or third-party package is required.

| Goal | Options |
| --- | --- |
| Get one quick result | `--limit 8 --top 1` |
| Check 40 candidates and return up to five | `--limit 40 --top 5` |
| Require two successful connections | `--checks 2` |
| Pick feeds by name | `--source geonode --source proxyscrape` |
| Include all 12 HTTP feeds | `--source all` |
| Select the optional SOCKS5 feed | `--source proxifly-socks5` |
| Select by reported country code | `--country DE` |
| Read your own list or standard input | `--input list.txt` or `--input -` |
| Set parallel checks and per-proxy deadline | `--workers 8 --timeout 4` |
| Send JSON to a pipeline | `--format json` |
| Replace a file with this run's results | `-o results.csv`, `-o results.json` or `-o results.txt` |

The default budget is 20 distinct candidates. Filtering and deduplication happen before the limit. Each source contributes in turn. The fastest results are chosen after all selected checks finish. Version 2.2 raises the default worker limit from 8 to 20. Choose 1–64 with `--workers` or Python’s `c` option. On a shared network or when running several calls at once, use `--workers 8` to keep the previous per-call limit. The timeout covers each proxy’s entire check, including TCP, CONNECT, TLS and the echo response. Use `--checks 1` (default), `2` or `3`. Each check has its own deadline. The whole run can take longer when there are several rounds of checks.

For a trusted list, use one `IPv4:port` or `http://IPv4:port` per line for HTTP. Prefix SOCKS5 entries with `socks5h://` or `socks5://`. Both send the destination hostname through the proxy. The same IP and port can be checked once per protocol. Hostnames, credentials, SOCKS4, IPv6 and malformed rows are skipped in lists. Use a gateway preset for credentials or a hostname.

Explicit input can include loopback or local addresses. Public feeds cannot direct checks to local or private addresses. Link-local addresses are always excluded. A SOCKS5 entry in a list checks general HTTPS reachability. Use the `tor` or `mullvad` preset to verify network membership.

## Understand the results

fastProxy opens an HTTP or SOCKS5 tunnel to `api.ipify.org:443`, verifies the site's TLS certificate and checks the complete JSON response for a public IP. It rejects redirects, malformed bodies, certificate errors and plaintext-only proxies. CONNECT and echo responses each have a 64 KiB limit including headers and framing. The ipify body is limited to 256 bytes. The Tor and Mullvad checks allow 1 KiB and 4 KiB respectively. The test covers one destination at one point in time. It cannot establish anonymity, future uptime or reachability of another site.

- Text output gives one `http://IPv4:port` or `socks5h://IPv4:port` URL per line. JSON and CSV retain the original short `IPv4:port` form for HTTP and include the full `socks5h://` prefix for SOCKS5.
- JSON includes `proxy`, `ip`, `port`, `type`, `latency_ms`, `code`, `country`, `anonymity` and `source`. The `type` field describes the verified HTTPS capability. Latency is the mean of successful checks, including CONNECT, TLS and the echo request.
- CSV includes the same data with IP and port combined in `proxy`. Country and anonymity come from the selected feed and can be missing or inaccurate.
- Files are opt-in. An empty run writes an empty list, a header-only CSV or empty text. A failed file replacement preserves the previous file.
- Exit codes are `0` for results, `1` for no successes, `2` for invalid arguments or file errors and `130` for interruption. Discovery diagnostics go to standard error.

## Configure a gateway

`python3 -m fastProxy --list-providers` lists the protocols for each preset offline. The first protocol listed is the default. Use `--protocol socks5` to request SOCKS5 for every named provider in that invocation. An unsupported combination is rejected before any connection.

| Preset | Access | HTTP endpoint | SOCKS5 endpoint |
| --- | --- | --- | --- |
| [tor](https://spec.torproject.org/socks-extensions.html) | Free, requires a local Tor client | — | `127.0.0.1:9050` |
| [mullvad](https://mullvad.net/en/help/socks5-proxy) | Active Mullvad VPN connection | — | `10.64.0.1:1080` |
| [webshare](https://help.webshare.io/en/articles/8375305-understanding-proxy-connection-types-direct-rotating-and-backbone) | [Free tier](https://www.webshare.io/) or paid | Dashboard | Dashboard |
| [fixie](https://devcenter.heroku.com/articles/fixie) | [Free and paid Heroku plans](https://elements.heroku.com/addons/fixie) | `FIXIE_URL` | — |
| [quotaguard](https://support.quotaguard.com/support/solutions/articles/5000013733-python-quick-start-guide-quotaguard-static) | QuotaGuard Static subscription | `QUOTAGUARDSTATIC_URL` | — |
| [proxyfield](https://proxyfield.io/docs/proxy-server-address/) | [Paid](https://proxyfield.io/pricing) | `gate.proxyfield.io:7000` | Same |
| [oxylabs](https://oxylabs.io/resources/integrations/proxifier) | Paid residential | `pr.oxylabs.io:7777` | Same |
| [iproyal](https://docs.iproyal.com/proxies/residential/proxy/making-requests) | Paid residential | `geo.iproyal.com:12321` | `geo.iproyal.com:32325` |
| [decodo](https://decodo.com/integrations/adspower) | Paid residential | `gate.decodo.com:7000` | Same |
| [rayobyte](https://docs.rayobyte.com/proxies/products/residential/) | Paid residential | `us-east.gw.rayobyte.com:8000` | `us-east.gw.rayobyte.com:1080` with approval |
| `custom` | Your own gateway | Your endpoint | Your endpoint |

The table describes the endpoints supported by fastProxy. Availability depends on your account, region and provider policies.

### Tor and Mullvad

Start your own Tor client and wait for it to connect. The `tor` preset uses its local SOCKS port. Set `TOR_SOCKS_PORT` if your client listens on a different port. For Mullvad, connect to Mullvad VPN first. Neither preset reads provider credentials.

```sh
python3 -m fastProxy --provider tor --timeout 20 --format json
python3 -m fastProxy --provider mullvad --timeout 10 --format json
```

Tor must return a public IP and `IsTor: true` from [Tor Check](https://check.torproject.org/api/ip). Mullvad must return a public IP and `mullvad_exit_ip: true` from [its connection check](https://am.i.mullvad.net/json). fastProxy verifies the HTTPS certificate before trusting either response. The check describes one connection. It cannot guarantee anonymity or the path of a later application request.

Use only `--provider tor` when Tor is required. Naming another provider explicitly allows failover to that provider. fastProxy never starts, stops or reconfigures a VPN or Tor client. In Docker, `127.0.0.1` refers to the container's network namespace. Run the Tor check on the same host or in the same network namespace as the client.

### SOCKS5 and remote DNS

SOCKS5 checks send the destination hostname to the gateway using [SOCKS5 CONNECT](https://www.rfc-editor.org/rfc/rfc1928.html). The proxy address itself may require local DNS. The return value of `route.as_requests()` uses `socks5h://` so [Requests resolves the destination through the proxy](https://requests.readthedocs.io/en/latest/user/advanced/#socks). Only applications using that integration need `python3 -m pip install 'requests[socks]'`.

```python
from fastProxy import Gateway, select_gateway

office = Gateway("127.0.0.1", 1080, protocol="socks5", name="office")
route = select_gateway(office, checks=2)
print(route.provider, route.exit_ip)
```

For an account, use `select_gateway("webshare", protocol="socks5")` or `await select_gateway_async("webshare", protocol="socks5")`. To combine protocols in one priority list, pass separate `Gateway.from_env(..., protocol=...)` objects with distinct provider names. Each probe uses a new connection. Only TCP CONNECT with no authentication or [username and password](https://www.rfc-editor.org/rfc/rfc1929.html) is supported.

### Credentials

For Webshare, ProxyField, Oxylabs, IPRoyal, Decodo and Rayobyte, set the uppercase preset name followed by `_USERNAME` and `_PASSWORD`. For example, set `DECODO_USERNAME` and `DECODO_PASSWORD`. Use the full proxy login including any provider-specific options, such as the `customer-` prefix for Oxylabs. For Webshare, also set `WEBSHARE_HOST` and `WEBSHARE_PORT` from the same dashboard row.

For `custom`, set `FASTPROXY_HOST` and `FASTPROXY_PORT` with optional `FASTPROXY_USERNAME` and `FASTPROXY_PASSWORD`. For Fixie and QuotaGuard, leave the complete authenticated HTTP URL in the variable supplied by the service. Do not pass a credential-bearing URL on the command line.

Supply individual credentials without URL encoding. Usernames cannot contain a colon. HTTP Basic uses printable Latin-1 text. SOCKS5 uses printable UTF-8 text with a limit of 255 bytes per field. Keep credentials out of shell history, code and logs.

To try a free Webshare proxy in Bash, copy the four values from your proxy list when prompted.

```bash
read -rp "Host: " WEBSHARE_HOST
read -rp "Port: " WEBSHARE_PORT
read -rp "Proxy username: " WEBSHARE_USERNAME
read -rsp "Proxy password: " WEBSHARE_PASSWORD
echo
export WEBSHARE_HOST WEBSHARE_PORT WEBSHARE_USERNAME WEBSHARE_PASSWORD
python3 -m fastProxy --provider webshare --format json
```

For ProxyField, this Python example prompts for the login and password and checks the gateway twice.

```python
from getpass import getpass
from fastProxy import Gateway, select_gateway

proxy = Gateway(
    "gate.proxyfield.io",
    7000,
    name="proxyfield",
    username=input("Proxy login: "),
    password=getpass("Proxy password: "),
)
route = select_gateway(proxy, checks=2)
print(route.provider, route.exit_ip)
```

For unattended runs, provide environment variables through your secret manager. Use only the commands for accounts you have configured.

```sh
python3 -m fastProxy --provider proxyfield
python3 -m fastProxy --provider oxylabs
python3 -m fastProxy --provider iproyal --protocol socks5
python3 -m fastProxy --provider decodo --protocol socks5
python3 -m fastProxy --provider rayobyte
python3 -m fastProxy --provider fixie
python3 -m fastProxy --provider quotaguard
python3 -m fastProxy --provider custom
python3 -m fastProxy --provider webshare --provider proxyfield --timeout 5 --format json
```

For Docker, pass the same variables by name, for example `docker run --rm -e PROXYFIELD_USERNAME -e PROXYFIELD_PASSWORD fastproxy --provider proxyfield`. Never bake credentials into the image.

**Trust boundary.** HTTP Basic and SOCKS5 password authentication expose credentials on the connection to the gateway, even when the destination uses HTTPS. Use a trusted network. TLS connections to the proxy itself are unsupported. [Proton VPN's extension](https://protonvpn.com/support/browser-extensions) routes browser traffic. We found no documented standalone HTTP gateway for Python, and [Proton does not offer SOCKS5](https://protonvpn.com/support/socks5). Keep Proton credentials out of fastProxy.

## Select a route in Python

```python
from fastProxy import NoGatewayAvailable, select_gateway

try:
    route = select_gateway("webshare", "proxyfield", checks=2, timeout=5)
except NoGatewayAvailable as exc:
    print(exc.failures)
else:
    print(route.provider, route.exit_ip, route.latency_ms)
```

Use `await select_gateway_async(...)` inside an event loop. To supply several company endpoints, pass `Gateway("proxy.example.org", 3128, name="office")` objects with distinct names. A single preset can also be loaded with `Gateway.from_env("proxyfield")`.

- All settings are validated before any connection. Missing credentials, unknown presets and duplicate names raise `ValueError`.
- Probes run in the order supplied and stop at the first provider that passes all checks. The first failed check disqualifies that provider. A gateway can charge for each probe. No public feed or direct connection is used as a fallback.
- Only the probes go through fastProxy. To send your request using Requests, pass `proxies=route.as_requests()` as in the [README](README.md#bring-your-own-gateway). That mapping contains credentials. The CLI prints only a provider name, last observed exit IP and mean latency on success.
- Each probe uses a fresh connection. A rotating service can assign the application request a different IP. Use provider session settings when you need a stable exit. fastProxy does not retry application traffic or guarantee availability of your destination.
- Cancellation stops subsequent checks after the current socket operation. The timeout applies to each connection, including all resolved addresses. A blocking OS DNS lookup can exceed it.

## Diagnose failures

Successful discovery returns only verified rows and exits with code 0, even when some feeds or checks fail. For details without changing the output, use the Python report.

```python
from fastProxy import fetch_report

report = fetch_report(max_proxies=20, checks=2, top=3)
print(report.checked, report.failures, report.source_errors)
if report.error:
    print(report.error)
```

`checked` counts distinct candidates. `failures` counts each failed candidate once. `source_errors` maps failed feeds to codes. `error` is `None` if any candidate passed.

| Code | Meaning |
| --- | --- |
| `no_candidates` | No usable input or no matches for the selected country |
| `sources_unavailable` | Every selected feed failed or returned no usable rows |
| `no_verified_proxies` | Candidates were checked and none passed |
| `no_gateway_available` | All configured routes failed. See `NoGatewayAvailable.failures` or the CLI JSON `failures` map |
| `auth_required` | The gateway returned HTTP 407, failed SOCKS5 authentication or refused the requested authentication method |
| `not_tor`, `not_mullvad` | The corresponding HTTPS check did not recognize the exit as part of that network |
| `connect_rejected` | The gateway rejected CONNECT or returned invalid tunnel headers |
| `timeout`, `network`, `tls` | Deadline expired, connection failed or TLS verification failed |
| `invalid_response` | Invalid HTTP response, SOCKS5 negotiation, encoding or feed size |
| `echo_status`, `invalid_echo` | The check service returned a non-200 status or the response failed framing, JSON or public IP checks |
| `http_NNN`, `invalid_feed`, `empty_feed` | A feed returned HTTP status NNN, could not be parsed or had no usable rows |

On total failure, discovery preserves the list format and reports the reason on standard error. Gateway mode with `--format json` returns an object with `error` and `failures`. Both modes exit with code 1. Invalid configuration exits with code 2.

## Proxifly

[Proxifly](https://github.com/proxifly/free-proxy-list) publishes separate lists by protocol. Inspect both without connecting to any of the listed servers.

```sh
python3 -m fastProxy --check-sources --source proxifly --source proxifly-socks5
```

Use `--source proxifly` for HTTP candidates with reported country codes. Use `--source proxifly-socks5` for SOCKS5. The smaller SOCKS5 text list has no country metadata. Its entries must be public IPv4 addresses with a SOCKS5 scheme. A listed address is unverified until it passes the same SOCKS5, TLS and public exit checks as a caller-provided address.

The five default feeds and `--source all` remain HTTP-only. To combine both protocols, name both feeds explicitly. In Python use `sources=["proxifly", "proxifly-socks5"]`. Each SOCKS5 result includes the `socks5h://` prefix so clients can route destination DNS through the proxy. Never send private traffic through a public proxy.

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
| Explicit SOCKS5 feed | — | `proxifly-socks5` |

Country filtering skips address-only feeds. Each feed has a six-second timeout and a 2 MiB body limit. Slow headers or body bytes cannot keep the connection open indefinitely. OS DNS resolution and multiple connection attempts can extend the initial connection time. See the [registry and parsers](fastProxy/proxy_sources/feeds.py) for the exact HTTPS URLs.

If feeds are healthy but checks fail, check whether your network permits outbound connections to proxy ports and whether the echo service is reachable. An empty list is a normal outcome. Never turn off TLS verification to obtain results.

## Python API and migration from 1.x

```python
from fastProxy import ProxySourceManager, fetch_proxies

# Fetch unverified candidates without connecting to them.
candidates = ProxySourceManager(["geonode", "proxyscrape"]).fetch_all(20, country="US")

# Validate just those candidates. A list of IP:port strings also works.
results = fetch_proxies(proxies=candidates, c=8, t=4, top=3)
```

`fetch_proxies` accepts the CLI options as `max_proxies`, `top`, `country`, `sources`, `checks`, `c` and `t`. With `proxies=`, it checks the entire supplied iterable unless you set `max_proxies`. The source label becomes `input`. Invalid settings raise `ValueError`. File errors propagate to the caller.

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

## JavaScript reports

`fastproxy.js` works as an ES module in modern browsers and Node.js 24. Copy it into your own site or use the [pinned CDN example](README.md#javascript-in-the-browser). Supply an absolute URL in Node. Cross-origin report servers must allow your origin with CORS and expose any rate-limit headers.

- `fetchProxies(url, { signal })` reads a JSON array produced by the discovery CLI. It returns `proxy`, `protocol`, `latency_ms`, `source` and `code`. Invalid rows are skipped. An empty array is valid. Gateway credentials and private reports belong on your server.
- HTTP failures reject with `status` and `retryAt`. The module never retries on its own. Network errors and cancellation propagate to the caller.
- `retryAt(response)` works on any Fetch response. It returns a Unix timestamp in milliseconds for HTTP 429 or a 403 with a quota signal, otherwise `null`. It honors `Retry-After` and an exhausted `X-RateLimit-Reset` window, using the later time if both are present. Without a usable time it defaults to one minute.

Run `node --test tests/browser.test.mjs` to test the module offline.
