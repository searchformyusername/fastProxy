# fastProxy

<p align="center">
  <img src="https://user-images.githubusercontent.com/41824020/80387953-e7147080-88c6-11ea-9c35-4fd083f47ec4.jpg" width="600" alt="World map with a blurred IP address, a padlock and two security cameras">
</p>

Find HTTP proxies that can reach an HTTPS site. fastProxy checks each candidate against [ipify](https://www.ipify.org/) and prints working proxy URLs, fastest first.

## Quick start

Python 3.9+ is all you need. From a terminal, run

```sh
git clone https://github.com/searchformyusername/fastProxy.git
cd fastProxy
python3 -m fastProxy --top 3
```

This checks up to 20 distinct candidates from five free feeds. Each result starts with `http://` because the proxy carries HTTPS through a CONNECT tunnel. An empty result means none passed this time.

**Public proxies are untrusted.** Use only proxies you have permission to use. Keep passwords, cookies and private traffic off them.

## Common tasks

```sh
python3 -m fastProxy --country US --limit 40 --top 5 -o results.csv
python3 -m fastProxy --source all --format json
python3 -m fastProxy --input proxies.txt --timeout 3
python3 -m fastProxy --check-sources
```

Use one `IPv4:port` per line in a trusted input file. `--check-sources` reports the health of all 12 feeds without connecting to any listed proxy. See `--help` for all options.

## Python

```python
from fastProxy import fetch_proxies

for row in fetch_proxies(max_proxies=20, top=3):
    print(row["proxy"], row["latency_ms"])
```

In an async application, import `fetch_proxies_async` from `fastProxy` and use `await fetch_proxies_async(top=3)` with the same options.

Run from the clone, or install with `python3 -m pip install .` in a virtual environment to use the `fastproxy` command anywhere.

## Docker

```sh
docker build -t fastproxy .
docker run --rm fastproxy --top 3 --format json
```

<details markdown="1">
<summary>Optional paid gateway · ProxyField with Python Requests</summary>

If you already use [ProxyField](https://proxyfield.io/integrations/python-requests), you can check its residential gateway directly. This standalone example needs `python3 -m pip install requests` and a [paid account](https://proxyfield.io/pricing). It runs independently of fastProxy and its public feeds.

```python
from getpass import getpass
from urllib.parse import quote

import requests

login = quote(input("ProxyField login: "), safe="")
password = quote(getpass("ProxyField password: "), safe="")
gateway = f"http://{login}:{password}@gate.proxyfield.io:7000"
response = requests.get(
    "https://api.ipify.org", proxies={"http": gateway, "https": gateway}, timeout=30
)
response.raise_for_status()
print(response.text)
```

This prints the exit IP. Use a trusted network because the HTTP connection to the gateway carries your proxy credentials. See [session settings](https://proxyfield.io/docs/) if you need to keep the same exit IP across requests.

</details>

## For agents

```text
Use fastProxy from https://github.com/searchformyusername/fastProxy to find HTTP
proxies that pass an HTTPS check. From the clone, run
python3 -m fastProxy --limit 20 --top 3 --format json
Report each returned proxy, source and latency_ms. If the list is empty, run
python3 -m fastProxy --check-sources and summarize any feed failures.
Do not send credentials or private data through a public proxy.
```

[Usage and migration](DOCUMENTATION.md) · [Benchmarks](benchmarks/README.md) · [MIT license](LICENSE)
