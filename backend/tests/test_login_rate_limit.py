"""`POST /api/auth/login` is rate limited and locks out, and tells nobody.

Until 30 December 2026 this route recorded `auth.login_failed` and throttled
nothing: an unlimited, unauthenticated guessing surface against credentials,
which `docs/SECURITY.md` §15.4 already listed as item 1.13's remaining half.

The two properties worth testing are the ones that are easy to get wrong:

  * **two budgets see two different attacks.** Keyed by account, it catches
    brute force against one account from anywhere. Keyed by caller address, it
    catches a spray -- one guess against each of many accounts -- which trips
    no single account's budget at all. Neither sees the other's attack.
  * **every failure looks identical from outside.** Wrong password, unknown
    account, locked-out account: the same status, the same string, and no
    `Retry-After`. A distinct answer for a lockout confirms the account exists
    and that the guessing was noticed.

And it **fails closed**, which is the opposite of the referral lookup and for
the opposite reason: there is no clinical data behind this route, only
credentials, and a sign-in box that is briefly unavailable is recoverable in a
way a guessed administrator password is not.
"""

import json
import pathlib
import sys

import pytest
from sqlalchemy import select

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import database                                                      # noqa: E402
from services import crypto, login_rate_limit, rate_limit            # noqa: E402

HOSPITAL = "hospital@silicaguard.health"
HOSPITAL_PASSWORD = "hospital123"


def _session(client):
    return next(client.app.dependency_overrides[database.get_db]())


def _rows(client, action):
    from db_models import AuditLog

    db = _session(client)
    rows = list(db.scalars(
        select(AuditLog).where(AuditLog.action == action).order_by(AuditLog.id)
    ).all())
    db.close()
    return rows


def _login(client, email, password):
    return client.post("/api/auth/login", json={"email": email, "password": password})


@pytest.fixture()
def clock(monkeypatch):
    """A fake monotonic clock, so a fifteen-minute lockout can expire in a
    test without sleeping for it."""
    state = {"t": 1_000.0}
    monkeypatch.setattr(rate_limit.time, "monotonic", lambda: state["t"])
    return state


@pytest.fixture()
def enforcing_address(monkeypatch):
    """Turn the address budget's refusal on.

    It defaults to `observe` for exactly the reason the referral lookup does:
    it is keyed by the caller address, and if an unexpected layer sits in
    front of Render every caller keys to that layer's address -- which would
    make one run of failed logins lock the whole team out of the dashboard.
    """
    monkeypatch.setattr(login_rate_limit, "ADDRESS_MODE", "enforce")


# ────────────────────────────────── the account key is never the email

def test_the_account_key_is_a_keyed_hash_and_not_the_email():
    key = login_rate_limit.account_key(HOSPITAL)

    assert key.startswith("acct:")
    assert HOSPITAL not in key
    assert "silicaguard.health" not in key
    assert key == f"acct:{crypto.keyed_hash(HOSPITAL, 'login_email')}"


def test_two_spellings_of_one_address_share_a_bucket():
    """Case and surrounding space are normalised; nothing cleverer is.

    Gmail's dot and plus rules are deliberately not applied: two spellings of
    one mailbox getting two buckets is a tolerable inefficiency, while folding
    addresses together wrongly would let one account's failures lock out
    another's.
    """
    assert login_rate_limit.account_key("  HOSPITAL@Silicaguard.Health ") == (
        login_rate_limit.account_key(HOSPITAL)
    )


def test_a_plus_address_is_a_separate_bucket():
    assert login_rate_limit.account_key("hospital+x@silicaguard.health") != (
        login_rate_limit.account_key(HOSPITAL)
    )


def test_the_address_key_is_not_the_leftmost_forwarded_value():
    """Keyed on a value the caller writes, the address budget would be reset
    by forging one header -- the same defect PR #86 removed from the lookup."""
    class _Request:
        headers = {"x-forwarded-for": "198.51.100.7, 10.0.0.1"}
        client = type("C", (), {"host": "10.0.0.1"})()

    assert login_rate_limit.address_key(_Request()) == "ip:10.0.0.1"


# ───────────────────────────────────────── the account budget, directly

def test_an_account_locks_out_after_the_failure_budget(clock):
    key = login_rate_limit.account_key(HOSPITAL)
    limiter = login_rate_limit.account_limiter

    for _ in range(login_rate_limit.ACCOUNT_MAX_FAILURES - 1):
        assert limiter.record_miss(key).allowed

    final = limiter.record_miss(key)
    assert not final.allowed
    assert final.lockout_started
    assert not limiter.locked(key).allowed


def test_requests_alone_never_lock_an_account(clock):
    """**The account budget counts failures and nothing else.** A ceiling on
    requests *naming* an account would let anybody lock that account out
    without guessing at a password at all -- which is why `check()` is never
    called on this limiter, only `locked()`."""
    key = login_rate_limit.account_key(HOSPITAL)

    for _ in range(login_rate_limit.ACCOUNT_MAX_FAILURES * 20):
        assert login_rate_limit.account_limiter.locked(key).allowed


def test_the_account_lockout_expires(clock):
    key = login_rate_limit.account_key(HOSPITAL)
    limiter = login_rate_limit.account_limiter

    for _ in range(login_rate_limit.ACCOUNT_MAX_FAILURES):
        limiter.record_miss(key)
    assert not limiter.locked(key).allowed

    clock["t"] += login_rate_limit.LOCKOUT_SECONDS + 1

    assert limiter.locked(key).allowed, (
        "the lockout is time based only; nothing here may be permanent"
    )


def test_a_success_clears_the_account_failure_count(clock):
    key = login_rate_limit.account_key(HOSPITAL)
    limiter = login_rate_limit.account_limiter

    for _ in range(login_rate_limit.ACCOUNT_MAX_FAILURES - 1):
        limiter.record_miss(key)
    limiter.record_hit(key)

    for _ in range(login_rate_limit.ACCOUNT_MAX_FAILURES - 1):
        assert limiter.record_miss(key).allowed, (
            "the earlier failures should have been cleared by the success"
        )


def test_the_two_budgets_are_separate_numbers(clock):
    """A spray is below every account budget and above the address one."""
    assert (
        login_rate_limit.ADDRESS_MAX_FAILURES
        > login_rate_limit.ACCOUNT_MAX_FAILURES
    )


# ───────────────────────────────────────────────── through the route

def test_a_wrong_password_still_fails(client):
    assert _login(client, HOSPITAL, "wrong").status_code == 401


def test_the_right_password_still_works(client):
    assert _login(client, HOSPITAL, HOSPITAL_PASSWORD).status_code == 200


def test_enumeration_gets_one_answer_for_every_kind_of_failure(client, clock):
    """The brief's first requirement, and the reason the lockout is silent.

    A wrong password on a real account, an unknown account, and a *correct*
    password on a locked-out account must be indistinguishable -- otherwise
    the response itself tells an attacker which emails exist and when they
    have been noticed.
    """
    unknown = _login(client, "nobody@example.com", "whatever")
    wrong = _login(client, HOSPITAL, "wrong")

    for _ in range(login_rate_limit.ACCOUNT_MAX_FAILURES):
        _login(client, HOSPITAL, "wrong")

    locked = _login(client, HOSPITAL, HOSPITAL_PASSWORD)

    assert unknown.status_code == wrong.status_code == locked.status_code == 401
    assert unknown.json() == wrong.json() == locked.json()
    assert locked.json()["detail"] == "Invalid credentials"


def test_a_locked_out_caller_is_told_nothing_about_the_wait(client, clock):
    """No `Retry-After`, deliberately, and unlike the lookup's 429: it would
    tell an attacker exactly how long to sleep."""
    for _ in range(login_rate_limit.ACCOUNT_MAX_FAILURES):
        _login(client, HOSPITAL, "wrong")

    locked = _login(client, HOSPITAL, HOSPITAL_PASSWORD)

    assert locked.status_code == 401
    assert "retry-after" not in {k.lower() for k in locked.headers}
    body = locked.json()
    assert set(body) == {"detail"}, "no budget information of any kind"
    for leak in ("lock", "attempt", "wait", "minute", "second", "limit"):
        assert leak not in body["detail"].lower()


def test_the_lockout_expires_and_the_right_password_then_works(client, clock):
    """The brief's third and fourth requirements, in one run."""
    for _ in range(login_rate_limit.ACCOUNT_MAX_FAILURES):
        _login(client, HOSPITAL, "wrong")
    assert _login(client, HOSPITAL, HOSPITAL_PASSWORD).status_code == 401

    clock["t"] += login_rate_limit.LOCKOUT_SECONDS + 1

    assert _login(client, HOSPITAL, HOSPITAL_PASSWORD).status_code == 200


def test_a_password_spray_from_one_address_is_caught(
    client, clock, enforcing_address
):
    """The brief's second requirement, and the attack the account budget
    cannot see: one guess against each of many accounts trips no account's
    budget at all."""
    for n in range(login_rate_limit.ADDRESS_MAX_FAILURES):
        resp = _login(client, f"user{n}@example.com", "guess")
        assert resp.status_code == 401

    # A fresh account, a single guess -- refused on the address budget alone.
    sprayed = _login(client, "someone-else@example.com", "guess")
    assert sprayed.status_code == 401

    key = login_rate_limit.address_key(
        type("R", (), {"headers": {}, "client": type("C", (), {"host": "testclient"})()})()
    )
    assert not login_rate_limit.address_limiter.locked(key).allowed


def test_a_spray_does_not_lock_the_accounts_it_sprayed(client, clock, enforcing_address):
    """One guess each is below every account's budget, and must stay that way
    -- otherwise a spray becomes a way to lock out every account it touches."""
    for n in range(login_rate_limit.ADDRESS_MAX_FAILURES):
        _login(client, f"user{n}@example.com", "guess")

    victim = login_rate_limit.account_key("user0@example.com")
    assert login_rate_limit.account_limiter.locked(victim).allowed


# ──────────────────────────────────────────────── the audit trail

def test_one_audit_row_per_lockout_not_one_per_attempt(client, clock):
    """The write amplification this route would otherwise have.

    `auth.login_failed` stays, because it is what makes stuffing visible at
    all -- but it stops once the lockout engages, because `check()` refuses
    before the credentials are read. An unauthenticated caller must not be
    able to grow `audit_log` one row per attempt.
    """
    attempts = login_rate_limit.ACCOUNT_MAX_FAILURES + 15
    for _ in range(attempts):
        _login(client, HOSPITAL, "wrong")

    lockouts = _rows(client, "auth.login_locked_out")
    failures = _rows(client, "auth.login_failed")

    assert len(lockouts) == 1, "one row when the lockout starts, and none after"
    assert len(failures) < attempts, (
        "attempts refused by the lockout must not each write a row"
    )


def test_the_lockout_row_carries_no_email_and_no_address(client, clock):
    for _ in range(login_rate_limit.ACCOUNT_MAX_FAILURES):
        _login(client, HOSPITAL, "wrong")

    row = _rows(client, "auth.login_locked_out")[0]
    serialised = f"{row.object_id} {row.details}"

    assert HOSPITAL not in serialised
    assert "hospital" not in serialised.lower()
    details = json.loads(row.details)
    assert details["permanent"] is False, "nothing here may be permanent"
    assert details["budget"] == "account"


def test_the_lockout_row_is_recorded_as_a_refusal(client, clock):
    for _ in range(login_rate_limit.ACCOUNT_MAX_FAILURES):
        _login(client, HOSPITAL, "wrong")

    assert not _rows(client, "auth.login_locked_out")[0].allowed


# ─────────────────────────────────────────────── it fails CLOSED

def test_a_limiter_fault_refuses_with_503(client, monkeypatch):
    """The opposite of the referral lookup, and the whole reason this policy
    lives in its own module: `rate_limit`'s docstring promises fail-open as a
    module-wide property, and this surface must not inherit it."""
    def _boom(*_a, **_k):
        raise RuntimeError("bucket exploded: hospital@silicaguard.health")

    monkeypatch.setattr(login_rate_limit.account_limiter, "locked", _boom)

    resp = _login(client, HOSPITAL, HOSPITAL_PASSWORD)

    assert resp.status_code == 503, (
        "a limiter that cannot answer must not wave a login through"
    )


def test_a_limiter_fault_does_not_leak_the_exception_message(client, monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("bucket exploded: hospital@silicaguard.health")

    monkeypatch.setattr(login_rate_limit.account_limiter, "locked", _boom)

    detail = _login(client, HOSPITAL, HOSPITAL_PASSWORD).json()["detail"]

    assert "hospital@silicaguard.health" not in detail
    assert "exploded" not in detail
    assert "RuntimeError" not in detail


def test_a_limiter_fault_is_counted(client, monkeypatch):
    def _boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(login_rate_limit.account_limiter, "locked", _boom)
    before = login_rate_limit.counters["limiter_failures"]

    _login(client, HOSPITAL, HOSPITAL_PASSWORD)

    assert login_rate_limit.counters["limiter_failures"] == before + 1


def test_a_missing_identity_key_refuses_rather_than_allowing(client, monkeypatch):
    """New behaviour, and named: login did not depend on `IDENTITY_HMAC_KEY`
    before the account budget existed. Failing closed is consistent with
    `_signing_key()`, which already 503s on a missing `SECRET_KEY`."""
    monkeypatch.delenv(crypto.HMAC_KEY_VAR, raising=False)

    assert _login(client, HOSPITAL, HOSPITAL_PASSWORD).status_code == 503


def test_a_recording_fault_does_not_turn_a_401_into_a_503(client, monkeypatch):
    """Fail-closed is about *judging* a caller. Once they have been judged and
    judged wrong, a bug in the counting must not change the answer."""
    def _boom(*_a, **_k):
        raise RuntimeError("boom")

    monkeypatch.setattr(login_rate_limit.account_limiter, "record_miss", _boom)

    assert _login(client, HOSPITAL, "wrong").status_code == 401


# ──────────────────────────────────────────── observe mode and health

def test_the_address_budget_observes_by_default(client, clock):
    """Counted, logged -- and allowed. The hop count is unverified, so
    enforcing this budget could lock the whole team out at once."""
    assert login_rate_limit.ADDRESS_MODE == "observe"

    for n in range(login_rate_limit.ADDRESS_MAX_FAILURES + 5):
        resp = _login(client, f"user{n}@example.com", "guess")
        assert resp.status_code == 401, "refused on credentials, not on budget"

    assert _login(client, HOSPITAL, HOSPITAL_PASSWORD).status_code == 200, (
        "observe mode must not refuse a correct password"
    )


def test_the_account_budget_enforces_by_default():
    """Reasoned rather than inherited: this budget is keyed by an HMAC of the
    email and touches no address, so the unresolved proxy hop count cannot
    affect it, and there is no argument for watching an account be brute
    forced without acting."""
    assert login_rate_limit.ACCOUNT_MODE == "enforce"


def test_the_modes_are_reported_on_health(client):
    body = client.get("/api/health").json()["login_limiter"]

    assert body["account_mode"] == "enforce"
    assert body["address_mode"] == "observe"
    assert body["enforcing"] is True
    assert "limiter_failures" in body


def test_health_reports_whether_the_identity_keys_are_present(client):
    assert client.get("/api/health").json()["identity_keys"] == "ok"


def test_a_blank_email_is_an_ordinary_failure_not_a_server_fault(client):
    """`LoginRequest.email` is a plain `str` with no validation, so a caller
    can post `""`.

    Answering `503` would claim the server is at fault for a malformed request
    and -- worse -- would let an anonymous caller inflate `limiter_failures`
    at will, destroying the one counter that means "the limiter is broken".
    """
    before = login_rate_limit.counters["limiter_failures"]

    resp = _login(client, "", "whatever")

    assert resp.status_code == 401
    assert resp.json()["detail"] == "Invalid credentials"
    assert login_rate_limit.counters["limiter_failures"] == before


def test_a_blank_email_still_spends_address_budget(client, clock, enforcing_address):
    """It cannot spend account budget -- there is no account -- but it must
    not be a free way to probe either."""
    for _ in range(login_rate_limit.ADDRESS_MAX_FAILURES):
        _login(client, "", "whatever")

    key = login_rate_limit.address_key(
        type("R", (), {"headers": {}, "client": type("C", (), {"host": "testclient"})()})()
    )
    assert not login_rate_limit.address_limiter.locked(key).allowed


# ─────────────────── the cross-account alarm, which refuses nothing at all

@pytest.fixture()
def low_alarm(monkeypatch):
    """Drop the cross-account threshold to something a test can reach.

    The shipped number is fifty failures in ten minutes; a test that posted
    fifty logins would be measuring the test client rather than the alarm.

    **Both the constant and the counter's pinned budget are patched**, and
    that is a wart worth naming: `global_alarm_counter` is constructed with
    `Budgets(global_threshold=GLOBAL_FAILURE_THRESHOLD)` at import, so the
    constant alone decides the real threshold and the instance alone decides
    the one in force. They cannot disagree in production -- one is built from
    the other -- but a test that patched only one would be asserting against a
    threshold the code was not using.
    """
    monkeypatch.setattr(login_rate_limit, "GLOBAL_FAILURE_THRESHOLD", 6)
    monkeypatch.setattr(
        login_rate_limit.global_alarm_counter, "_budgets",
        rate_limit.Budgets(
            global_threshold=6,
            global_window=login_rate_limit.GLOBAL_FAILURE_WINDOW_SECONDS,
        ),
    )


def _spray(client, count, prefix="nobody"):
    """One guess against each of `count` different accounts.

    The shape that trips no per-key budget: one failure per account, and on
    the address budget a number far below its own limit. If the alarm did not
    exist this would leave no trace beyond the per-attempt `auth.login_failed`
    rows, which is exactly the point.
    """
    for i in range(count):
        _login(client, f"{prefix}{i}@example.test", "guess")


def test_the_alarm_action_is_registered_in_the_closed_set():
    """Without this the row is silently dropped, not rejected.

    `audit.record_refusal` swallows every exception by design, so an action
    missing from `ACTIONS` produces no row and no error -- silence exactly
    where an alarm is supposed to be. The remaining tests would catch it, but
    this one says why it is fatal rather than cosmetic.
    """
    from services import audit

    assert "auth.login_failure_alarm" in audit.ACTIONS


def test_a_spray_across_many_accounts_trips_the_alarm(client, clock, low_alarm):
    before = login_rate_limit.counters["global_alarms"]

    _spray(client, 8)

    assert len(_rows(client, "auth.login_failure_alarm")) == 1
    assert login_rate_limit.counters["global_alarms"] == before + 1


def test_the_spray_that_trips_it_trips_no_per_key_budget(client, clock, low_alarm):
    """The reason the alarm exists, asserted rather than assumed.

    Eight accounts with one failure each is nowhere near the five-failure
    account budget, and eight failures from one address is nowhere near the
    twenty-failure address budget. Both budgets are working correctly and
    both see nothing.
    """
    _spray(client, 8)

    for i in range(8):
        key = login_rate_limit.account_key(f"nobody{i}@example.test")
        assert login_rate_limit.account_limiter.locked(key).allowed

    assert len(_rows(client, "auth.login_failure_alarm")) == 1


def test_the_alarm_fires_once_per_window_not_once_per_failure(client, clock, low_alarm):
    _spray(client, 20)

    assert len(_rows(client, "auth.login_failure_alarm")) == 1


def test_a_new_window_can_alarm_again(client, clock, low_alarm):
    _spray(client, 8)
    assert len(_rows(client, "auth.login_failure_alarm")) == 1

    clock["t"] += login_rate_limit.GLOBAL_FAILURE_WINDOW_SECONDS + 1
    _spray(client, 8, prefix="later")

    assert len(_rows(client, "auth.login_failure_alarm")) == 2


def test_normal_failure_noise_does_not_trip_it(client, clock, low_alarm):
    """Five failures across five accounts, against a threshold of six.

    A real bad morning: a few people mistyping on a shared facility
    connection. An alarm that fired on this would be noise nobody reads,
    which is worse than no alarm, because it teaches a reader to ignore the
    row that matters.
    """
    before = login_rate_limit.counters["global_alarms"]

    _spray(client, 5)

    assert _rows(client, "auth.login_failure_alarm") == []
    assert login_rate_limit.counters["global_alarms"] == before


def test_the_alarm_locks_nobody_out(client, clock, low_alarm, enforcing_address):
    """Twelve failures past a threshold of six, and nothing is refused.

    A global threshold that blocked would let anybody shut the whole team out
    of the dashboard with traffic they do not even have to aim -- a denial of
    service bought for the price of some failed sign-ins, and worse than the
    spray it would prevent.
    """
    lockouts = login_rate_limit.counters["lockouts_started"]
    refused = login_rate_limit.counters["requests_refused"]

    _spray(client, 12)

    assert len(_rows(client, "auth.login_failure_alarm")) == 1
    assert login_rate_limit.counters["lockouts_started"] == lockouts
    assert login_rate_limit.counters["requests_refused"] == refused
    # and an account that was never part of the spray signs in as normal
    assert _login(client, HOSPITAL, HOSPITAL_PASSWORD).status_code == 200


def test_the_alarm_row_names_no_account_and_no_address(client, clock, low_alarm):
    """There is no single subject. The signal is the aggregate, and naming
    one of the accounts caught up in it would be both arbitrary and an
    identifier in a row that does not need one."""
    _spray(client, 8)

    row = _rows(client, "auth.login_failure_alarm")[0]
    details = json.loads(row.details)

    assert details["locked_out"] is False
    assert details["threshold"] == 6
    assert details["failures_in_window"] >= 6
    assert not row.allowed

    blob = json.dumps(details) + str(row.object_id) + str(row.object_type)
    assert "example.test" not in blob
    assert "nobody" not in blob
    assert "testclient" not in blob


def test_the_alarm_survives_the_limiter_being_switched_off(
    client, clock, low_alarm, monkeypatch
):
    """Disabling the control must not blind the thing that watches it.

    `LOGIN_RATE_LIMIT_ENABLED=false` is the switch to pull if the limiter
    misfires in the field. If the alarm rode the address budget's
    `record_miss()` -- which returns early on a disabled limiter -- that
    switch would also stop the only signal that sees a spray at all. It
    counts on an instance of its own so that it does not.
    """
    from dataclasses import replace

    for limiter in (login_rate_limit.account_limiter,
                    login_rate_limit.address_limiter):
        monkeypatch.setattr(
            limiter, "_budgets", replace(limiter._budgets, enabled=False)
        )

    _spray(client, 8)

    assert len(_rows(client, "auth.login_failure_alarm")) == 1


def test_a_failure_with_no_email_still_counts_toward_the_alarm(
    client, clock, low_alarm
):
    """One failed sign-in is one counted event, parsed email or not.

    This is why the alarm counts on its own instance rather than on a budget.
    Fed from the account budget it would count nothing here, because a blank
    email has no account key; fed from both budgets it would count a parsed
    email twice. Either way the threshold would mean something other than
    what it says.
    """
    for _ in range(8):
        _login(client, "", "guess")

    assert len(_rows(client, "auth.login_failure_alarm")) == 1


def test_the_counter_is_named_for_the_event_it_counts(client):
    """`global_miss_alarms` would be the lookup's word. There is no such
    thing as a miss on this route, and a health field named for the wrong
    event is a documentation defect that surfaces on a dashboard rather than
    in a file somebody might reread."""
    body = login_rate_limit.snapshot()

    assert "global_alarms" in body
    assert "global_miss_alarms" not in body
    assert body["global_alarm"] in {"on", "off"}
