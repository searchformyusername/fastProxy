"""Measure imports, peak process memory and loopback checks on a checkout."""

import json
import os
import pathlib
import ssl
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from contextlib import ExitStack
from socketserver import StreamRequestHandler, TCPServer


class Proxy(StreamRequestHandler):
    """Emulate the original HTTP check and a TLS origin behind CONNECT."""

    def handle(self):
        self.connection.settimeout(5)
        request = self.rfile.readline()
        while self.rfile.readline().strip():
            pass
        if request.startswith(b"CONNECT api.ipify.org:443 "):
            if self.server.reject:
                self.wfile.write(b"HTTP/1.1 407 Proxy Authentication Required\r\n\r\n")
                return
            self.wfile.write(b"HTTP/1.1 200 Connection established\r\n\r\n")
            with self.server.context.wrap_socket(self.connection, server_side=True) as tls:
                with tls.makefile("rb") as stream:
                    assert stream.readline().startswith(b"GET /?format=json ")
                    while stream.readline().strip():
                        pass
                self.reply(tls)
        else:
            assert request.startswith(b"GET http://httpbin.org/ip ")
            self.reply(self.connection)

    def reply(self, conn):
        if self.server.delay:
            time.sleep(self.server.delay)
        body = b'{"ip":"1.1.1.1","origin":"1.1.1.1"}'
        conn.sendall(
            b"HTTP/1.1 200 OK\r\nConnection: close\r\nContent-Length: %d\r\n\r\n" % len(body) + body
        )


def loopback_servers(stack, *, delay=0.025, reject=False):
    import trustme

    # Only the test client trusts this throwaway CA.
    ca = trustme.CA()
    ctx = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    ca.issue_cert("api.ipify.org").configure_cert(ctx)
    cert = stack.enter_context(ca.cert_pem.tempfile())
    proxies = []
    for _ in range(32):
        server = stack.enter_context(TCPServer(("127.0.0.1", 0), Proxy))
        server.context = ctx
        server.reject, server.delay = reject, delay
        threading.Thread(target=server.serve_forever, args=(0.01,), daemon=True).start()
        stack.callback(server.shutdown)
        proxies.append(dict(ip="127.0.0.1", port=str(server.server_address[1]), https=False))
    return proxies, cert


def main():
    checkout = pathlib.Path(sys.argv[1]).resolve()
    python = str(pathlib.Path(sys.argv[2]).absolute())
    env = dict(os.environ, PYTHONPATH=str(checkout), NO_PROXY="*", no_proxy="*")
    if not (checkout / "fastProxy" / "__init__.py").exists():
        raise ValueError("Expected the fastProxy repository root")
    with tempfile.TemporaryDirectory() as workdir, ExitStack() as stack:
        proxies, env["SSL_CERT_FILE"] = loopback_servers(stack)

        def run(code):
            return json.loads(subprocess.check_output([python, "-c", code], env=env, cwd=workdir))

        print("Interpreter:", run("import sys,json;print(json.dumps(sys.version.split()[0]))"))
        imports = [
            run("""import time
start = time.perf_counter()
import fastProxy
elapsed = time.perf_counter() - start
import resource, json
print(json.dumps([elapsed * 1000, resource.getrusage(resource.RUSAGE_SELF).ru_maxrss]))
""")
            for _ in range(11)
        ]
        print(
            "Import median (ms), process peak RSS (native units):",
            *map(statistics.median, zip(*imports)),
        )
        for workers in (1, 8):
            results = run(f"""
import logging,time,json
logging.disable(logging.CRITICAL)
import fastProxy
items = {proxies!r}
times = []
for _ in range(6):
    start = time.perf_counter()
    rows = fastProxy.fetch_proxies(c={workers}, t=3, g=False, a=False, proxies=items, max_proxies=len(items))
    times.append(time.perf_counter() - start)
    assert set(row["proxy"] for row in rows) == set("127.0.0.1:" + item["port"] for item in items)
print(json.dumps(times[1:]))
""")
            print(f"{workers} workers: median {statistics.median(results):.4f} s", results)


if __name__ == "__main__":
    main()
