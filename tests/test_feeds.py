"""Feed regressions use miniature examples of the published formats."""

import json
import ssl
import threading
import time
from http.client import HTTPResponse
from io import BytesIO
from socketserver import StreamRequestHandler, TCPServer
from unittest.mock import MagicMock

import pytest
import trustme

from fastProxy import ProxySourceManager, transport
from fastProxy.candidates import candidates, normalize
from fastProxy.proxy_sources import DEFAULT_SOURCES, SOURCES, feeds, manager
from fastProxy.transport import read_bounded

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
    socks = name == "proxifly-socks5"
    text = "socks5://8.8.8.8:8080" if socks else SAMPLES[source.parse]
    monkeypatch.setattr(manager, "_download", lambda url, context: text)
    rows = ProxySourceManager(name).fetch_all()
    expected = "socks5h://8.8.8.8:8080" if socks else "8.8.8.8:8080"
    row = next(item for item in rows if item["proxy"] == expected)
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

    monkeypatch.setattr(manager, "_download", lambda url, context: '{"data":[]}')
    assert not manager_obj.fetch_all(1, country="FR")
    assert manager_obj.results[0].error == "empty_feed"


@pytest.mark.parametrize(
    ("failure", "code"),
    [
        ("garbage", "invalid_feed"),
        ("{}", "invalid_feed"),
        ('{"data":[]}', "empty_feed"),
        ('{"data":{}}', "invalid_feed"),
        (TimeoutError("private diagnostics"), "timeout"),
        (ssl.SSLError("private diagnostics"), "tls"),
        (OSError("private diagnostics"), "network"),
        (ValueError("private diagnostics"), "invalid_response"),
    ],
)
def test_source_failures_are_isolated(failure, code, monkeypatch, caplog):
    def download(url, context):
        if "monosans" in url:
            return PLAIN
        if isinstance(failure, Exception):
            raise failure
        return failure

    monkeypatch.setattr(manager, "_download", download)
    collector = ProxySourceManager(["geonode", "monosans"])
    assert collector.fetch_all()[0]["proxy"] == "8.8.8.8:8080"
    assert collector.results[0].error == code
    assert not caplog.records


def test_malformed_html_isolated_on_legacy_parsers(monkeypatch):
    def malformed(self, text):
        raise NotImplementedError("subclasses of ParserBase must override error()")

    monkeypatch.setattr(feeds._Table, "feed", malformed)
    monkeypatch.setattr(manager, "_download", lambda *args: PLAIN)
    collector = ProxySourceManager(["free-proxy-list", "monosans"])
    assert collector.fetch_all()[0]["proxy"] == "8.8.8.8:8080"
    assert collector.results[0].error == "invalid_feed"


@pytest.mark.parametrize(
    ("status", "body", "error"),
    [
        (200, GEO.encode("utf-8-sig"), ""),
        (429, b"", "http_429"),
        (302, b"", "http_302"),
        (200, b"x" * (manager.MAX_BYTES + 1), "invalid_response"),
    ],
)
def test_download_bounds_and_no_redirects(monkeypatch, status, body, error):
    connection = MagicMock()
    response = connection.getresponse.return_value.__enter__.return_value
    response.status, response.read.return_value = status, body
    response.headers.defects = []
    response.getheader.return_value = None
    monkeypatch.setattr(manager, "HTTPSConnection", lambda *args, **kwargs: connection)
    collector = ProxySourceManager("geonode")
    rows = collector.fetch_all()
    assert len(rows) == (0 if error else 2)
    assert collector.results[0].error == error
    connection.request.assert_called_once()
    connection.close.assert_called_once()
    if status == 200:
        response.read.assert_called_once_with(manager.MAX_BYTES + 1)


def test_source_selection():
    assert set(DEFAULT_SOURCES) <= SOURCES.keys()
    assert "proxifly-socks5" not in DEFAULT_SOURCES
    assert tuple(n for n in SOURCES if n != "proxifly-socks5") == ProxySourceManager("all").sources
    with pytest.raises(ValueError):
        ProxySourceManager("typo")
    with pytest.raises(ValueError):
        ProxySourceManager([])
    with pytest.raises(ValueError):
        ProxySourceManager().fetch_all(0)
    with pytest.raises(ValueError):
        ProxySourceManager("monosans").fetch_all(country="US")


def response_from_bytes(wire):
    sock = MagicMock()
    sock.makefile.return_value = BytesIO(b"HTTP/1.1 200 OK\r\n" + wire)
    response = HTTPResponse(sock)
    response.begin()
    return response


@pytest.mark.parametrize(
    "wire",
    [
        b"Content-Length: 4\r\n\r\nabc",
        b"Content-Length: x\r\n\r\nabc",
        b"Content-Length: -1\r\n\r\nabc",
        b"Content-Length: +3\r\n\r\nabc",
        b"Content-Length: 0_3\r\n\r\nabc",
        b"Content-Length: 3\r\nContent-Length: 4\r\n\r\nabc",
        b"Content-Length: 3\r\nTransfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n0\r\n\r\n",
        b"Content-Length: 17\r\n\r\nabc",
        b"Transfer-Encoding: gzip\r\n\r\nabc",
        b"Content-Encoding: gzip\r\n\r\nabc",
        b"Transfer-Encoding: chunked\r\n\r\n3\r\nabc\r\n",
        b"\r\n" + b"x" * 17,
    ],
)
def test_bounded_read_rejects_invalid_framing_and_overflow(wire):
    with response_from_bytes(wire) as response, pytest.raises(ValueError):
        read_bounded(response, 16)


@pytest.mark.parametrize(
    "wire",
    [
        b"Content-Length: 3\r\n\r\nabc",
        b"Transfer-Encoding: chunked\r\n\r\n1\r\na\r\n2\r\nbc\r\n0\r\n\r\n",
        b"Connection: close\r\n\r\nabc",
    ],
)
def test_bounded_read_accepts_exact_limit(wire):
    with response_from_bytes(wire) as response:
        assert read_bounded(response, 3) == b"abc"


def test_deadline_rejects_late_connect_and_late_read(monkeypatch):
    clock = iter([10, 2, 11])
    monkeypatch.setattr(transport, "perf_counter", lambda: next(clock))
    with pytest.raises(TimeoutError), transport.deadline(MagicMock(), 10):
        pytest.fail("request started after deadline")
    with pytest.raises(TimeoutError), transport.deadline(MagicMock(), 10):
        pass


def test_trickling_tls_feed_cannot_extend_deadline(monkeypatch):
    server_context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    client_context = ssl.SSLContext(ssl.PROTOCOL_TLS_CLIENT)
    ca = trustme.CA()
    ca.issue_cert("127.0.0.1").configure_cert(server_context)
    ca.configure_trust(client_context)
    started = threading.Event()

    class SlowFeed(StreamRequestHandler):
        def handle(self):
            self.connection.settimeout(2)
            with server_context.wrap_socket(self.connection, server_side=True) as tls:
                with tls.makefile("rb") as stream:
                    while stream.readline().strip():
                        pass
                tls.sendall(b"HTTP/1.1 200 OK\r\nConnection: close\r\n\r\n8.8.8.8:80\n")
                started.set()
                # A complete row is already present. An interrupted read must
                # still be reported as a timeout, even with no Content-Length.
                for _ in range(40):
                    time.sleep(0.08)
                    try:
                        tls.sendall(b" ")
                    except OSError:
                        break

    with TCPServer(("127.0.0.1", 0), SlowFeed) as server:
        server.timeout = 3
        url = f"https://127.0.0.1:{server.server_address[1]}/"
        monkeypatch.setitem(SOURCES, "local", feeds.Source(url))
        # Leave room for the local TLS handshake on hosted Windows runners.
        # A client using only per-read timeouts would wait at least 3.2 seconds.
        monkeypatch.setattr(manager, "FEED_TIMEOUT", 1.2)
        worker = threading.Thread(target=server.handle_request)
        worker.start()
        try:
            result = manager._fetch("local", client_context, None, None)
            assert started.is_set()
            assert result.rows == []
            assert result.error == "timeout"
            assert result.elapsed_ms < 2400
        finally:
            worker.join(4)
            assert not worker.is_alive()


@pytest.mark.parametrize(
    "bad",
    [
        "008.8.8.8:80",
        "127.000.000.001:80",
        "8.8.8.08:443",
        "8.8.8:80",
        "8.8.8.256:80",
        "8.8.8.8.:80",
        "8.8.8.8\0:80",
        "8.8.8.8:80\0",
        "0x7f.0.0.1:80",
        "2130706433:80",
        "８.8.8.8:80",
    ],
)
def test_only_canonical_ipv4_passes_even_for_trusted_input(bad):
    assert normalize(bad, "input") is None
    assert normalize(bad, "feed") is None


def test_country_filter_precedes_duplicate_suppression():
    items = [
        {"proxy": "8.8.8.8:8080", "country": "FR"},
        {"proxy": " HTTP://8.8.8.8:08080 ", "country": "United States", "code": "us"},
        {"ip": "8.8.8.8", "port": 8080, "country": "US"},
    ]
    assert list(candidates(items, "feed", "US")) == [
        {
            "proxy": "8.8.8.8:8080",
            "ip": "8.8.8.8",
            "port": "8080",
            "country": "United States",
            "code": "US",
            "anonymity": "unknown",
            "source": "feed",
        }
    ]


def test_limited_plain_feed_preserves_splitlines_boundaries(monkeypatch):
    separators = (
        "\n",
        "\r",
        "\r\n",
        "\v",
        "\f",
        "\x1c",
        "\x1d",
        "\x1e",
        "\x85",
        "\u2028",
        "\u2029",
    )
    text = "bad\r\n" + "".join(f"8.8.4.4:{i}{sep}" for i, sep in enumerate(separators, 1))
    text += "\n8.8.4.4:80"
    monkeypatch.setattr(manager, "_download", lambda url, context: text)
    collector = ProxySourceManager("monosans")
    assert collector.fetch_all(12) == collector.fetch_all(None)
    assert [row["port"] for row in collector.fetch_all(3)] == ["1", "2", "3"]


def test_html_rows_can_span_chunks_and_small_samples_stop_early(monkeypatch):
    # Place the first endpoint across the first 4096-character boundary.
    text = " " * (4096 - HTML.index("1.1.1.1") - 3) + HTML + " " * 20000
    chunks = []
    original = feeds._Table.feed

    def feed(parser, chunk):
        chunks.append(len(chunk))
        return original(parser, chunk)

    monkeypatch.setattr(feeds._Table, "feed", feed)
    monkeypatch.setattr(manager, "_download", lambda url, context: text)
    collector = ProxySourceManager("free-proxy-list")
    first = collector.fetch_all(1)
    assert [r["proxy"] for r in first] == ["1.1.1.1:80"]
    assert len(chunks) > 1 and sum(chunks) < len(text)
    chunks.clear()
    all_rows = collector.fetch_all(None)
    assert first == all_rows[:1] and len(all_rows) == 2
    assert sum(chunks) == len(text)


@pytest.mark.parametrize("limit", [None, 1, 20])
def test_proxifly_socks_isolation_and_deduplication(limit, monkeypatch):
    text = """http://8.8.4.4:1080
8.8.4.4:1080
socks4://8.8.4.4:1080
socks5://user:pass@8.8.4.4:1080
socks5://127.0.0.1:8888
socks5://169.254.169.254:8080
socks5h://10.0.0.1:80
socks5://8.8.8.8:0
socks5://8.8.8.8:1080
socks5h://8.8.8.8:1080
"""
    monkeypatch.setattr(manager, "_download", lambda *_: text)
    collector = ProxySourceManager("proxifly-socks5")
    rows = collector.fetch_all(limit)
    assert [r["proxy"] for r in rows] == ["socks5h://8.8.8.8:1080"]
    with pytest.raises(ValueError, match="no country data"):
        collector.fetch_all(country="US")


def test_proxifly_both_protocols_same_address(monkeypatch):
    def download(url, context):
        if url.endswith("/http/data.json"):
            return FLY
        assert url.endswith("/socks5/data.txt")
        return "socks5://8.8.8.8:8080"

    monkeypatch.setattr(manager, "_download", download)
    collector = ProxySourceManager(["proxifly", "proxifly-socks5"])
    assert [r["proxy"] for r in collector.fetch_all()] == ["8.8.8.8:8080", "socks5h://8.8.8.8:8080"]
    assert [r["source"] for r in collector.fetch_all(country="US")] == ["proxifly"]
