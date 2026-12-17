"""Write complete reports, including empty runs, without leaving partial files."""

from __future__ import annotations

import json
import os

FIELDS = ("proxy", "type", "latency_ms", "code", "country", "anonymity", "source")


def write_rows(rows, stream, fmt):
    if fmt == "json":
        json.dump(rows, stream, indent=2)
        stream.write("\n")
    elif fmt == "csv":
        import csv

        writer = csv.DictWriter(stream, fieldnames=FIELDS, extrasaction="ignore")
        writer.writeheader()
        writer.writerows(rows)
    else:
        for row in rows:
            value = row["proxy"]
            print(value if value.startswith("socks5h://") else "http://" + value, file=stream)


def save_rows(rows, path, fmt):
    from pathlib import Path
    from tempfile import NamedTemporaryFile

    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
    temp = NamedTemporaryFile("w", dir=path.parent, delete=False, newline="", encoding="utf-8")
    try:
        with temp:
            write_rows(rows, temp, fmt)
        os.replace(temp.name, path)
    finally:
        Path(temp.name).unlink(missing_ok=True)
