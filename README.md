# fastProxy

<p align="center">
  <img src="https://user-images.githubusercontent.com/41824020/80387953-e7147080-88c6-11ea-9c35-4fd083f47ec4.jpg" width="600" alt="World map with a blurred IP address, a padlock and two security cameras">
</p>

Find working HTTP proxies or choose the first healthy gateway from your providers. One Python API and CLI, with no runtime dependencies.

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
python3 -m fastProxy --country US --limit 40 --top 5 -o results.csv
python3 -m fastProxy --input proxies.txt --checks 2 --format json
```

`--check-sources` checks all 12 feeds without contacting listed proxies. Use one `IPv4:port` per line in a trusted file. With `--checks 2`, each proxy must pass twice on separate connections.

## Python

```python
from fastProxy import fetch_proxies

for row in fetch_proxies(top=3):
    print(row["proxy"], row["latency_ms"])
```

Install from the clone with `python3 -m pip install .` to use the `fastproxy` command anywhere. Async applications can use `await fetch_proxies_async(top=3)`.

## Bring your own gateway

[Webshare](https://www.webshare.io/) has a free tier. [ProxyField](https://proxyfield.io/pricing), Oxylabs and IPRoyal offer paid gateways. You can also use your own HTTP proxy.

[Set up the providers](DOCUMENTATION.md#configure-a-gateway) you want, then list them in priority order. This example uses Requests (`python3 -m pip install requests`).

```python
import requests
from fastProxy import select_gateway

route = select_gateway("webshare", "proxyfield")
response = requests.get("https://api.ipify.org", proxies=route.as_requests(), timeout=30)
response.raise_for_status()
print(route.provider, response.text)
```

fastProxy tries only the named gateways and stops at the first success. It never replays your request. Use a trusted network because HTTP proxy credentials cross the first hop in cleartext. Keep the proxy mapping private.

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
options. Never log credentials or send private traffic through public proxies.
```

[User guide and error codes](DOCUMENTATION.md) · [Benchmarks](benchmarks/README.md) · [MIT license](LICENSE)
