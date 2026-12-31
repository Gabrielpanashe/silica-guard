"""Rate limiting and lockout for `POST /api/auth/login`.

The sliding-window arithmetic is `services/rate_limit.Limiter`; this module is
the **policy**, and the policy is different enough from the referral lookup's
that putting it in the same file would make that file's own docstring a lie.
`rate_limit` opens with "IT FAILS **OPEN**, AND THAT IS DELIBERATE" as a
module-wide claim. Login fails **closed**. Two opposite safety contracts under
one heading is prose asserting a property the code does not have, which is the
defect this repository keeps finding -- so the mechanism is shared and the
policy is not.

TWO KEYS, TWO BUDGETS, TWO DIFFERENT ATTACKS
--------------------------------------------
  * **by account** -- a keyed HMAC of the normalised email. Catches credential
    stuffing and brute force against one account, from however many addresses.
  * **by caller address** -- catches a password spray: one or two guesses
    against each of many accounts from one place, which trips no single
    account's budget at all.

Neither sees the other's attack, which is why there are two and why their
budgets are separate numbers rather than one shared ceiling.

THE EMAIL IS NEVER STORED, LOGGED OR COMPARED IN THE CLEAR
----------------------------------------------------------
The account key is `crypto.keyed_hash(email, "login_email")` -- the same keyed,
domain-separated HMAC the identity columns use, under the same key. It is a
bucket key and nothing else: never joined to a person, never written to
`persons`, never a matching key. `login_email` is in `crypto.PURPOSES` with
that stated beside it, so nobody later reads it as an identity column.

Domain separation means a login bucket key cannot collide with a phone or
national-id hash even for the same string, which is why this does not need a
key of its own -- and a second key would be a second thing to configure,
rotate and forget.

IT FAILS **CLOSED**
-------------------
If the limiter raises, the request is refused with **503**. The opposite of
the lookup, for the opposite reason: a lookup that refuses wrongly corrupts
referral completion, the one number the pilot exists to produce, while a login
that *allows* wrongly removes the only control on an unauthenticated,
unlimited guessing surface. There is no referral data behind this route, only
credentials, and a dashboard that is briefly unreachable is recoverable in a
way a guessed administrator password is not.

A missing `IDENTITY_HMAC_KEY` is the same answer, and it is **new behaviour**:
login did not depend on that variable before this module. `auth.py` already
503s on a missing `SECRET_KEY` for the same reason, so the shape is not new.
`GET /api/health` reports `identity_keys` so it is visible before a demo
rather than at the sign-in box.

EVERY FAILURE LOOKS THE SAME FROM OUTSIDE
------------------------------------------
A wrong password, an unknown account and a locked-out account all return the
**same 401 and the same string**, and a locked-out caller gets **no
`Retry-After`**. That is a deliberate difference from the lookup's `429`:

  * a `429` would confirm the account exists and that the guessing was
    noticed, which tells an attacker what to do next;
  * `Retry-After` would tell them exactly how long to sleep.

The cost is real and is not hidden: a legitimate user who is locked out sees
"Invalid credentials" and cannot be told why. There is no way to tell them
without telling an attacker the same thing, so the user is told nothing and
`docs/NOTE_FOR_TAKUDZWA_LOGIN_LOCKOUT.md` asks the dashboard to say what it
honestly can.

TIME BASED ONLY, NEVER PERMANENT
---------------------------------
A lockout expires. Nothing here can disable an account, and no administrator
has to unlock anything -- an account-keyed lockout that persisted would let
anybody who knows an email address keep its owner out indefinitely.

That attack still exists in miniature: an attacker who knows an email can burn
its budget and lock it for `LOGIN_LOCKOUT_SECONDS`. It is inherent to keying by
account, which is what catches distributed stuffing, and the mitigation is that
the window is short. Fifteen minutes is a nuisance; a day would be a weapon.

THE CROSS-ACCOUNT ALARM -- ADDED 31 DECEMBER, AND IT NEVER REFUSES
------------------------------------------------------------------
Both budgets above are per key, and a wide spray trips neither: one guess
against each of ten thousand accounts, from ten thousand addresses, is one
failure per account and one per address. Nothing is locked out and nothing is
wrong, and that is the shape somebody with a list of emails and a botnet would
choose precisely because it is invisible to per-key counting.

So failures are also counted **across every account and every address** in a
rolling window. Above `LOGIN_GLOBAL_FAILURE_THRESHOLD`, one warning and one
audit row per window.

**It cannot refuse, lock out or delay anybody, and that is not a limitation.**
A global threshold that blocked would hand any attacker a way to lock the
entire team out of the dashboard with traffic they do not even have to aim --
a denial of service bought for the price of some failed sign-ins, and worse
than the spray it would prevent. The alarm's whole job is to make a spray
*visible*: nobody is watching this log continuously today, which is why the
audit row exists and why `GET /api/health` carries the count.

**It is per process, like everything else here.** Two instances halve its
sensitivity rather than doubling the threshold, which is the safe direction
for an alarm but is still a reason it needs revisiting with staging.

WHAT IS STILL NOT HERE
----------------------
Nothing alerts a human. The row and the warning are written where somebody
has to go and look. Routing them anywhere -- email, a dashboard tile, a
pager -- is not built and is not pretended to be.
"""

from __future__ import annotations

import logging
import os

from services.rate_limit import Budgets, Decision, Limiter

logger = logging.getLogger("silicaguard.login_rate_limit")


def _mode(*names: str, default: str) -> str:
    """First of `names` that is set, else `RATE_LIMIT_MODE`, else `default`."""
    for name in names:
        value = os.getenv(name)
        if value:
            return value.strip().lower()
    shared = os.getenv("RATE_LIMIT_MODE")
    return shared.strip().lower() if shared else default


#: **Enforces by default**, and that is reasoned rather than inherited. The
#: account budget is keyed by an HMAC of the email and touches no address at
#: all, so the unresolved `TRUSTED_PROXY_HOPS` question -- the reason the
#: referral lookup ships in `observe` -- cannot affect it. There is no safety
#: argument for watching an account be brute forced without acting.
ACCOUNT_MODE = _mode("LOGIN_ACCOUNT_RATE_LIMIT_MODE", default="enforce")

#: **Observes by default, for exactly the reason the lookup does.** This budget
#: is keyed by the caller address. If an unexpected layer sits in front of
#: Render, every caller keys to that layer's address, the budget is consumed by
#: everybody at once, and the dashboard becomes unreachable for the whole team
#: on the first run of failed logins. `tools/xff_probe/` settles the hop count;
#: flip this to `enforce` once it has.
ADDRESS_MODE = _mode("LOGIN_ADDRESS_RATE_LIMIT_MODE", default="observe")

#: Failed logins against one account before it locks. Tight: nobody mistypes
#: their own password five times in a quarter of an hour without noticing.
ACCOUNT_MAX_FAILURES = int(os.getenv("LOGIN_ACCOUNT_MAX_FAILURES", "5"))

#: Failed logins from one address, across every account, before it locks.
#: Looser than the account budget because a facility shares an address and
#: several people may be having a bad morning -- but far below the thousands a
#: spray needs.
ADDRESS_MAX_FAILURES = int(os.getenv("LOGIN_ADDRESS_MAX_FAILURES", "20"))

FAILURE_WINDOW_SECONDS = int(os.getenv("LOGIN_FAILURE_WINDOW", "900"))
LOCKOUT_SECONDS = int(os.getenv("LOGIN_LOCKOUT_SECONDS", "900"))

#: Total login requests from one address per window, successful or not. A
#: ceiling on traffic rather than on failures, well above anything a team of
#: dashboard users generates.
ADDRESS_MAX_ATTEMPTS = int(os.getenv("LOGIN_ADDRESS_MAX_ATTEMPTS", "120"))
ATTEMPT_WINDOW_SECONDS = int(os.getenv("LOGIN_ATTEMPT_WINDOW", "300"))

#: The switch to pull if it misfires in the field.
ENABLED = os.getenv("LOGIN_RATE_LIMIT_ENABLED", "true").lower() != "false"

#: Failed sign-ins across **every** account and address in a rolling window,
#: above which one warning and one audit row are written. Never a refusal.
#:
#: **Fifty in ten minutes is an operational estimate, not an evidence-backed
#: figure**, and it is said plainly because `docs/FIGURES.md` governs every
#: number that describes the world and this one describes only our own
#: traffic. The reasoning: the dashboard has a handful of users, so a bad
#: morning across the whole team is a few failures, and fifty is far above
#: that and far below the thousands a spray needs to be worth running. It
#: should be re-set from observed data once there is any -- too low and the
#: row is noise nobody reads, which is worse than no row at all.
GLOBAL_FAILURE_THRESHOLD = int(os.getenv("LOGIN_GLOBAL_FAILURE_THRESHOLD", "50"))
GLOBAL_FAILURE_WINDOW_SECONDS = int(os.getenv("LOGIN_GLOBAL_FAILURE_WINDOW", "600"))

#: Its own switch, separate from `ENABLED`. Turning the *limiter* off during
#: an incident should not also blind the thing that tells you an incident is
#: happening, so the alarm survives `LOGIN_RATE_LIMIT_ENABLED=false`. That is
#: why it counts on an instance of its own rather than riding the address
#: budget's `record_miss()`, which returns early when the limiter is off.
GLOBAL_ALARM_ENABLED = (
    os.getenv("LOGIN_GLOBAL_ALARM_ENABLED", "true").lower() != "false"
)


#: Counters for `GET /api/health`. Separate from the lookup's dict: one
#: surface's lockouts must never be read as another's.
counters: dict[str, int] = {
    "limiter_failures": 0,
    "lockouts_started": 0,
    "requests_refused": 0,
    #: Not `global_miss_alarms`: there is no such thing as a miss on this
    #: route. The counted event is a failed sign-in, and a counter named for
    #: the wrong event is a documentation defect that shows up on a health
    #: check rather than in a file somebody might reread.
    "global_alarms": 0,
}


#: No attempt ceiling on the account budget, deliberately: a ceiling on
#: *requests* naming an account would let anybody lock an account out without
#: even guessing at a password. Only failures count against an account.
account_limiter = Limiter(
    budgets=Budgets(
        # Never consulted: `check()` is not called on this instance, only
        # `locked()`, which reads the lockout without recording an attempt.
        max_attempts=None,
        attempt_window=ATTEMPT_WINDOW_SECONDS,
        max_misses=ACCOUNT_MAX_FAILURES,
        miss_window=FAILURE_WINDOW_SECONDS,
        lockout_seconds=LOCKOUT_SECONDS,
        enabled=ENABLED,
    ),
    counters=counters,
    global_alarm=False,
    label="login-account",
)

address_limiter = Limiter(
    budgets=Budgets(
        max_attempts=ADDRESS_MAX_ATTEMPTS,
        attempt_window=ATTEMPT_WINDOW_SECONDS,
        max_misses=ADDRESS_MAX_FAILURES,
        miss_window=FAILURE_WINDOW_SECONDS,
        lockout_seconds=LOCKOUT_SECONDS,
        enabled=ENABLED,
    ),
    counters=counters,
    global_alarm=False,
    label="login-address",
)


#: **A counter, not a limiter.** It holds no per-key buckets and is never
#: asked whether a caller may proceed -- `note_global_event()` is the only
#: method called on it. It exists as a separate instance rather than as a flag
#: on `address_limiter` for two reasons: the address budget's `record_miss()`
#: returns early when the limiter is disabled, which would take the alarm down
#: with the control it is meant to watch over; and feeding the alarm from a
#: budget would make one failed sign-in count once or twice depending on
#: whether the email parsed, which is the sort of off-by-one that makes a
#: threshold meaningless.
global_alarm_counter = Limiter(
    budgets=Budgets(
        global_threshold=GLOBAL_FAILURE_THRESHOLD,
        global_window=GLOBAL_FAILURE_WINDOW_SECONDS,
    ),
    counters=counters,
    global_alarm=GLOBAL_ALARM_ENABLED,
    global_counter_key="global_alarms",
    label="login-global",
)


def snapshot() -> dict[str, object]:
    """What `/api/health` reports. Counts only -- never an address, never an
    email, never a hash of one."""
    return {
        "account_mode": ACCOUNT_MODE if ENABLED else "off",
        "address_mode": ADDRESS_MODE if ENABLED else "off",
        #: Not a mode. The alarm cannot refuse, so `observe` and `enforce`
        #: would describe identical behaviour, and a field that reports a
        #: distinction the code does not make is worse than no field.
        "global_alarm": "on" if GLOBAL_ALARM_ENABLED else "off",
        "enforcing": ENABLED and ACCOUNT_MODE == "enforce",
        **counters,
    }


def account_key(email: str) -> str | None:
    """`acct:<keyed HMAC of the normalised email>`, or None for no email.

    **None rather than an exception for a blank email**, because
    `LoginRequest.email` is a plain `str` with no validation: a caller can post
    `""`. Treating that as a limiter fault would answer `503` -- which claims
    the server is at fault for a malformed request -- and, worse, would let an
    anonymous caller inflate `limiter_failures` at will, destroying the one
    counter that is supposed to mean "the limiter is broken". A blank email
    cannot match an account, so it is an ordinary failed sign-in that spends
    address budget and no account budget.

    Raises `crypto.KeyMissingError` when `IDENTITY_HMAC_KEY` is absent. That
    one *is* a server fault and is handled as a refusal, because this module
    fails closed.
    """
    from services import crypto

    if not crypto.normalise_email(email):
        return None
    return f"acct:{crypto.keyed_hash(email, 'login_email')}"


def address_key(request) -> str:
    """The caller address, through the one module that interprets a
    forwarding header."""
    from services.client_address import client_address

    return f"ip:{client_address(request)}"


def reset() -> None:
    """Between tests. Module-level state shared by every test that posts a
    login would otherwise make one file break the next, with which file
    breaking depending on collection order."""
    account_limiter.reset()
    address_limiter.reset()
    global_alarm_counter.reset()


# ───────────────────────────────────────────── what the route calls

#: The one string every failure returns. A wrong password, an unknown account
#: and a locked-out account are indistinguishable from outside, which is the
#: point: a distinct message for a lockout would confirm the account exists and
#: that the guessing was noticed.
GENERIC_FAILURE = "Invalid credentials"


def _refuse_generic():
    from fastapi import HTTPException

    return HTTPException(status_code=401, detail=GENERIC_FAILURE)


def _refuse_unavailable():
    """Fail closed. 503 rather than 401, because the caller has not been
    judged -- the server could not judge them."""
    from fastapi import HTTPException

    return HTTPException(
        status_code=503,
        detail=(
            "Sign-in is temporarily unavailable on this server. No attempt "
            "has been recorded against this account."
        ),
    )


def _note_lockout(budget: str, decision, *, rid: str | None, object_id: str | None) -> None:
    """One audit row when a lockout begins, and none afterwards.

    Never the email, never the address. The account row carries the keyed
    hash, which is the same form the identity columns use and is not readable
    back into an address; the address row carries no identifier at all, exactly
    as the referral-lookup limiter's rows do not.
    """
    from services import audit

    logger.warning(
        "login lockout started on the %s budget for %ds (mode %s). Nobody is "
        "locked out permanently and no account has been disabled.",
        budget, decision.retry_after or LOCKOUT_SECONDS,
        ACCOUNT_MODE if budget == "account" else ADDRESS_MODE,
    )
    audit.record_refusal(
        None, "auth.login_locked_out",
        object_type="login_account" if budget == "account" else "login_source",
        object_id=object_id,
        request_id=rid,
        details={
            "budget": budget,
            "reason": "login_lockout",
            "lockout_seconds": decision.retry_after or LOCKOUT_SECONDS,
            "mode": ACCOUNT_MODE if budget == "account" else ADDRESS_MODE,
            "permanent": False,
        },
    )


def _note_global_alarm(*, rid: str | None) -> None:
    """One warning and one audit row per window when failed sign-ins across
    **every** account cross the threshold.

    Nobody is refused, delayed or locked out by this, and the row says so in
    `locked_out: False` so a reader of `GET /api/v2/audit/refusals` is not
    left wondering whether somebody was shut out.

    It carries **no account and no address** -- not even a hashed one. There
    is no single subject: the signal is the aggregate, and naming any one of
    the accounts caught up in it would both be arbitrary and put an identifier
    in a row that does not need one.
    """
    from services import audit

    total = global_alarm_counter.global_event_count()
    logger.warning(
        "login cross-account failure alarm: %d failed sign-ins across all "
        "accounts and addresses in the last %ds (threshold %d). **Nobody has "
        "been locked out by this; it is an alert.** Check whether the "
        "failures name many different accounts, which is a spray, or few, "
        "which is more likely a broken client.",
        total, GLOBAL_FAILURE_WINDOW_SECONDS, GLOBAL_FAILURE_THRESHOLD,
    )
    audit.record_refusal(
        None, "auth.login_failure_alarm",
        object_type="login", object_id="(cross-account failure alarm)",
        request_id=rid,
        details={
            "reason": "global_failure_threshold",
            "failures_in_window": total,
            "threshold": GLOBAL_FAILURE_THRESHOLD,
            "window_seconds": GLOBAL_FAILURE_WINDOW_SECONDS,
            "locked_out": False,
        },
    )


def check(request, email: str, *, rid: str | None = None) -> tuple[str | None, str]:
    """Refuse a locked-out caller **before** a password is verified.

    Returns `(account_key, address_key)` for the route to pass back to
    `record_failure()` or `record_success()`.

    Called before `authz.authenticate()` so a locked-out caller costs no
    scrypt, which also removes the timing difference between a known and an
    unknown account for the duration of a lockout.

    Raises `HTTPException(401)` with the generic string when a budget is
    exhausted in `enforce` mode, and `HTTPException(503)` if the limiter
    itself cannot answer.
    """
    from fastapi import HTTPException

    try:
        akey = account_key(email)
        ikey = address_key(request)
        account = (
            account_limiter.locked(akey) if akey else Decision(allowed=True)
        )
        address = address_limiter.check(ikey)
    except HTTPException:
        raise
    except Exception as exc:
        # **The exception type only.** Not the message, which can carry an
        # email, and not the key. The counter is what makes a silent,
        # repeating fault visible from `/api/health`.
        counters["limiter_failures"] += 1
        logger.warning(
            "login limiter failed (%s); refusing the request. Total failures "
            "this process: %d", type(exc).__name__, counters["limiter_failures"],
        )
        raise _refuse_unavailable() from None

    for budget, decision, mode in (
        ("account", account, ACCOUNT_MODE),
        ("address", address, ADDRESS_MODE),
    ):
        if decision.allowed:
            continue
        # **No audit row here.** The one row for a lockout is written by
        # `record_failure()` at the moment it starts -- "one audit row when a
        # lockout starts, not one per attempt". A row on each refused request
        # afterwards is the unbounded write C1 exists to remove, and this
        # route is unauthenticated too. An exhausted *attempt* ceiling is not
        # a lockout and gets no row either: it is traffic shaping, visible
        # through `requests_refused` on `/api/health`.
        if mode != "enforce":
            logger.info(
                "login limiter would have refused this request (%s budget, "
                "%s); observe mode, allowing it", budget, decision.reason,
            )
            continue
        counters["requests_refused"] += 1
        raise _refuse_generic()

    return akey, ikey


def record_failure(keys: tuple[str | None, str], *, rid: str | None = None) -> None:
    """After credentials did not verify. Never raises.

    A fault here must not turn a correct 401 into a 503: the caller has
    already been judged and judged wrongly-credentialled, so the only thing
    at stake is whether this failure counted. That is recorded in
    `limiter_failures` and the 401 still goes out.
    """
    akey, ikey = keys
    alarm = False
    try:
        account = (
            account_limiter.record_miss(akey) if akey else Decision(allowed=True)
        )
        address = address_limiter.record_miss(ikey)
        # Counted once per failed sign-in whether or not the email parsed, and
        # whether or not the limiter is enabled. See `global_alarm_counter`.
        alarm = global_alarm_counter.note_global_event()
    except Exception as exc:
        counters["limiter_failures"] += 1
        logger.warning(
            "login limiter failed recording a failure (%s); the attempt was "
            "not counted. Total failures this process: %d",
            type(exc).__name__, counters["limiter_failures"],
        )
        return

    if account.lockout_started and akey:
        _note_lockout("account", account, rid=rid, object_id=akey.removeprefix("acct:"))
    if address.lockout_started:
        _note_lockout("address", address, rid=rid, object_id=None)
    if alarm:
        _note_global_alarm(rid=rid)


def record_success(keys: tuple[str | None, str]) -> None:
    """After credentials verified. Clears both failure counts.

    Someone who mistypes twice and then signs in holds the password, which is
    the thing the failure budget is trying to distinguish. Never raises, for
    the same reason as `record_failure()`.
    """
    akey, ikey = keys
    try:
        if akey:
            account_limiter.record_hit(akey)
        address_limiter.record_hit(ikey)
    except Exception as exc:
        counters["limiter_failures"] += 1
        logger.warning(
            "login limiter failed clearing a success (%s). Total failures "
            "this process: %d", type(exc).__name__, counters["limiter_failures"],
        )
