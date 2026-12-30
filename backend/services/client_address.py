"""The one place a caller's network address is derived.

**Why this is a module and not three lines in a router.** A caller address is
used for rate limiting and for nothing else, and getting it wrong is silent:
too trusting and one caller can wear another's identity, too strict and every
caller shares one bucket. One implementation, one set of tests, one place to
change when the deployment changes.

WHAT THE DEPLOYMENT ACTUALLY DOES, READ FROM THE SOURCE
-------------------------------------------------------
Render does not document how its proxy populates `X-Forwarded-For`. Four
documentation pages and `llms.txt` say nothing about append-versus-replace, the
hop count, or any non-spoofable alternative header. So this does not rely on
it.

What *is* verifiable is our own stack, and it was wrong. `scripts/start.py`
called `uvicorn.run()` with no `proxy_headers` argument, and uvicorn defaults
it to `True`. Its `ProxyHeadersMiddleware` then resolves a trust list from
`os.environ.get("FORWARDED_ALLOW_IPS", "127.0.0.1")` (`uvicorn/config.py`), and
Render documents `FORWARDED_ALLOW_IPS=*` as a default environment variable for
Python services. With `*`, uvicorn's `_TrustedHosts.always_trust` is true and
`get_trusted_client_address` returns::

    x_forwarded_for_hosts[0]        # the LEFTMOST value

which is whatever the caller put there. So on production `request.client.host`
was **already the attacker-controlled leftmost value**, and it was not a safe
fallback for anything. Without that variable the trust list is `127.0.0.1`,
Render's proxy is not that, the middleware does nothing, and
`request.client.host` is the *proxy's* address -- identical for every caller,
so the whole world shares one bucket. Both readings are wrong.

`start.py` now passes `proxy_headers=False`, so uvicorn leaves
`scope["client"]` as the real socket peer and this module is the only thing
that interprets the header.

WHY FROM THE RIGHT
------------------
Each proxy in a chain appends the address it saw, so the rightmost entries are
the ones added by infrastructure and the leftmost are whatever the caller
sent. Taking `TRUSTED_PROXY_HOPS` entries from the right has a property worth
stating, because it is what makes Render's silence tolerable:

  * if Render **appends**, the chain is ``forged…, real_client`` and
    ``chain[-1]`` is the real client;
  * if Render **replaces**, the chain is ``[real_client]`` and ``chain[-1]``
    is still the real client.

**Rightmost with one hop is correct under either behaviour**, so the
undocumented question does not have to be answered to be safe from it. It has
to be answered only to know whether the hop count is one -- an extra CDN in
front would make it two. `tools/xff_probe/` settles that empirically.

TWO HEADERS, NOT ONE
--------------------
A caller can send `X-Forwarded-For` twice. Starlette's `headers.get()` returns
only the first occurrence, so an attacker could shift every hop position by
adding a second header. `getlist()` is used instead, and the occurrences are
joined in order -- which is what uvicorn's own middleware does.

WHAT IT REFUSES TO TRUST
------------------------
If the selected entry does not parse as an IP address, it is discarded and the
socket peer is used. A string that is not an address is either a bug upstream
or an attempt to put something else into a limiter key, and that key reaches a
log line.
"""

from __future__ import annotations

import ipaddress
import os

#: How many entries from the right of the chain belong to infrastructure we
#: trust to have appended honestly. One is Render's load balancer alone. An
#: extra CDN or WAF in front makes it two, which is what `tools/xff_probe/`
#: exists to establish rather than assume.
TRUSTED_PROXY_HOPS = int(os.getenv("TRUSTED_PROXY_HOPS", "1"))

#: Returned when there is no usable address at all. A constant rather than
#: None so a caller cannot accidentally key a bucket on the string "None".
UNKNOWN = "unknown"


def _peer(request) -> str:
    client = getattr(request, "client", None)
    host = getattr(client, "host", None) if client is not None else None
    return host or UNKNOWN


def _valid(candidate: str) -> bool:
    """An IP address, and nothing else.

    An entry may legitimately carry a port (`1.2.3.4:5678`, or `[::1]:5678`),
    so those are unwrapped before parsing. Anything still unparseable is not
    an address and is not trusted.
    """
    value = candidate.strip()
    if not value:
        return False
    if value.startswith("["):                       # [IPv6]:port
        closing = value.find("]")
        if closing != -1:
            value = value[1:closing]
    elif value.count(":") == 1:                     # IPv4:port
        value = value.split(":", 1)[0]
    try:
        ipaddress.ip_address(value)
        return True
    except ValueError:
        return False


def _normalise(candidate: str) -> str:
    value = candidate.strip()
    if value.startswith("["):
        closing = value.find("]")
        if closing != -1:
            return value[1:closing]
    elif value.count(":") == 1:
        return value.split(":", 1)[0]
    return value


def forwarded_chain(request) -> list[str]:
    """Every `X-Forwarded-For` entry, in order, across every occurrence."""
    getlist = getattr(request.headers, "getlist", None)
    if getlist is not None:
        raw = getlist("x-forwarded-for")
    else:                                            # a plain mapping, in tests
        single = request.headers.get("x-forwarded-for")
        raw = [single] if single else []
    chain: list[str] = []
    for value in raw:
        for part in (value or "").split(","):
            part = part.strip()
            if part:
                chain.append(part)
    return chain


def client_address(request, *, hops: int | None = None) -> str:
    """The caller's address: `TRUSTED_PROXY_HOPS` from the right, or the peer.

    Never raises, and never returns a string that is not an IP address or
    `UNKNOWN`.
    """
    hops = TRUSTED_PROXY_HOPS if hops is None else hops
    if hops < 1:
        return _peer(request)

    chain = forwarded_chain(request)
    if len(chain) >= hops:
        candidate = chain[-hops]
        if _valid(candidate):
            return _normalise(candidate)
        # Not an address. Either a bug upstream or somebody putting something
        # else into a limiter key, and that key reaches a log line.
        return _peer(request)

    # Shorter than expected: no header at all (local development, a direct
    # call), or fewer hops than configured. The peer is the only thing left
    # that nobody downstream chose.
    return _peer(request)
