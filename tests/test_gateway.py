"""Provider configuration is local, explicit and independent of public feeds."""

from base64 import b64encode

import pytest

from fastProxy.gateway import PROVIDERS, Gateway


@pytest.fixture(autouse=True)
def clear_settings(monkeypatch):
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


@pytest.mark.parametrize("name", [*PROVIDERS, "unknown", None])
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
