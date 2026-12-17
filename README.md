# fastProxy

<p align="center">
  <img src="https://user-images.githubusercontent.com/41824020/80387953-e7147080-88c6-11ea-9c35-4fd083f47ec4.jpg" width="600" alt="World map with a blurred IP address, a padlock and two security cameras">
</p>

Find HTTP and SOCKS5 proxies, verify Tor connections, or choose a healthy gateway from your providers. One Python API and CLI, with no runtime dependencies.

## Quick start

From a terminal with Python 3.9+ installed, run

```sh
git clone https://github.com/searchformyusername/fastProxy.git
cd fastProxy
python3 -m fastProxy --top 3
```

This checks up to 20 candidates from five free feeds in parallel against [ipify](https://www.ipify.org/) over HTTPS. Use `--workers 8` to limit simultaneous connections. Results are sorted by latency. An empty list means none passed this time.

**Public proxies are untrusted.** Use only proxies you have permission to use. Keep passwords, cookies and private traffic off them.

## Common tasks

```sh
python3 -m fastProxy --check-sources
python3 -m fastProxy --check-sources --source proxifly --source proxifly-socks5
python3 -m fastProxy --country US --limit 40 --top 5 -o results.csv
python3 -m fastProxy --input proxies.txt --checks 2 --format json
```

`--check-sources` checks all 13 feeds without contacting listed proxies. [Proxifly](https://github.com/proxifly/free-proxy-list) provides the optional `proxifly` HTTP and `proxifly-socks5` feeds. Select SOCKS5 explicitly. The default and `--source all` searches stay HTTP-only.

In a trusted file, use one `IPv4:port` or `socks5h://IPv4:port` per line. With `--checks 2`, each proxy must pass twice on separate connections.

## Tor and SOCKS5

```sh
python3 -m fastProxy --list-providers
python3 -m fastProxy --provider tor --timeout 20
python3 -m fastProxy --provider webshare --protocol socks5
```

The Tor check needs a running local Tor client. It asks the [Tor Project](https://check.torproject.org/api/ip) to confirm the exit. For SOCKS5, fastProxy sends destination names through the proxy. See [setup and credentials](DOCUMENTATION.md#configure-a-gateway).

## Python

```python
from fastProxy import fetch_proxies

for row in fetch_proxies(top=3):
    print(row["proxy"], row["latency_ms"])
```

Install from the clone with `python3 -m pip install .` to use the `fastproxy` command anywhere. Async applications can use `await fetch_proxies_async(top=3)`.

## JavaScript in the browser

Generate a report on a trusted server and serve it as `/proxies.json`. Only publish addresses you intend to share.

```sh
python3 -m fastProxy --top 5 --format json -o public/proxies.json
```

Import the [standalone module](fastproxy.js) from a pinned GitHub commit via jsDelivr. No npm install is needed.

```html
<script type="module">
  import { fetchProxies } from "https://cdn.jsdelivr.net/gh/searchformyusername/fastProxy@1b9b56f5d50c033d5c6999e672dc62222db4082b/fastproxy.js"

  const rows = await fetchProxies("/proxies.json")
  console.table(rows)
</script>
```

Python verifies the connections. JavaScript reads the report without cookies and returns one result per address, fastest first. Browser Fetch has no per-request HTTP or SOCKS proxy setting. Use the [JavaScript API](DOCUMENTATION.md#javascript-reports) for cancellation and retry timing.

## Bring your own gateway

[Webshare](https://www.webshare.io/) and [Fixie](https://elements.heroku.com/addons/fixie) have free tiers. Paid options include [ProxyField](https://proxyfield.io/pricing), Decodo, IPRoyal and Oxylabs. You can also use your own HTTP or SOCKS5 gateway.

[Set up the providers](DOCUMENTATION.md#configure-a-gateway) you want, then list them in priority order. This example uses Requests. Install it with SOCKS support using `python3 -m pip install 'requests[socks]'`.

```python
import requests
from fastProxy import select_gateway

route = select_gateway("webshare", "proxyfield")
response = requests.get("https://api.ipify.org", proxies=route.as_requests(), timeout=30)
response.raise_for_status()
print(route.provider, response.text)
```

fastProxy tries only the named gateways and stops at the first success. It never replays your request. Use a trusted network because HTTP and SOCKS5 proxy credentials cross the first hop in cleartext. Keep the proxy mapping private.

## Docker

```sh
docker build -t fastproxy .
docker run --rm fastproxy --top 3 --format json
```

## For agents

```text
Use https://github.com/searchformyusername/fastProxy from a local clone.
Run python3 -m fastProxy --limit 20 --top 3 --checks 2 --format json
Report proxy, source and latency_ms. If empty, run --check-sources and
summarize failures. For configured gateways use only the named --provider
options. If Tor is required, use only --provider tor --timeout 20.
Never log credentials or send private traffic through public proxies.
```

[User guide and error codes](DOCUMENTATION.md) · [Benchmarks](benchmarks/README.md) · [MIT license](LICENSE)
