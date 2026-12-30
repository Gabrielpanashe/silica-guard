"""The caller address is taken from the right of the chain, or not at all.

`services/client_address.py` is the one place a caller's network address is
derived. It exists because the alternative -- `request.client.host` -- was
**not** the caller on this deployment, and was wrong in two different
directions depending on one environment variable:

  * `scripts/start.py` called `uvicorn.run()` with no `proxy_headers`
    argument, and uvicorn defaults it to `True`;
  * its middleware resolves a trust list from `FORWARDED_ALLOW_IPS`, which
    Render documents as `*` by default for Python services;
  * with `*`, uvicorn returns `x_forwarded_for_hosts[0]` -- the **leftmost**
    entry, which is whatever the caller sent.

So on production `request.client.host` was attacker-controlled; without that
variable it is the *proxy's* address and every caller shares one bucket.
`start.py` now passes `proxy_headers=False` and this module does the work.
"""

import pathlib
import sys

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from services import client_address as module                        # noqa: E402
from services.client_address import UNKNOWN, client_address         # noqa: E402

PEER = "203.0.113.50"


class _Headers(dict):
    """Mimics Starlette's multi-valued headers, which `.get()` flattens."""

    def __init__(self, pairs):
        super().__init__()
        self._pairs = pairs

    def getlist(self, key):
        return [v for k, v in self._pairs if k == key]

    def get(self, key, default=None):
        for k, v in self._pairs:
            if k == key:
                return v
        return default


class _Request:
    def __init__(self, pairs, peer=PEER):
        self.headers = _Headers(pairs)
        self.client = type("C", (), {"host": peer})() if peer else None


def _xff(*values):
    return _Request([("x-forwarded-for", v) for v in values])


# ───────────────────────────────────── the attack the leftmost value allowed

def test_a_forged_leftmost_value_is_ignored(client=None):
    """**The assertion this module exists for.** A caller who writes their own
    address into the header must not be believed."""
    request = _xff("1.2.3.4, 198.51.100.7")
    assert client_address(request, hops=1) == "198.51.100.7"


def test_a_long_forged_prefix_is_still_ignored():
    """Padding the header does not push the real address out of reach: the
    count is from the right, so the length of the forgery is irrelevant."""
    forged = ", ".join(f"10.0.0.{i}" for i in range(1, 40))
    request = _xff(f"{forged}, 198.51.100.7")
    assert client_address(request, hops=1) == "198.51.100.7"


def test_two_headers_are_joined_in_order():
    """Starlette's `.get()` returns only the first occurrence, so a second
    header would shift every hop position. `.getlist()` is why it cannot --
    which is also what uvicorn's own middleware does."""
    request = _xff("1.2.3.4", "198.51.100.7")
    assert client_address(request, hops=1) == "198.51.100.7"


def test_three_headers_still_resolve_from_the_right():
    request = _xff("1.2.3.4", "5.6.7.8, 9.10.11.12", "198.51.100.7")
    assert client_address(request, hops=1) == "198.51.100.7"


# ──────────────────────────────────────────────── falling back to the peer

def test_a_missing_header_falls_back_to_the_socket_peer():
    assert client_address(_Request([]), hops=1) == PEER


def test_an_empty_header_falls_back_to_the_peer():
    assert client_address(_xff(""), hops=1) == PEER


def test_a_chain_shorter_than_the_hop_count_falls_back(monkeypatch):
    """Two hops configured, one entry present: the configuration expects a
    layer that is not there, so nothing in the chain can be attributed."""
    request = _xff("198.51.100.7")
    assert client_address(request, hops=2) == PEER


def test_a_request_with_no_client_at_all_returns_unknown():
    """Never raises. A helper that 500s on an odd request would be worse than
    the problem it solves."""
    assert client_address(_Request([], peer=None), hops=1) == UNKNOWN


# ──────────────────────────────────── a value that is not an address

@pytest.mark.parametrize("garbage", [
    "not-an-ip",
    "' OR 1=1 --",
    "<script>alert(1)</script>",
    "localhost",
    "999.999.999.999",
    "../../etc/passwd",
])
def test_a_value_that_is_not_an_address_is_discarded(garbage):
    """**The failure case.** This string would become a limiter key and reach
    a log line, so anything that is not an IP address is not trusted."""
    assert client_address(_xff(garbage), hops=1) == PEER


def test_a_garbage_value_does_not_shadow_a_real_one_further_left():
    """Discarding falls back to the peer rather than walking further left --
    the entries to the left are the ones a caller controls, so 'try the next
    one' would hand them exactly what this prevents."""
    assert client_address(_xff("198.51.100.7, garbage"), hops=1) == PEER


# ───────────────────────────────────────────────────────────── IPv6

def test_ipv6_is_accepted():
    assert client_address(_xff("2001:db8::1"), hops=1) == "2001:db8::1"


def test_ipv6_with_a_port_is_unwrapped():
    assert client_address(_xff("[2001:db8::1]:443"), hops=1) == "2001:db8::1"


def test_ipv4_with_a_port_is_unwrapped():
    assert client_address(_xff("198.51.100.7:51234"), hops=1) == "198.51.100.7"


def test_a_forged_ipv6_leftmost_is_ignored():
    request = _xff("2001:db8::bad, 198.51.100.7")
    assert client_address(request, hops=1) == "198.51.100.7"


# ───────────────────────────────────────────────── the hop configuration

def test_two_hops_skips_one_trusted_layer():
    """An extra CDN or WAF in front of Render makes the real client two from
    the right. `tools/xff_probe/` is what establishes which it is."""
    request = _xff("1.2.3.4, 198.51.100.7, 10.0.0.9")
    assert client_address(request, hops=2) == "198.51.100.7"


def test_zero_hops_means_trust_nothing_in_the_header():
    assert client_address(_xff("198.51.100.7"), hops=0) == PEER


def test_the_default_comes_from_the_environment(monkeypatch):
    monkeypatch.setattr(module, "TRUSTED_PROXY_HOPS", 2)
    request = _xff("1.2.3.4, 198.51.100.7, 10.0.0.9")
    assert client_address(request) == "198.51.100.7"
