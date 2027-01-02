"""Fetch one pinned public object into the staging subPath only."""
import fcntl
import http.client
import ipaddress
import json
import os
import shutil
import socket
import ssl
import stat
import time
from pathlib import Path
from urllib.parse import urlsplit

PIN = json.loads(Path("/code/model.json").read_bytes())
HUB, CDN = "huggingface.co", "us.aws.cdn.hf.co"
PATH = "/{repo}/resolve/{revision}/{filename}".format(**PIN)
SIZE = PIN["bytes"]
SPAN = 512 << 20


def require(ok, message):
    if not ok:
        raise SystemExit(message)


def request(host, path, start, end):
    ips = [r[4][0] for r in socket.getaddrinfo(host, 443, socket.AF_INET, socket.SOCK_STREAM)]
    require(ips and all(ipaddress.IPv4Address(ip).is_global for ip in ips), "Non-public IP")
    conn = http.client.HTTPSConnection(host, timeout=45, context=ssl.create_default_context())
    # Dial the checked address once, keeping TLS hostname verification and SNI.
    conn._create_connection = lambda *_: socket.create_connection((ips[0], 443), 45)
    conn.request("GET", path, headers={
        "User-Agent": "elli-model-fetch/1", "Accept-Encoding": "identity",
        "Range": f"bytes={start}-{end}", "Connection": "close",
    })
    return conn.getresponse()


def transfer(out, start, end):
    with request(HUB, PATH, start, end) as res:
        require(res.status == 302, f"Hub HTTP {res.status}")
        require(res.getheader("X-Linked-Size") == str(SIZE)
                and res.getheader("X-Linked-Etag", "").strip('"') == PIN["sha256"],
                "Hub metadata differs from pin")
        dest = urlsplit(res.getheader("Location", ""))
        require(dest.scheme == "https" and dest.netloc in (CDN, CDN + ":443")
                and dest.path.startswith("/") and not dest.fragment, "Unexpected redirect")
    with request(CDN, dest.path + "?" + dest.query, start, end) as res:
        require(res.status == 206, f"CDN HTTP {res.status}")
        require(res.getheader("Content-Range") == f"bytes {start}-{end}/{SIZE}"
                and res.getheader("Content-Encoding", "identity") == "identity",
                "Unexpected range or encoding")
        left = end - start + 1
        while left:
            chunk = res.read(min(left, 4 << 20))
            if not chunk:
                raise EOFError
            out.write(chunk)
            left -= len(chunk)
        require(not res.read(1), "Excess range data")


def main():
    os.chdir("/stage")
    fd = os.open("payload", os.O_WRONLY | os.O_APPEND | os.O_CREAT |
                 os.O_NOFOLLOW | os.O_NONBLOCK, 0o640)
    with os.fdopen(fd, "ab") as out:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        s = os.fstat(fd)
        require(stat.S_ISREG(s.st_mode) and s.st_nlink == 1 and s.st_uid == os.getuid()
                and s.st_size <= SIZE, "Invalid staging file")
        os.fchmod(fd, 0o640)
        require(shutil.disk_usage(".").free >= 2 * SIZE - s.st_size + (2 << 30),
                "Need room for staging, offline copy and 2 GiB reserve")
        while out.tell() < SIZE:
            start = out.tell()
            end = min(start + SPAN, SIZE) - 1
            for attempt in range(5):
                try:
                    transfer(out, out.tell(), end)
                    break
                except (OSError, http.client.HTTPException, EOFError) as exc:
                    # Neither exception text nor the signed redirect belongs in logs.
                    if attempt == 4 or out.tell() > end:
                        raise SystemExit(type(exc).__name__) from None
                    print("Retry", type(exc).__name__)
                    time.sleep(2 ** (attempt + 1))
            out.flush()
            os.fsync(fd)
            print("Staged bytes", out.tell(), "of", SIZE)
    print("Staging complete. Offline verification required.")


if __name__ == "__main__":
    try:
        main()
    except Exception as exc:
        raise SystemExit("Fetch stopped " + type(exc).__name__) from None
