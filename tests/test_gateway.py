"""Provider configuration is local, explicit and independent of public feeds."""

from base64 import b64encode

import pytest

from fastProxy.gateway import PROVIDERS, Gateway


@pytest.fixture(autouse=True)
def clear_settings(monkeypatch):
    for field in ("TOR_SOCKS_PORT", "FIXIE_URL", "QUOTAGUARDSTATIC_URL"):
        monkeypatch.delenv(field, raising=False)
    for provider in PROVIDERS:
        prefix = "FASTPROXY" if provider == "custom" else provider.upper()
        for field in ("HOST", "PORT", "USERNAME", "PASSWORD"):
            monkeypatch.delenv(f"{prefix}_{field}", raising=False)


@pytest.mark.parametrize(
    ("name", "host", "port"),
    [
        ("proxyfield", "gate.proxyfield.io", 7000),
        ("oxylabs", "pr.oxylabs.io", 7777),
        ("iproyal", "geo.iproyal.com", 12321),
    ],
)
def test_preset_uses_fixed_destination_and_verbatim_credentials(monkeypatch, name, host, port):
    prefix = name.upper()
    monkeypatch.setenv(f"{prefix}_HOST", "unrelated.test")
    monkeypatch.setenv(f"{prefix}_PORT", "80")
    monkeypatch.setenv(f"{prefix}_USERNAME", "customer-test-country-us")
    monkeypatch.setenv(f"{prefix}_PASSWORD", "secret")
    gateway = Gateway.from_env(name)
    assert (gateway.name, gateway.host, gateway.port) == (name, host, port)
    assert gateway.authorization() == b"Basic " + b64encode(b"customer-test-country-us:secret")
    assert "customer-test" not in repr(gateway)
    assert "secret" not in str(gateway)


def test_webshare_dashboard_endpoint_and_raw_credentials(monkeypatch):
    monkeypatch.setenv("WEBSHARE_HOST", "proxy.test")
    monkeypatch.setenv("WEBSHARE_PORT", "9000")
    monkeypatch.setenv("WEBSHARE_USERNAME", "a+b@c")
    monkeypatch.setenv("WEBSHARE_PASSWORD", "p%23:/?# é")
    gateway = Gateway.from_env("webshare")
    url = "http://a%2Bb%40c:p%2523%3A%2F%3F%23%20%C3%A9@proxy.test:9000"
    assert gateway.as_requests() == {"http": url, "https": url}
    assert gateway.authorization() == b"Basic " + b64encode("a+b@c:p%23:/?# é".encode("latin-1"))


def test_custom_allows_explicit_no_auth_but_never_partial_credentials(monkeypatch):
    monkeypatch.setenv("FASTPROXY_HOST", "127.0.0.1")
    monkeypatch.setenv("FASTPROXY_PORT", "8123")
    gateway = Gateway.from_env("custom")
    assert gateway.authorization() == b""
    assert gateway.as_requests() == dict.fromkeys(("http", "https"), "http://127.0.0.1:8123")
    monkeypatch.setenv("FASTPROXY_USERNAME", "user")
    with pytest.raises(ValueError, match="FASTPROXY_PASSWORD"):
        Gateway.from_env("custom")
    monkeypatch.setenv("FASTPROXY_PASSWORD", "pass")
    assert Gateway.from_env("custom").as_requests()["https"] == "http://user:pass@127.0.0.1:8123"


def test_named_ipv6_endpoint():
    gateway = Gateway("::1", 8080, name="office-2")
    assert gateway.name == "office-2"
    assert gateway.as_requests()["http"] == "http://[::1]:8080"


def test_gateway_cannot_be_retargeted_after_selection():
    gateway = Gateway("proxy.test", 80, username="login", password="secret")
    with pytest.raises(AttributeError):
        gateway.host = "unverified.test"
    assert gateway.as_requests()["https"].endswith("@proxy.test:80")


@pytest.mark.parametrize(
    "name", [*(name for name in PROVIDERS if name not in ("tor", "mullvad")), "unknown", None]
)
def test_unconfigured_provider_never_uses_ambient_proxy(monkeypatch, name):
    monkeypatch.setenv("HTTP_PROXY", "http://proxy.test:8181")
    monkeypatch.setenv("HTTPS_PROXY", "http://proxy.test:8181")
    with pytest.raises(ValueError):
        Gateway.from_env(name)


def test_webshare_requires_dashboard_and_credentials(monkeypatch):
    monkeypatch.setenv("WEBSHARE_HOST", "proxy.test")
    monkeypatch.setenv("WEBSHARE_PORT", " 123")
    with pytest.raises(ValueError, match="WEBSHARE_PORT"):
        Gateway.from_env("webshare")
    monkeypatch.setenv("WEBSHARE_PORT", "123")
    with pytest.raises(ValueError, match="WEBSHARE_USERNAME"):
        Gateway.from_env("webshare")


@pytest.mark.parametrize(
    "host",
    [
        None,
        "",
        "host:123",
        "http://secret@example.test",
        "a/b",
        "a#b",
        "a?b",
        "host\r\nHeader",
        "a..b",
        "-bad.test",
        "a" * 64,
        "1.2.3.999",
        "fe80::1%en0",
    ],
)
def test_reject_invalid_hosts(host):
    with pytest.raises(ValueError, match="host") as caught:
        Gateway(host, 80)
    assert "secret" not in str(caught.value)


@pytest.mark.parametrize("port", [None, "80", 0, True, 65536])
def test_reject_invalid_ports(port):
    with pytest.raises(ValueError, match="port"):
        Gateway("localhost", port)


@pytest.mark.parametrize(
    "options",
    [
        {"name": "secret\n"},
        {"username": "secret"},
        {"password": "secret"},
        {"username": "", "password": "secret"},
        {"username": "secret", "password": ""},
        {"username": "secret:", "password": "ok"},
        {"username": "secret", "password": "x\r\n"},
        {"username": "secret", "password": "雪"},
    ],
)
def test_reject_malformed_values_without_disclosure(options):
    with pytest.raises(ValueError) as caught:
        Gateway("proxy.test", 80, **options)
    assert "secret" not in repr(caught.value)


@pytest.mark.parametrize(
    "name,host,http,socks",
    [
        ("iproyal", "geo.iproyal.com", 12321, 32325),
        ("proxyfield", "gate.proxyfield.io", 7000, 7000),
        ("oxylabs", "pr.oxylabs.io", 7777, 7777),
        ("webshare", "webshare.example", 9012, 9012),
        ("decodo", "gate.decodo.com", 7000, 7000),
        ("rayobyte", "us-east.gw.rayobyte.com", 8000, 1080),
    ],
)
def test_protocol_specific_settings(monkeypatch, name, host, http, socks):
    prefix = name.upper()
    monkeypatch.setenv("WEBSHARE_HOST", "webshare.example")
    monkeypatch.setenv("WEBSHARE_PORT", "9012")
    monkeypatch.setenv(prefix + "_USERNAME", "alice")
    monkeypatch.setenv(prefix + "_PASSWORD", "p@ss")
    gateway = Gateway.from_env(name)
    assert gateway.as_requests()["http"] == f"http://alice:p%40ss@{host}:{http}"
    gateway = Gateway.from_env(name, protocol="socks5")
    assert gateway.protocol == "socks5"
    assert gateway.as_requests()["https"] == f"socks5h://alice:p%40ss@{host}:{socks}"
    assert gateway.authorization() == b""
    assert "alice" not in repr(gateway)


def test_tor_and_mullvad_ignore_ambient_credentials(monkeypatch):
    for name, addr in (("tor", "127.0.0.1:9050"), ("mullvad", "10.64.0.1:1080")):
        monkeypatch.setenv(name.upper() + "_HOST", "elsewhere.example")
        monkeypatch.setenv(name.upper() + "_USERNAME", "unused")
        assert Gateway.from_env(name).as_requests()["https"] == "socks5h://" + addr
        with pytest.raises(ValueError):
            Gateway.from_env(name, protocol="http")
    monkeypatch.setenv("TOR_SOCKS_PORT", "9150")
    assert Gateway.from_env("tor").port == 9150
    monkeypatch.setenv("TOR_SOCKS_PORT", "bogus")
    with pytest.raises(ValueError):
        Gateway.from_env("tor")


@pytest.mark.parametrize(
    "provider,key", [("fixie", "FIXIE_URL"), ("quotaguard", "QUOTAGUARDSTATIC_URL")]
)
def test_authenticated_url_environment(monkeypatch, provider, key):
    url = "http://alice:s%2Fcr%40t@corp.example:9293"
    monkeypatch.setenv(key, url)
    gw = Gateway.from_env(provider)
    assert gw.as_requests()["https"] == url
    assert gw.authorization() == b"Basic " + b64encode(b"alice:s/cr@t")
    assert "alice" not in repr(gw)
    with pytest.raises(ValueError):
        Gateway.from_env(provider, protocol="socks5")


@pytest.mark.parametrize(
    "value",
    [
        "http://x:secret@corp.example",
        "http://x:secret@corp.example:443/?foo",
        "http://x:secret@corp.example:443/hello",
        "http://x:secret@corp.example:443#frag",
        "http://x:secret@corp.example:65536",
        "http://x:secret@corp.example:bad",
        "http://x:secret@corp.example:80@another:88",
        "http://x:secret%aZ@corp.example:80",
        "http://x:secret%ff@corp.example:80",
        "http://x:secret\n@corp.example:80",
        "socks5://x:secret@corp.example:80",
        "http://secret@corp.example:80",
        "http://x:secret@[::1:80",
    ],
)
def test_unsafe_provider_url_errors_are_redacted(monkeypatch, value):
    monkeypatch.setenv("FIXIE_URL", value)
    with pytest.raises(ValueError) as error:
        Gateway.from_env("fixie")
    assert "secret" not in str(error.value)


def test_socks_lengths_are_measured_in_bytes():
    gw = Gateway("proxy.test", 1080, protocol="socks5", username="u" * 255, password="é")
    assert gw._socks_auth() == b"\x01\xff" + b"u" * 255 + b"\x02\xc3\xa9"
    with pytest.raises(ValueError, match="255 bytes"):
        Gateway("proxy.test", 1080, protocol="socks5", username="x", password="é" * 128)
    with pytest.raises(ValueError, match="protocol"):
        Gateway("proxy.test", 1080, protocol="ftp")
    with pytest.raises(ValueError, match="require socks5"):
        Gateway("proxy.test", 1080, name="tor")
