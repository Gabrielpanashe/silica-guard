"""Ping /api/health on a loop and log the latency. For the morning of a demo.

    python scripts/keep_warm.py                         # localhost
    python scripts/keep_warm.py --url https://...        # a deployed instance

Render's free tier spins an idle service down and takes 30 to 50 seconds to
wake -- measured at 41 seconds on 9 December. In a room with a ministry that
is the whole demonstration. Upgrading the instance is the real fix (see
docs/DEMO_RUNBOOK.md); this keeps a cold one warm until then, and the latency
log is what tells you whether it worked.

Read-only: it calls one unauthenticated health endpoint and writes nothing.
Safe to point at production, unlike anything else in this directory.
"""

from __future__ import annotations

import argparse
import datetime as dt
import time
import urllib.error
import urllib.request


def ping(url: str, timeout: int) -> tuple[bool, float, str]:
    start = time.monotonic()
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            body = response.read(200).decode("utf-8", "replace")
            return response.status == 200, time.monotonic() - start, body
    except (urllib.error.URLError, OSError) as exc:
        return False, time.monotonic() - start, f"{type(exc).__name__}: {exc}"


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--url", default="http://127.0.0.1:8000/api/health")
    parser.add_argument("--every", type=int, default=60, help="seconds between pings")
    parser.add_argument("--timeout", type=int, default=90)
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)

    print(f"warming {args.url} every {args.every}s — Ctrl+C to stop")
    slowest = 0.0
    try:
        while True:
            ok, seconds, body = ping(args.url, args.timeout)
            slowest = max(slowest, seconds)
            stamp = dt.datetime.now().strftime("%H:%M:%S")
            mark = "ok " if ok else "FAIL"
            note = " <-- COLD START" if ok and seconds > 5 else ""
            print(f"{stamp}  {mark}  {seconds:6.2f}s  (worst {slowest:5.2f}s){note}")
            if not ok:
                print(f"          {body[:120]}")
            if args.once:
                return 0 if ok else 1
            time.sleep(args.every)
    except KeyboardInterrupt:
        print(f"\nstopped. worst latency seen: {slowest:.2f}s")
        return 0


if __name__ == "__main__":
    raise SystemExit(main())
