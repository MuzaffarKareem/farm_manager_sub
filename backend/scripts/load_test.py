"""Small load test for a running server (M10). Standard library only.

    python scripts/load_test.py --base https://host.example --farms 20 --seconds 60 --workers 20

Each farm is one host name (``--hosts a.example,b.example,...`` or ``--farms N`` with
``--suffix farms.example.com`` and addresses ``loadNN.<suffix>``). The script signs in as the
user given in the environment (LOAD_USER, LOAD_PASSWORD; the same test user on every farm; use a
disposable test farm set, never real farms), then reads ``/api/auth/me/`` and ``/api/auth/farm/``
as fast as it can and reports requests per second and the 50th, 95th and 99th percentile in
milliseconds. It only reads, so it changes no data. Record the numbers in the launch report."""

from __future__ import annotations

import argparse
import http.cookiejar
import json
import os
import threading
import time
import urllib.request
from statistics import quantiles

PATHS = ["/api/auth/me/", "/api/auth/farm/"]


def session(base: str, host: str, user: str, password: str) -> urllib.request.OpenerDirector:
    jar = http.cookiejar.CookieJar()
    opener = urllib.request.build_opener(urllib.request.HTTPCookieProcessor(jar))
    opener.addheaders = [("Host", host)]
    opener.open(base + "/api/auth/csrf/").read()
    token = next((c.value or "" for c in jar if c.name == "csrftoken"), "")
    body = json.dumps({"username": user, "password": password}).encode()
    req = urllib.request.Request(base + "/api/auth/login/", body, method="POST")
    req.add_header("Content-Type", "application/json")
    req.add_header("X-CSRFToken", token)
    req.add_header("Host", host)
    opener.open(req).read()
    return opener


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", required=True)
    ap.add_argument("--hosts", default="")
    ap.add_argument("--farms", type=int, default=20)
    ap.add_argument("--suffix", default="")
    ap.add_argument("--seconds", type=int, default=60)
    ap.add_argument("--workers", type=int, default=20)
    a = ap.parse_args()
    user, password = os.environ["LOAD_USER"], os.environ["LOAD_PASSWORD"]
    hosts = [h for h in a.hosts.split(",") if h] or [
        f"load{i:02d}.{a.suffix}" for i in range(1, a.farms + 1)
    ]
    sessions = [(h, session(a.base, h, user, password)) for h in hosts]
    times: list[float] = []
    errors = 0
    lock = threading.Lock()
    stop = time.time() + a.seconds

    def work(n: int) -> None:
        nonlocal errors
        i = 0
        while time.time() < stop:
            host, op = sessions[(n + i) % len(sessions)]
            i += 1
            t = time.perf_counter()
            try:
                op.open(a.base + PATHS[i % 2]).read()
                ok = True
            except Exception:
                ok = False
            ms = (time.perf_counter() - t) * 1000
            with lock:
                times.append(ms)
                errors += 0 if ok else 1

    threads = [threading.Thread(target=work, args=(n,)) for n in range(a.workers)]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    q = quantiles(times, n=100) if len(times) > 100 else [max(times or [0])] * 99
    print(f"farms={len(hosts)} workers={a.workers} requests={len(times)} errors={errors}")
    print(
        f"rate={len(times) / a.seconds:.0f}/s p50={q[49]:.0f}ms p95={q[94]:.0f}ms p99={q[98]:.0f}ms"
    )


if __name__ == "__main__":
    main()
