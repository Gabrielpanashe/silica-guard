"""A throwaway echo service, to settle one question about Render's proxy.

It answers: **does Render append the caller's address to `X-Forwarded-For`, or
replace the header, and how many entries does Render itself contribute?**

Render does not document this. Four documentation pages and `llms.txt` say
nothing about append-versus-replace, the hop count, or any non-spoofable
alternative header. `backend/services/client_address.py` is written so that it
does not need the answer to be *safe* -- taking the entry from the right is
correct whether Render appends or replaces -- but it does need the answer to
know whether the hop count is **one**.

DELIBERATELY DEPENDENCY-FREE AND SECRET-FREE
--------------------------------------------
The standard library only: no FastAPI, no SQLAlchemy, no `requirements.txt`.
It reads no environment variable except `PORT`, opens no database, and imports
nothing from `backend/`. A throwaway service that holds nothing cannot leak
anything when somebody forgets to delete it -- and somebody always forgets.

It echoes **request metadata only**. It never reads a request body, so there
is nothing a caller could post into it that comes back out.
"""

from __future__ import annotations

import json
import os
from http.server import BaseHTTPRequestHandler, HTTPServer


class Probe(BaseHTTPRequestHandler):
    # Quieter than the default, which prints the peer address per request.
    def log_message(self, fmt, *args):  # noqa: A003
        pass

    def do_GET(self) -> None:  # noqa: N802
        forwarded = self.headers.get_all("X-Forwarded-For") or []
        chain = [
            part.strip()
            for value in forwarded
            for part in value.split(",")
            if part.strip()
        ]
        body = json.dumps(
            {
                "path": self.path,
                # Every occurrence, unjoined, so a second header is visible as
                # a second header rather than hidden by flattening.
                "x_forwarded_for_headers": list(forwarded),
                "chain_in_order": chain,
                "chain_length": len(chain),
                "rightmost": chain[-1] if chain else None,
                "leftmost": chain[0] if chain else None,
                # The TCP peer as this process sees it. With Render in front
                # this is the load balancer, not the caller.
                "socket_peer": self.client_address[0],
                # Any header a CDN might add instead. Present means there is
                # another layer in front of Render.
                "other_client_headers": {
                    name: self.headers.get(name)
                    for name in (
                        "True-Client-IP",
                        "CF-Connecting-IP",
                        "X-Real-IP",
                        "Fly-Client-IP",
                        "X-Forwarded-Proto",
                        "X-Forwarded-Host",
                    )
                    if self.headers.get(name) is not None
                },
            },
            indent=2,
        ).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)


if __name__ == "__main__":
    port = int(os.getenv("PORT", "8000"))
    HTTPServer(("0.0.0.0", port), Probe).serve_forever()
