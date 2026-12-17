# fastProxy

<p align="center">
  <img src="https://user-images.githubusercontent.com/41824020/80387953-e7147080-88c6-11ea-9c35-4fd083f47ec4.jpg" width="600" alt="World map with a blurred IP address, a padlock and two security cameras">
</p>

Find working HTTP proxies, check SOCKS5 and Tor connections, or choose the first healthy gateway from your own providers. fastProxy opens an HTTPS tunnel, verifies the destination certificate and checks the exit IP. It runs on Python 3.9+ with **no runtime dependencies**.

[User guide](https://github.com/searchformyusername/fastProxy/blob/master/DOCUMENTATION.md) · [Source](https://github.com/searchformyusername/fastProxy) · [Benchmarks](https://github.com/searchformyusername/fastProxy/blob/master/benchmarks/README.md) · [Releases](https://github.com/searchformyusername/fastProxy/releases)

## Install and try it

```sh
python -m pip install --upgrade fastProxy
fastproxy --check-sources
fastproxy --top 3 --format json
```

The first command after installation checks 13 free feeds without contacting listed proxies. The second tests up to 20 candidates and prints up to three successes, fastest first. Select `--source proxifly-socks5` explicitly to use the public SOCKS5 feed. The default and `--source all` searches stay HTTP-only. Use only authorized proxies. Keep credentials, cookies and private traffic off public proxies.

## Check your own list

```python
from fastProxy import fetch_report

with open("proxies.txt") as proxies:
    report = fetch_report(proxies=proxies, checks=2, top=3)

for row in report.rows:
    print(row["proxy"], row["latency_ms"])
if report.error:
    print(report.error, report.failures)
```

Use one `IPv4:port` or `socks5h://IPv4:port` per line. Each result must pass twice on separate connections. For an async application, use `await fetch_proxies_async(proxies=addresses, checks=2)`.

## Check Tor and SOCKS5

Run `fastproxy --provider tor --timeout 20` with a local Tor client to confirm that the Tor Project recognizes its exit. Use `fastproxy --list-providers` to see which presets support SOCKS5. The SOCKS5 checker sends destination names through the proxy.

## Choose a provider

With [provider credentials configured](https://github.com/searchformyusername/fastProxy/blob/master/DOCUMENTATION.md#configure-a-gateway), try Webshare first and use ProxyField only if the first check fails.

```python
from fastProxy import select_gateway

route = select_gateway("webshare", "proxyfield")
print(route.provider, route.exit_ip)
```

Other presets include Mullvad, Fixie, QuotaGuard, Decodo, Rayobyte, Oxylabs, IPRoyal and custom gateways. Pass `route.as_requests()` as the `proxies` argument to Requests. Keep that mapping private. For SOCKS5, install `requests[socks]` and select a supported provider with `protocol="socks5"`. HTTP Basic and SOCKS5 credentials travel in cleartext to the gateway, so use a trusted network.

Gateway selection stays within your configured providers. It never sends application requests or switches to a public proxy. Exit IPs can change on a rotating service.

Upgrading from 1.x? Read the [migration guide](https://github.com/searchformyusername/fastProxy/blob/master/DOCUMENTATION.md#python-api-and-migration-from-1x).
