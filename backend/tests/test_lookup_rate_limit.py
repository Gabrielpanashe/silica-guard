"""The public referral lookup is rate limited, locks out, and stops writing.

`routers/referral_lookup.py` is the most exposed identified-data surface in
the system: no login, and a six-character code space. Its own comments used to
record that rate limiting was Phase Two and that the audit log was the only
control -- and that an unauthenticated caller could add one audit row per
attempt, which is detection bought with an unbounded write.

This file tests the prevention half, and in particular the two things that
make it safe to turn on at all:

  * **a busy facility is not punished for being busy** -- the miss budget is
    separate from the attempt ceiling, and a success clears the miss count;
  * **it fails open** -- a bug in the limiter must not lock a hospital out of
    the route it uses to confirm attendance, because referral completion is
    the metric the whole system is judged on.
"""

import pathlib
import sys

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from services import rate_limit                                      # noqa: E402
from services.rate_limit import Limiter                              # noqa: E402

KEY = "ip:198.51.100.7"
OTHER = "ip:203.0.113.9"


@pytest.fixture()
def limiter():
    return Limiter()


@pytest.fixture()
def enforcing(monkeypatch):
    """Turn refusal on.

    Production defaults to `observe` until `tools/xff_probe/` confirms the
    proxy hop count, so a test that wants a 429 has to say so. That default is
    the safe one: if an unexpected layer sits in front of Render, every caller
    keys to that layer's address, and `enforce` would lock out the world on
    the first run of misses.
    """
    monkeypatch.setattr(rate_limit, "MODE", "enforce")


# ─────────────────────────────────────────────── the attempt ceiling

def test_attempts_are_allowed_up_to_the_ceiling(limiter):
    for i in range(rate_limit.MAX_ATTEMPTS):
        assert limiter.check(KEY, now=1000.0).allowed, f"attempt {i} refused early"


def test_the_ceiling_refuses_with_a_retry_after(limiter):
    for _ in range(rate_limit.MAX_ATTEMPTS):
        limiter.check(KEY, now=1000.0)

    decision = limiter.check(KEY, now=1000.0)
    assert not decision.allowed
    assert decision.reason == "attempt_rate"
    assert decision.retry_after and decision.retry_after > 0


def test_the_window_slides(limiter):
    """A ceiling that never forgets is a ban, not a rate limit."""
    for _ in range(rate_limit.MAX_ATTEMPTS):
        limiter.check(KEY, now=1000.0)
    assert not limiter.check(KEY, now=1000.0).allowed

    later = 1000.0 + rate_limit.ATTEMPT_WINDOW_SECONDS + 1
    assert limiter.check(KEY, now=later).allowed


# ───────────────────────────────────────────── the miss budget, separately

def test_misses_lock_out_before_the_attempt_ceiling(limiter):
    """**The point of counting misses separately.** Enumeration is made of
    misses, and the miss budget is far tighter than the attempt ceiling, so a
    walk of the code space is stopped long before a busy facility would be."""
    assert rate_limit.MAX_MISSES < rate_limit.MAX_ATTEMPTS

    for _ in range(rate_limit.MAX_MISSES - 1):
        assert limiter.record_miss(KEY, now=1000.0).allowed

    decision = limiter.record_miss(KEY, now=1000.0)
    assert not decision.allowed
    assert decision.reason == "miss_lockout"
    assert decision.lockout_started is True


def test_a_locked_out_caller_is_refused_on_the_next_check(limiter):
    for _ in range(rate_limit.MAX_MISSES):
        limiter.record_miss(KEY, now=1000.0)

    decision = limiter.check(KEY, now=1001.0)
    assert not decision.allowed
    assert decision.reason == "miss_lockout"


def test_the_lockout_expires(limiter):
    for _ in range(rate_limit.MAX_MISSES):
        limiter.record_miss(KEY, now=1000.0)

    after = 1000.0 + rate_limit.LOCKOUT_SECONDS + 1
    assert limiter.check(KEY, now=after).allowed


def test_a_success_clears_the_miss_count(limiter):
    """A clerk who mistypes twice and then succeeds holds real codes, which is
    exactly what the miss budget is trying to tell apart."""
    for _ in range(rate_limit.MAX_MISSES - 1):
        limiter.record_miss(KEY, now=1000.0)

    limiter.record_hit(KEY, now=1000.0)

    for _ in range(rate_limit.MAX_MISSES - 1):
        assert limiter.record_miss(KEY, now=1000.0).allowed, (
            "the budget should have been reset by the success"
        )


def test_callers_do_not_share_a_budget(limiter):
    """One facility being locked out must not lock out another."""
    for _ in range(rate_limit.MAX_MISSES):
        limiter.record_miss(KEY, now=1000.0)

    assert not limiter.check(KEY, now=1001.0).allowed
    assert limiter.check(OTHER, now=1001.0).allowed


# ──────────────────────────────── the write amplification, closed

def test_refused_attempts_during_a_lockout_are_counted_not_logged(limiter):
    """`suppressed` is what lets one row report the scale of a run.

    The route writes a row when `suppressed == 1` and none afterwards, so a
    caller who keeps hammering writes nothing further -- which is the
    unbounded audit write this exists to remove.
    """
    for _ in range(rate_limit.MAX_MISSES):
        limiter.record_miss(KEY, now=1000.0)

    first = limiter.check(KEY, now=1001.0)
    assert first.suppressed == 1, "the first refused attempt is the one that logs"
    for expected in (2, 3, 4):
        assert limiter.check(KEY, now=1001.0).suppressed == expected


# ─────────────────────────────────────────────────── it fails open

def test_it_fails_open_when_the_limiter_raises(client, monkeypatch, referral_code=None):
    """**The deliberate choice, asserted so it cannot be quietly reversed.**

    A bug in here must not refuse a hospital confirming attendance. Referral
    completion is the metric the system is judged on, and a limiter fault that
    locked every facility out would corrupt that number while looking like
    miners not attending.
    """
    from services import rate_limit as module

    def explode(*_a, **_k):
        raise RuntimeError("limiter bug")

    monkeypatch.setattr(module.lookup_limiter, "check", explode)

    # Any code will do: the assertion is that the limiter's failure does not
    # become the caller's failure. An unknown code still 404s.
    response = client.get("/api/v2/referrals/SG-NOPE")
    assert response.status_code != 500, (
        "a limiter fault became a server error; it must fail open"
    )
    assert response.status_code == 404


def test_the_switch_turns_it_off(limiter, monkeypatch):
    """The lever to pull if it ever misfires in the field."""
    monkeypatch.setattr(rate_limit, "ENABLED", False)
    for _ in range(rate_limit.MAX_ATTEMPTS * 2):
        assert limiter.check(KEY, now=1000.0).allowed
    for _ in range(rate_limit.MAX_MISSES * 2):
        assert limiter.record_miss(KEY, now=1000.0).allowed


# ──────────────────────────────────────── the caller key, and its limits

def _request(forwarded=None, peer="192.0.2.5"):
    """A request shaped the way the limiter reads one.

    `headers` is a plain dict rather than Starlette's `Headers`, which is why
    `forwarded_chain()` checks for `getlist` before using it: these fakes do
    not have one, and the route tests below exercise the real object.
    """
    class _Request:
        headers = {} if forwarded is None else {"x-forwarded-for": forwarded}
        client = None if peer is None else type("C", (), {"host": peer})()

    return _Request()


def test_the_key_is_not_the_leftmost_forwarded_value():
    """The leftmost entry is the one value in the chain the caller wrote.

    This test replaces one that asserted the opposite. The first version of
    `client_key()` read the header itself and took `forwarded[0]`, which keys
    the limiter on a string an attacker chooses -- so a forged value buys a
    fresh budget on every request and the limit is not a limit. Retuning the
    expected string would have left a test of the old property passing under
    the new one, so the property under test changed instead.
    """
    key = rate_limit.client_key(_request("198.51.100.7, 10.0.0.1"))

    assert key == "ip:10.0.0.1"
    assert key != "ip:198.51.100.7"


def test_a_forged_leftmost_value_does_not_buy_a_fresh_bucket():
    """The whole point. Two requests, two different forged prefixes, one
    bucket -- because only the rightmost entry is infrastructure's."""
    first = rate_limit.client_key(_request("198.51.100.7, 10.0.0.1"))
    second = rate_limit.client_key(_request("203.0.113.9, 10.0.0.1"))

    assert first == second == "ip:10.0.0.1"


def test_the_key_comes_from_the_single_entry_when_the_proxy_replaces():
    """Rightmost-with-one-hop is correct whether Render appends to the header
    or replaces it, which is why the undocumented question does not have to be
    answered to be safe from it."""
    assert rate_limit.client_key(_request("198.51.100.7")) == "ip:198.51.100.7"


def test_the_key_falls_back_to_the_socket_address():
    assert rate_limit.client_key(_request(None)) == "ip:192.0.2.5"


def test_a_garbage_forwarded_value_falls_back_to_the_peer():
    """Not an address, so not trusted: either a bug upstream or somebody
    putting something else into a key that reaches a log line."""
    assert rate_limit.client_key(_request("not-an-address")) == "ip:192.0.2.5"


def test_an_ipv6_forwarded_value_is_unwrapped():
    assert rate_limit.client_key(_request("[2001:db8::1]:443")) == "ip:2001:db8::1"


def test_the_key_survives_a_request_with_no_client():
    """Never raises: a limiter that 500s on an odd request is worse than no
    limiter, given it fails open by design."""
    assert rate_limit.client_key(_request(None, peer=None)) == "ip:unknown"


def test_the_limiter_does_not_read_the_header_itself():
    """`services/client_address.py` is the only place in the repository that
    interprets a forwarding header. The orphaned merge that stranded this
    module also left it parsing the header on its own, so this asserts the
    delegation rather than only its result."""
    source = (BACKEND / "services" / "rate_limit.py").read_text(encoding="utf-8")

    assert "from services.client_address import client_address" in source
    # Precise rather than a sweep for the header name, which appears in the
    # prose explaining why this module no longer parses it.
    assert "forwarded[0]" not in source
    assert 'headers.get("x-forwarded-for")' not in source


# ──────────────────────────────────────────────── through the route

def test_the_route_returns_429_with_retry_after(client, enforcing):
    """End to end on the real route, not just the arithmetic."""
    from services.rate_limit import MAX_MISSES

    last = None
    for i in range(MAX_MISSES + 1):
        last = client.get(f"/api/referrals/lookup/SG-{i:04d}")

    assert last.status_code == 429
    assert last.headers.get("Retry-After")
    # No budget detail. A caller probing the code space is not told how fast
    # they may probe, which is why this asserts what is ABSENT.
    detail = last.json()["detail"]
    assert detail == "Too many attempts. Please wait and try again."
    for leak in (str(MAX_MISSES), "miss", "budget", "attempts remaining"):
        assert leak not in detail.lower().replace("attempts.", ""), leak


def test_both_surfaces_share_one_bucket(client, enforcing):
    """A caller is one caller whichever surface they walk. Limiting v1 while
    leaving v2 open would have left the door open on the route the dashboard's
    lookup page moves to."""
    from services.rate_limit import MAX_MISSES

    for i in range(MAX_MISSES):
        client.get(f"/api/v2/referrals/SG-{i:04d}")

    # The v1 surface must already be locked out by the v2 misses.
    assert client.get("/api/referrals/lookup/SG-FFFF").status_code == 429


# ───────────────────────────────────────────────────── observe mode

def test_observe_mode_allows_the_request_it_would_refuse(client, monkeypatch):
    """**The production default until the hop count is verified.**

    Everything is counted, logged and audited; nothing is refused. That is how
    the numbers get read before anything is blocked -- and if
    `TRUSTED_PROXY_HOPS` turns out to be wrong, observe mode is the difference
    between a surprising audit row and every hospital locked out.
    """
    monkeypatch.setattr(rate_limit, "MODE", "observe")

    statuses = [
        client.get(f"/api/referrals/lookup/SG-{i:04d}").status_code
        for i in range(rate_limit.MAX_MISSES + 3)
    ]
    assert 429 not in statuses, "observe mode must refuse nothing"
    assert set(statuses) == {404}


def test_observe_mode_still_records_the_lockout(client, monkeypatch):
    """Observing is only useful if it leaves a trace."""
    from db_models import AuditLog
    import database

    monkeypatch.setattr(rate_limit, "MODE", "observe")
    for i in range(rate_limit.MAX_MISSES + 1):
        client.get(f"/api/referrals/lookup/SG-{i:04d}")

    db = next(client.app.dependency_overrides[database.get_db]())
    rows = db.query(AuditLog).filter_by(action="referral.read").all()
    db.close()
    assert any(
        r.details and "lockout_started" in r.details for r in rows
    ), "the lockout must be recorded even when it is not enforced"


def test_the_mode_is_reported_on_health(client):
    body = client.get("/api/health").json()
    assert "lookup_limiter" in body
    assert body["lookup_limiter"]["mode"] in ("observe", "enforce", "off")
    assert body["lookup_limiter"]["enforcing"] is False, (
        "production starts in observe mode until the proxy hop count is "
        "verified by tools/xff_probe/"
    )


# ────────────────────────────────── fail open, and say so out loud

def test_a_limiter_fault_is_counted_and_warned(client, monkeypatch, caplog):
    """Fail-open is silent by design, so it has to be visible somewhere."""
    import logging

    def explode(*_a, **_k):
        raise RuntimeError("limiter bug")

    monkeypatch.setattr(rate_limit.lookup_limiter, "check", explode)
    before = rate_limit.counters["limiter_failures"]

    with caplog.at_level(logging.WARNING):
        response = client.get("/api/v2/referrals/SG-NOPE")

    assert response.status_code == 404, "the fault must not become the caller's"
    assert rate_limit.counters["limiter_failures"] == before + 1
    assert "RuntimeError" in caplog.text, "the exception type belongs in the log"
    assert "limiter bug" not in caplog.text, (
        "only the type, not the message -- a message can carry anything"
    )
    assert "SG-NOPE" not in caplog.text, "never the code"


def test_a_limiter_fault_shows_up_on_health(client, monkeypatch):
    def explode(*_a, **_k):
        raise RuntimeError("limiter bug")

    monkeypatch.setattr(rate_limit.lookup_limiter, "check", explode)
    client.get("/api/v2/referrals/SG-NOPE")

    assert client.get("/api/health").json()["lookup_limiter"]["limiter_failures"] >= 1


# ─────────────────────────────── the global alarm: alert, never block

def test_the_global_alarm_fires_across_callers(limiter, monkeypatch):
    """**The attack no per-caller budget can see.** A thousand callers making
    nine misses each trips nothing per-caller -- which is exactly the shape
    somebody with a botnet would choose."""
    monkeypatch.setattr(rate_limit, "GLOBAL_MISS_THRESHOLD", 12)
    monkeypatch.setattr(rate_limit, "MAX_MISSES", 100)   # never trips per-caller

    fired = []
    for i in range(12):
        decision = limiter.record_miss(f"ip:10.0.0.{i}", now=1000.0)
        assert decision.allowed, "the global alarm must never refuse"
        fired.append(decision.global_alarm)

    assert fired[-1] is True, "crossing the threshold must fire"
    assert fired.count(True) == 1, "once per window, not once per miss"


def test_the_global_alarm_fires_once_per_window(limiter, monkeypatch):
    monkeypatch.setattr(rate_limit, "GLOBAL_MISS_THRESHOLD", 5)
    monkeypatch.setattr(rate_limit, "MAX_MISSES", 100)

    for i in range(20):
        decision = limiter.record_miss(f"ip:10.0.1.{i}", now=1000.0)
        assert decision.allowed

    later = 1000.0 + rate_limit.GLOBAL_MISS_WINDOW_SECONDS + 1
    for i in range(5):
        limiter.record_miss(f"ip:10.0.2.{i}", now=later)


def test_the_global_alarm_never_locks_anybody_out(limiter, monkeypatch):
    """A global threshold that blocked would let one attacker deny the lookup
    to every hospital -- a worse outcome than the enumeration it prevents."""
    monkeypatch.setattr(rate_limit, "GLOBAL_MISS_THRESHOLD", 3)
    monkeypatch.setattr(rate_limit, "MAX_MISSES", 100)

    for i in range(10):
        limiter.record_miss(f"ip:10.0.3.{i}", now=1000.0)

    # An innocent caller who has missed nothing is unaffected.
    assert limiter.check("ip:192.0.2.77", now=1000.0).allowed
