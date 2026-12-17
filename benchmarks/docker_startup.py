"""Measure fresh CLI processes inside offline runtime containers, excluding Docker startup."""

import json
import os
import ssl
import statistics
import subprocess
import sys
import tempfile
import threading
import time
from pathlib import Path
from socketserver import TCPServer

from benchmark import Proxy


def measure(entrypoint):
    with TCPServer(("127.0.0.1", 0), Proxy) as server:
        server.context = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
        server.context.load_cert_chain("/tls/chain.pem", "/tls/key.pem")
        server.delay, server.reject = 0, False
        thread = threading.Thread(target=server.serve_forever, args=(0.02,), daemon=True)
        thread.start()
        address = f"127.0.0.1:{server.server_address[1]}"
        env = dict(os.environ, SSL_CERT_FILE="/tls/ca.pem")
        try:
            for flags in (["--help"], ["--input", "-"]):
                timings = []
                for _ in range(10):
                    start = time.perf_counter_ns()
                    output = subprocess.check_output(
                        [*entrypoint, *flags], input=address.encode(), env=env, timeout=10
                    )
                    timings.append((time.perf_counter_ns() - start) / 1e6)
                    if "--input" in flags:
                        assert output.strip() == f"http://{address}".encode()
                print(*flags, round(statistics.median(timings[1:]), 2), "ms")
        finally:
            server.shutdown()
            thread.join()


def compare(images):
    import trustme

    with tempfile.TemporaryDirectory() as temp:
        ca = trustme.CA()
        cert = ca.issue_cert("api.ipify.org")
        fixtures = Path(temp, "tls")
        fixtures.mkdir(mode=0o755)
        # The non-root process only has read access to these throwaway test fixtures.
        for name, blob in (
            ("chain", cert.cert_chain_pems[0]),
            ("key", cert.private_key_pem),
            ("ca", ca.cert_pem),
        ):
            path = fixtures / (name + ".pem")
            blob.write_to_path(path)
            path.chmod(0o644)
        for image in images:
            info = json.loads(subprocess.check_output(["docker", "image", "inspect", image]))[0]
            print(image, info["Size"], "bytes", flush=True)
            subprocess.run(
                [
                    "docker",
                    "run",
                    "--rm",
                    "--network",
                    "none",
                    "--read-only",
                    "-v",
                    f"{fixtures}:/tls:ro",
                    "-v",
                    f"{Path(__file__).resolve().parent}:/bench:ro",
                    "--entrypoint",
                    "python",
                    image,
                    "/bench/docker_startup.py",
                    "--inside",
                    *info["Config"]["Entrypoint"],
                ],
                check=True,
            )


if __name__ == "__main__":
    if sys.argv[1:2] == ["--inside"]:
        measure(sys.argv[2:])
    elif len(sys.argv) == 3:
        compare(sys.argv[1:])
    else:
        sys.exit("Usage: python benchmarks/docker_startup.py BASELINE_IMAGE CURRENT_IMAGE")
