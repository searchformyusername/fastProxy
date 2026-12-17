import csv
import io
import json
import subprocess
import sys
from pathlib import Path

import pytest

from fastProxy import cli, printer
from fastProxy import fastProxy as core
from fastProxy.proxy_sources import manager


@pytest.fixture
def checked(monkeypatch, tmp_path):
    monkeypatch.chdir(tmp_path)

    def check(row, timeout, context):
        return {**row, "latency_ms": 3.5, "type": "https"}

    monkeypatch.setattr(core, "_check", check)


def test_text_stdin_legacy_flags(checked, monkeypatch, capsys):
    monkeypatch.setattr(sys, "stdin", io.StringIO("bad\n1.1.1.1:80\n9.9.9.9:88\n"))
    assert cli.main(["--input", "-", "--c=1", "--t=1", "--max_proxies=1"]) == 0
    assert capsys.readouterr().out == "http://1.1.1.1:80\n"
    assert not list(Path.cwd().iterdir())


def test_json_and_csv(checked, capsys):
    Path("list.txt").write_text("http://1.1.1.1:8080\n1.1.1.1:8080\n")
    assert cli.main(["-i", "list.txt", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["proxy"] == "1.1.1.1:8080"
    assert cli.main(["-i", "list.txt", "-o", "results/file.csv"]) == 0
    assert not capsys.readouterr().out
    with Path("results/file.csv").open() as stream:
        assert next(csv.DictReader(stream))["latency_ms"] == "3.5"


def test_empty_results(checked, capsys):
    Path("bad").write_text("socks4://1.1.1.1:80")
    assert cli.main(["-i", "bad", "--format", "json"]) == 1
    out, err = capsys.readouterr()
    assert json.loads(out) == []
    assert "No verified" in err
    assert cli.main(["-i", "bad", "-o", "out.json"]) == 1
    assert json.loads(Path("out.json").read_text()) == []


def test_source_report_does_not_check_proxies(monkeypatch, capsys):
    monkeypatch.setattr(manager, "_download", lambda url, ctx: "1.1.1.1:80")
    monkeypatch.setattr(core, "_check", lambda *args: pytest.fail("unexpected check"))
    assert cli.main(["--check-sources", "--source", "monosans", "--source", "dahono"]) == 0
    output = capsys.readouterr().out
    assert "1 distinct" in output and "dahono" in output and "monosans" in output
    monkeypatch.setattr(manager, "_download", lambda url, ctx: "")
    assert cli.main(["--check-sources", "--source", "monosans"]) == 1


def test_default_command(checked, capsys, monkeypatch):
    monkeypatch.setattr(
        manager, "_download", lambda url, ctx: "1.1.1.1:80" if "monosans" in url else ""
    )
    assert cli.main([]) == 0
    assert capsys.readouterr().out == "http://1.1.1.1:80\n"


@pytest.mark.parametrize(
    "args",
    [
        ["--timeout", "-1"],
        ["-i", "missing"],
        ["--source", "unknown"],
        ["--country", "x"],
        ["--input", "-", "--country", "US"],
        ["--check-sources", "-o", "file"],
        ["--source", "all", "--source", "geonode"],
    ],
)
def test_invalid_usage(args):
    with pytest.raises(SystemExit) as exc:
        cli.main(args)
    assert exc.value.code == 2


def test_output_error_surfaced_and_temp_cleaned(checked, monkeypatch):
    Path("output.csv").mkdir()
    monkeypatch.setattr(sys, "stdin", io.StringIO("1.1.1.1:80\n"))
    with pytest.raises(SystemExit) as exc:
        cli.main(["-i", "-", "-o", "output.csv"])
    assert exc.value.code == 2
    assert list(Path.cwd().iterdir()) == [Path.cwd() / "output.csv"]


def test_printer(capsys):
    printer()
    assert not capsys.readouterr().out
    printer([{"proxy": "9.9.9.9:88"}])
    assert capsys.readouterr().out == "http://9.9.9.9:88\n"


@pytest.mark.parametrize("command", [["-m", "fastProxy"], ["cli.py"]])
def test_entrypoints(command):
    result = subprocess.run(
        [sys.executable, *command, "--version"], capture_output=True, text=True, check=True
    )
    assert result.stdout.startswith("fastproxy 2.")
    assert not result.stderr


def test_protect_input_file(checked):
    file = Path("list.txt")
    file.write_text("1.1.1.1:80")
    with pytest.raises(SystemExit) as exc:
        cli.main(["--input", "list.txt", "--output", "./list.txt"])
    assert exc.value.code == 2
    assert file.read_text() == "1.1.1.1:80"


@pytest.mark.parametrize("flag", ["--limit", "--workers", "--timeout"])
def test_no_validation_options_in_health_report(flag):
    with pytest.raises(SystemExit) as exc:
        cli.main(["--check-sources", flag, "2"])
    assert exc.value.code == 2


@pytest.mark.parametrize(
    "extra",
    [
        ["--source", "geonode"],
        ["--input", "-"],
        ["--check-sources"],
        ["--country", "US"],
        ["--format", "csv"],
        ["-a"],
        ["--workers", "2"],
        ["--timeout", "0"],
        [],
    ],
)
def test_provider_config_errors_are_safe(extra, monkeypatch, capsys):
    monkeypatch.delenv("WEBSHARE_PORT", raising=False)
    monkeypatch.setenv("WEBSHARE_PASSWORD", "my_secret")
    with pytest.raises(SystemExit) as error:
        cli.main(["--provider", "webshare", *extra])
    assert error.value.code == 2
    assert "my_secret" not in capsys.readouterr().err


def test_success_with_partial_failures_is_quiet(monkeypatch, capsys):
    from fastProxy.verification import CheckFailed

    def verify(host, *args):
        if host == "8.8.8.8":
            raise CheckFailed("timeout")
        return "9.9.9.9", 1

    def download(url, context):
        if "monosans" in url:
            raise OSError("upstream details")
        return "1.1.1.1:80\n8.8.8.8:80"

    monkeypatch.setattr(manager, "_download", download)
    monkeypatch.setattr(core, "verify", verify)
    assert cli.main(["--source", "monosans", "--source", "dahono"]) == 0
    assert capsys.readouterr() == ("http://1.1.1.1:80\n", "")
    assert cli.main(["--source", "monosans", "--format", "json"]) == 1
    out, err = capsys.readouterr()
    assert json.loads(out) == [] and "sources_unavailable" in err
    assert "upstream details" not in err and "monosans=network" in err


def test_lazy_exports_and_module_compatibility():
    script = """
import sys
import fastProxy
assert "fastProxy.verification" not in sys.modules
assert set(fastProxy.__all__) <= set(dir(fastProxy))
assert fastProxy.fastProxy.fetch_proxies is fastProxy.fetch_proxies
assert "fastProxy.proxy_sources" not in sys.modules
assert fastProxy.fetch_proxies(proxies=[]) == []
assert "fastProxy.proxy_sources" not in sys.modules
assert fastProxy.proxy_sources.ProxySourceManager is fastProxy.ProxySourceManager
assert fastProxy.logger.name == "fastProxy"
assert not hasattr(fastProxy, "unknown")
from fastProxy import *
assert all(globals()[name] is getattr(fastProxy, name) for name in fastProxy.__all__)
"""
    subprocess.run([sys.executable, "-c", script], check=True)


def test_proxifly_socks_health_and_selection(checked, monkeypatch, capsys):
    def download(url, ctx):
        if url.endswith("/socks5/data.txt"):
            return "socks5://8.8.8.8:1080"
        return "1.1.1.1:80" if "monosans" in url else ""

    monkeypatch.setattr(manager, "_download", download)
    assert cli.main(["--check-sources", "--source", "proxifly-socks5"]) == 0
    assert "1 distinct candidates. No proxies tested." in capsys.readouterr().out
    for flags in [[], ["--source", "all"]]:
        assert cli.main(["--check-sources", *flags]) == 1  # Other feeds are empty.
        assert "proxifly-socks5" in capsys.readouterr().out
        assert cli.main(flags) == 0
        assert capsys.readouterr().out == "http://1.1.1.1:80\n"
    assert cli.main(["--source", "proxifly-socks5", "--format", "json"]) == 0
    assert json.loads(capsys.readouterr().out)[0]["proxy"] == "socks5h://8.8.8.8:1080"
