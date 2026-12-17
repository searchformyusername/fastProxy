"""Feed regressions use miniature examples of the published formats."""

import json
import threading
from unittest.mock import MagicMock

import pytest

from fastProxy import ProxySourceManager
from fastProxy.candidates import candidates, normalize
from fastProxy.proxy_sources import DEFAULT_SOURCES, SOURCES, feeds, manager

HTML = """
<table><tr><td>8.8.8.8:8080</td><td>US</td><td>Preview</td><td>now</td></tr></table>
<table><tbody>
<tr><td>1.1.1.1<span>:80</span></td><td>HTTP</td><td>AU</td><td>Australia</td>
<td>Elite</td><td>No</td><td>3 secs ago</td></tr>
<tr><td>8.8.4.4:1080</td><td>SOCKS4</td><td>US</td><td>United States</td>
<td>Elite</td><td>No</td><td>Now</td></tr>
<tr><td>8.8.8.8</td><td>8080</td><td>US</td><td>United States</td>
<td>anonymous</td><td>yes</td><td>no</td><td>now</td></tr>
</tbody></table>
"""
GEO = json.dumps(
    {
        "data": [
            None,
            {},
            {"ip": "8.8.4.4", "port": 99, "protocols": ["socks4", "socks5"]},
            {"ip": "8.8.4.4", "port": "3128", "protocols": 1},
            {"ip": "8.8.8.8", "port": 8080, "protocols": "http, https", "country": "US"},
            {"ip": "9.9.9.9", "port": "88", "protocols": ["HTTPS"], "country": "DE"},
        ]
    }
)
SCRAPE = json.dumps(
    {
        "proxies": [
            {"ip": "1.1.1.1", "port": 80, "protocol": "http", "alive": False},
            {"ip": "8.8.4.4", "port": 80, "protocol": "socks4"},
            {
                "ip": "8.8.8.8",
                "port": 8080,
                "protocol": "http",
                "ip_data": {"countryCode": "US", "country": "United States"},
            },
        ]
    }
)
FLY = json.dumps(
    [
        {"proxy": "http://8.8.8.8:8080", "protocol": "http", "geolocation": {"country": "US"}},
        {"protocol": "socks5"},
    ]
)
SPYS = "IP address:Port CountryCode-Anonymity\n8.8.8.8:8080 US-H-S! +\n"
PLAIN = "bad\n127.0.0.1:22\n8.8.8.8:8080\nhttp://8.8.8.8:08080\n"
SAMPLES = {
    feeds.geonode: GEO,
    feeds.proxyscrape: SCRAPE,
    feeds.proxifly: FLY,
    feeds.spys: SPYS,
    feeds.free_proxy_list: HTML,
    str.splitlines: PLAIN,
}


@pytest.mark.parametrize("name", SOURCES)
def test_every_source_parses(name, monkeypatch):
    source = SOURCES[name]
    assert source.url.startswith("https://")
    monkeypatch.setattr(manager, "_download", lambda url, context: SAMPLES[source.parse])
    rows = ProxySourceManager(name).fetch_all()
    row = next(item for item in rows if item["proxy"] == "8.8.8.8:8080")
    assert row["source"] == name
    assert row["port"] == "8080"
    assert row["code"] == ("" if source.parse == str.splitlines else "US")
    assert len(rows) == (2 if name in ("geonode", "free-proxy-list") else 1)


def test_current_table_with_nested_port_and_old_split_columns():
    rows = list(candidates(feeds.free_proxy_list(HTML), "free-proxy-list"))
    assert [row["proxy"] for row in rows] == ["1.1.1.1:80", "8.8.8.8:8080"]
    assert rows[0]["anonymity"] == "Elite"
    assert rows[0]["country"] == "Australia"


@pytest.mark.parametrize(
    "bad",
    [
        {},
        None,
        False,
        {"ip": "8.8.8.8", "port": False},
        {"proxy": []},
        "1.2.3.4",
        "8.8.8.8:0",
        "8.8.8.8:65536",
        "999.1.1.1:88",
        "localhost:8080",
        "https://8.8.8.8:80",
        "http://user:pass@8.8.8.8:80",
        "socks5://8.8.8.8:8080",
        "8.8.8.8:80/path",
        "127.0.0.1:8080",
        "10.0.0.1:80",
        "172.16.0.1:80",
        "192.168.0.1:80",
        "169.254.169.254:80",
        "100.64.0.1:80",
        "224.0.0.1:80",
        "255.255.255.255:80",
        "0.0.0.0:80",
        "8.8.8.8:80\r\nHost: other",
    ],
)
def test_untrusted_rows_are_never_contacted(bad):
    assert normalize(bad, "feed") is None


def test_untrusted_labels():
    row = normalize({"proxy": "8.8.8.8:80", "country": "=1+1", "anonymity": "US\x1b[31m"}, "feed")
    assert row["anonymity"] == "unknown" and row["country"] == ""
    assert normalize("169.254.169.254:80", "input") is None


def test_concurrent_round_robin_deduplicates_before_limit(monkeypatch):
    barrier = threading.Barrier(2, timeout=3)

    def download(url, context):
        barrier.wait()
        if "monosans" in url:
            return "8.8.8.8:80\n8.8.8.8:80\n1.1.1.1:80\n"
        return "9.9.9.9:88\n8.8.8.8:80\n8.8.4.4:99"

    monkeypatch.setattr(manager, "_download", download)
    sources = ProxySourceManager(["monosans", "dahono", "dahono"])
    assert [r["ip"] for r in sources.fetch_all(3)] == ["8.8.8.8", "9.9.9.9", "1.1.1.1"]
    assert len(sources.fetch_all(None)) == 4


def test_filter_before_limit_skips_plain_feeds(monkeypatch):
    def download(url, context):
        assert url == SOURCES["geonode"].url
        return GEO

    monkeypatch.setattr(manager, "_download", download)
    manager_obj = ProxySourceManager(["geonode", "monosans"])
    assert manager_obj.fetch_all(1, country="de")[0]["proxy"] == "9.9.9.9:88"
    assert not manager_obj.fetch_all(1, country="FR")
    assert not manager_obj.results[0].error


@pytest.mark.parametrize(
    "failure", ["garbage", "{}", '{"data":[]}', '{"data":{}}', TimeoutError("timeout")]
)
def test_source_failures_are_isolated(failure, monkeypatch):
    def download(url, context):
        if "monosans" in url:
            return PLAIN
        if isinstance(failure, Exception):
            raise failure
        return failure

    monkeypatch.setattr(manager, "_download", download)
    collector = ProxySourceManager(["geonode", "monosans"])
    assert collector.fetch_all()[0]["proxy"] == "8.8.8.8:8080"
    assert collector.results[0].error


@pytest.mark.parametrize(
    ("status", "body"), [(429, b""), (302, b""), (200, b"x" * (manager.MAX_BYTES + 1))]
)
def test_download_bounds_and_no_redirects(monkeypatch, status, body):
    connection = MagicMock()
    response = connection.getresponse.return_value.__enter__.return_value
    response.status, response.read.return_value = status, body
    monkeypatch.setattr(manager, "HTTPSConnection", lambda *args, **kwargs: connection)
    assert not ProxySourceManager("geonode").fetch_all()
    connection.request.assert_called_once()
    connection.close.assert_called_once()
    if status == 200:
        response.read.assert_called_once_with(manager.MAX_BYTES + 1)


def test_source_selection():
    assert set(DEFAULT_SOURCES) <= SOURCES.keys()
    assert tuple(SOURCES) == ProxySourceManager("all").sources
    with pytest.raises(ValueError):
        ProxySourceManager("typo")
    with pytest.raises(ValueError):
        ProxySourceManager([])
    with pytest.raises(ValueError):
        ProxySourceManager().fetch_all(0)
    with pytest.raises(ValueError):
        ProxySourceManager("monosans").fetch_all(country="US")
