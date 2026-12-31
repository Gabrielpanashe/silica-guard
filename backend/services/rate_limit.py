"""Rate limiting and lockout for the public referral lookup.

`routers/referral_lookup.py` is the most exposed identified-data surface in the
system: **no login, and a six-character code space.** Until now its own
comments recorded that rate limiting was Phase Two and that the audit log was
the only control -- and that an unauthenticated caller could add one audit row
per attempt, which is detection bought with an unbounded write.

This module is the prevention half. It is deliberately small.

WHAT IT COUNTS, AND WHY MISSES SEPARATELY
-----------------------------------------
Two budgets per caller:

  * **attempts** -- every request, successful or not. A ceiling on traffic.
  * **misses** -- requests for a code that does not exist. This is the one
    that matters, because **enumeration is made of misses**. A hospital clerk
    typing codes off SMS messages hits almost none: the code is in their hand.
    Somebody walking the code space hits almost nothing else.

So the miss budget can be tight while the attempt ceiling stays generous, and
a busy facility is not punished for being busy.

A successful lookup does not consume miss budget, and it **clears** the miss
count for that caller: a clerk who mistypes twice and then succeeds has
demonstrated they hold real codes.

WHAT IT DOES TO THE AUDIT LOG
-----------------------------
Once a caller is locked out, per-attempt audit rows stop. One row is written
when the lockout begins, and the attempts refused during it are counted and
reported on the row that ends it. That is the write amplification closed:
a caller who keeps hammering a locked-out key writes nothing further.

Detection is not lost -- a lockout row is a louder signal than a run of
individual refusals, and `GET /api/v2/audit/refusals` still surfaces it.

IT FAILS **OPEN**, AND THAT IS DELIBERATE
-----------------------------------------
If anything in here raises, the request is allowed through.

That is the wrong default for most security controls and the right one here.
This route is a hospital's only way to confirm that a referred miner attended,
and **referral completion is the metric the whole system is judged on**. A bug
in a limiter that silently locked out every facility would corrupt the one
number the pilot exists to produce, and it would look like miners not
attending rather than like a software fault. An enumeration window is
recoverable; a hole in the completion data is not.

The limiter is pure in-memory arithmetic, so the realistic failure is a bug in
this file rather than an outage, and failing open bounds what that bug can
cost.

PER PROCESS, NOT PER DEPLOYMENT
-------------------------------
State is in memory. One free-tier instance makes that equivalent to
per-deployment; more than one instance makes each limit per-instance, and a
restart or a sleep/wake clears it.

That is stated rather than hidden, and it is still the right trade today: the
alternative is a table, and a table is a write per attempt, which is the
problem this module exists to remove. When there is more than one instance,
this wants a shared store -- and by then there is a staging environment to
test one in.
"""

from __future__ import annotations

import logging
import os
import threading
import time
from dataclasses import dataclass, field

logger = logging.getLogger("silicaguard.rate_limit")

#: Requests per window per caller, hit or miss. Generous: a facility with
#: several clerks sits behind one address.
MAX_ATTEMPTS = int(os.getenv("LOOKUP_MAX_ATTEMPTS", "60"))
ATTEMPT_WINDOW_SECONDS = int(os.getenv("LOOKUP_ATTEMPT_WINDOW", "300"))

#: Unknown codes per window before a lockout. Tight, because a caller holding
#: real codes does not generate these.
MAX_MISSES = int(os.getenv("LOOKUP_MAX_MISSES", "10"))
MISS_WINDOW_SECONDS = int(os.getenv("LOOKUP_MISS_WINDOW", "600"))

#: How long a lockout lasts. Long enough to make walking the code space
#: pointless, short enough that a mistaken lockout clears within a shift.
LOCKOUT_SECONDS = int(os.getenv("LOOKUP_LOCKOUT_SECONDS", "900"))

#: Turns the whole thing off. For a test that needs the unlimited behaviour,
#: and as the switch to pull if it ever misfires in the field.
ENABLED = os.getenv("LOOKUP_RATE_LIMIT_ENABLED", "true").lower() != "false"

#: **observe** counts, logs and audits exactly as enforce does, and refuses
#: nothing. **enforce** also returns 429.
#:
#: Production starts in `observe` deliberately. `TRUSTED_PROXY_HOPS` is right
#: under either of Render's possible header behaviours (see
#: `services/client_address.py`), but whether the hop COUNT is one is not yet
#: verified -- `tools/xff_probe/` exists to settle it. If an unexpected layer
#: sits in front of Render, every caller would key to that layer's address and
#: `enforce` would lock out the world on the first run of misses. Observe mode
#: produces the same audit rows and warnings with none of that risk, so the
#: numbers can be read before anything is refused.
#:
#: Flip to `enforce` once the probe confirms the hop count.
MODE = os.getenv("LOOKUP_RATE_LIMIT_MODE", "observe").strip().lower()

#: Misses across ALL callers in a rolling window. Above this, one audit row
#: and one warning per window -- and **nothing is ever locked out because of
#: it**. A distributed walk of the code space shows up here and nowhere else:
#: a thousand callers making nine misses each trips no per-caller budget at
#: all, and that is exactly the shape an attacker with a botnet would choose.
#: It alerts rather than blocks, because a global threshold that blocked would
#: let one attacker deny the service to every hospital.
GLOBAL_MISS_THRESHOLD = int(os.getenv("LOOKUP_GLOBAL_MISS_THRESHOLD", "100"))
GLOBAL_MISS_WINDOW_SECONDS = int(os.getenv("LOOKUP_GLOBAL_MISS_WINDOW", "600"))


#: Counters a health check or an admin route can report. Process-local and
#: monotonic; they reset when the process does, like everything else here.
counters: dict[str, int] = {
    "limiter_failures": 0,
    "lockouts_started": 0,
    "requests_refused": 0,
    "global_miss_alarms": 0,
}


def snapshot() -> dict[str, object]:
    """What `/api/health` reports. Counts only -- never an address, never a
    code, never anything about a person."""
    return {
        "mode": MODE if ENABLED else "off",
        "enforcing": ENABLED and MODE == "enforce",
        **counters,
    }


@dataclass(frozen=True)
class Budgets:
    """One set of numbers for one `Limiter`.

    **`None` means "read the module global at call time", and that is load
    bearing rather than lazy.** The lookup limiter's tests monkeypatch
    `rate_limit.MAX_ATTEMPTS`, `rate_limit.ENABLED` and the rest *after* the
    fixture has constructed the limiter. Capturing the numbers in
    `__init__` would make every one of those patches silently do nothing --
    the tests would still pass, against the unpatched defaults, which is worse
    than failing. Resolving per call keeps that behaviour exactly as it was.

    A second limiter (the login surface) pins its own numbers instead, because
    its budgets have nothing to do with a facility's lookup traffic.
    """

    max_attempts: int | None = None
    attempt_window: int | None = None
    max_misses: int | None = None
    miss_window: int | None = None
    lockout_seconds: int | None = None
    enabled: bool | None = None
    #: The cross-caller alarm's numbers. `None` reads the module global, like
    #: every field above. A surface whose counted event is not a lookup miss
    #: pins its own: fifty failed sign-ins in ten minutes and a hundred
    #: unknown referral codes in ten minutes are not the same signal and must
    #: not share a threshold.
    global_threshold: int | None = None
    global_window: int | None = None


@dataclass
class Decision:
    """What the caller may do, and what the route should log."""

    allowed: bool
    #: Seconds to wait, for the `Retry-After` header. None when allowed.
    retry_after: int | None = None
    #: Short machine-readable cause: "attempt_rate" or "miss_lockout".
    reason: str | None = None
    #: True only on the request that STARTS a lockout. The route writes one
    #: audit row then and none afterwards.
    lockout_started: bool = False
    #: Attempts refused since the lockout began, reported once at its start
    #: and then suppressed. Lets a reader see the scale without a row each.
    suppressed: int = 0
    #: True exactly once per window, when misses across ALL callers cross the
    #: global threshold. Alerts; never refuses.
    global_alarm: bool = False


@dataclass
class _Bucket:
    attempts: list[float] = field(default_factory=list)
    misses: list[float] = field(default_factory=list)
    locked_until: float = 0.0
    suppressed: int = 0


class Limiter:
    """Fixed-size sliding windows per caller key. Thread-safe.

    Thread-safety is not decoration: uvicorn runs the route in a worker thread
    and APScheduler runs jobs in another, so two callers can reach the same
    bucket at once.
    """

    def __init__(
        self,
        *,
        budgets: "Budgets | None" = None,
        counters: dict[str, int] | None = None,
        global_alarm: bool = True,
        global_counter_key: str = "global_miss_alarms",
        label: str = "referral-lookup",
    ) -> None:
        #: Which numbers this instance uses. See `Budgets`.
        self._budgets = budgets or Budgets()
        #: Where this instance's counters live. The lookup limiter is handed
        #: the module-level dict so `/api/health` keeps reporting the same
        #: keys; another surface gets its own, because one surface's lockouts
        #: must not be read as another's.
        self.counters = counters if counters is not None else {
            "limiter_failures": 0,
            "lockouts_started": 0,
            "requests_refused": 0,
            "global_miss_alarms": 0,
        }
        #: Whether this instance runs the cross-caller alarm. A surface that
        #: does not want it says so rather than inheriting it by accident.
        self._global_alarm_enabled = global_alarm
        #: Which counter the alarm increments. The lookup counts *misses* and
        #: says so; the login surface counts *failures* and must not claim to
        #: have counted misses, because there is no such thing on that route.
        #: A name that describes the wrong event is the cheapest kind of
        #: documentation defect and the hardest to notice on a dashboard.
        self._global_counter_key = global_counter_key
        #: What a log line from this instance calls itself.
        self._label = label
        self._buckets: dict[str, _Bucket] = {}
        self._lock = threading.Lock()
        #: The counted event across every caller, for the global alarm: a
        #: miss on the lookup, a failed sign-in on the login surface.
        self._global_events: list[float] = []
        #: When the current alarm window started, so one window produces one
        #: audit row and one warning rather than one per event.
        self._global_alarm_until: float = 0.0

    # ── internals ──────────────────────────────────────────────────────
    #: Each of these returns this instance's number, or the module global when
    #: the instance did not pin one. See `Budgets` for why it is per call.
    @property
    def _enabled(self) -> bool:
        return ENABLED if self._budgets.enabled is None else self._budgets.enabled

    @property
    def _max_attempts(self) -> int:
        v = self._budgets.max_attempts
        return MAX_ATTEMPTS if v is None else v

    @property
    def _attempt_window(self) -> int:
        v = self._budgets.attempt_window
        return ATTEMPT_WINDOW_SECONDS if v is None else v

    @property
    def _max_misses(self) -> int:
        v = self._budgets.max_misses
        return MAX_MISSES if v is None else v

    @property
    def _miss_window(self) -> int:
        v = self._budgets.miss_window
        return MISS_WINDOW_SECONDS if v is None else v

    @property
    def _lockout_seconds(self) -> int:
        v = self._budgets.lockout_seconds
        return LOCKOUT_SECONDS if v is None else v

    @property
    def _global_threshold(self) -> int:
        v = self._budgets.global_threshold
        return GLOBAL_MISS_THRESHOLD if v is None else v

    @property
    def _global_window(self) -> int:
        v = self._budgets.global_window
        return GLOBAL_MISS_WINDOW_SECONDS if v is None else v

    @staticmethod
    def _prune(stamps: list[float], now: float, window: int) -> None:
        cutoff = now - window
        while stamps and stamps[0] < cutoff:
            stamps.pop(0)

    def _bucket(self, key: str) -> _Bucket:
        bucket = self._buckets.get(key)
        if bucket is None:
            bucket = _Bucket()
            self._buckets[key] = bucket
        return bucket

    # ── the three calls a route makes ─────────────────────────────────
    def check(self, key: str, *, now: float | None = None) -> Decision:
        """Before handling the request."""
        if not self._enabled:
            return Decision(allowed=True)
        now = time.monotonic() if now is None else now
        with self._lock:
            bucket = self._bucket(key)

            if bucket.locked_until > now:
                bucket.suppressed += 1
                return Decision(
                    allowed=False,
                    retry_after=int(bucket.locked_until - now) + 1,
                    reason="miss_lockout",
                    suppressed=bucket.suppressed,
                )

            self._prune(bucket.attempts, now, self._attempt_window)
            if len(bucket.attempts) >= self._max_attempts:
                return Decision(
                    allowed=False,
                    retry_after=int(bucket.attempts[0] + self._attempt_window - now) + 1,
                    reason="attempt_rate",
                )

            bucket.attempts.append(now)
            return Decision(allowed=True)

    def locked(self, key: str, *, now: float | None = None) -> Decision:
        """Whether this key is locked out, **without recording an attempt.**

        `check()` appends to the attempt window, which is right for a key that
        is an address and wrong for a key that is an account: a ceiling on
        requests *naming* an account would let anybody lock that account out
        without guessing at a password at all. The login limiter's account
        budget therefore counts failures and nothing else, and reads its
        lockout state through here.

        Still increments `suppressed`, because that is what puts the scale of
        a refused run on the one audit row rather than on a row each.
        """
        if not self._enabled:
            return Decision(allowed=True)
        now = time.monotonic() if now is None else now
        with self._lock:
            bucket = self._bucket(key)
            if bucket.locked_until > now:
                bucket.suppressed += 1
                return Decision(
                    allowed=False,
                    retry_after=int(bucket.locked_until - now) + 1,
                    reason="locked_out",
                    suppressed=bucket.suppressed,
                )
            return Decision(allowed=True)

    def _safe(self, fn, *args, **kwargs):
        """Run a bucket operation, swallowing a fault.

        Same reasoning as `enforce()`: this is a defence against enumeration,
        not a safety control, and it must never turn a hospital's attendance
        confirmation into a 500.
        """
        try:
            return fn(*args, **kwargs)
        except Exception:
            logger.exception("%s limiter failed; allowing the request", self._label)
            return Decision(allowed=True)

    def record_miss(self, key: str, *, now: float | None = None) -> Decision:
        """After a lookup found nothing. Returns the lockout decision, so the
        route knows whether to write the one audit row."""
        if not self._enabled:
            return Decision(allowed=True)
        now = time.monotonic() if now is None else now
        with self._lock:
            bucket = self._bucket(key)
            self._prune(bucket.misses, now, self._miss_window)
            bucket.misses.append(now)
            global_alarm = self._note_global_event(now)

            if len(bucket.misses) >= self._max_misses and bucket.locked_until <= now:
                bucket.locked_until = now + self._lockout_seconds
                bucket.suppressed = 0
                self.counters["lockouts_started"] += 1
                return Decision(
                    allowed=False,
                    retry_after=self._lockout_seconds,
                    reason="miss_lockout",
                    lockout_started=True,
                    global_alarm=global_alarm,
                )
            return Decision(allowed=True, global_alarm=global_alarm)

    def _note_global_event(self, now: float) -> bool:
        """Count one event against every caller's total. Caller holds the lock.

        Returns True exactly once per window when the threshold is crossed, so
        the route writes one audit row and logs one warning rather than one
        per event. **It never locks anybody out** -- a global threshold that
        blocked would let one attacker deny the lookup to every hospital, or
        the dashboard to the whole team, which is a worse outcome than the
        enumeration or the spray it would prevent.

        The counted event is whatever the surface calls `record_miss()` or
        `note_global_event()` for: an unknown referral code on the lookup, a
        failed sign-in on the login surface. The arithmetic is identical and
        the thresholds are not, which is why they live on `Budgets`.
        """
        if not self._global_alarm_enabled:
            return False
        # Deliberately not gated on `self._enabled`: see `note_global_event`.
        window = self._global_window
        self._prune(self._global_events, now, window)
        self._global_events.append(now)
        if len(self._global_events) < self._global_threshold:
            return False
        if self._global_alarm_until > now:
            return False                       # already alarmed this window
        self._global_alarm_until = now + window
        self.counters[self._global_counter_key] += 1
        return True

    def note_global_event(self, *, now: float | None = None) -> bool:
        """Count one event against the cross-caller total and nothing else.

        No per-key bucket is touched, no attempt or miss window moves, and
        **nothing can be refused as a result.** Returns True exactly once per
        window, when the threshold is crossed.

        For a surface whose per-key counting happens on other instances and
        which wants the cross-caller signal kept separate from them. The login
        limiter uses it that way, and the separation buys one specific
        property: **the alarm keeps working when the limiter is switched off.**
        Disabling a control during an incident should not also blind the thing
        that tells you the incident is happening. `record_miss()` returns
        early on `not self._enabled`; this deliberately does not consult it.
        """
        now = time.monotonic() if now is None else now
        with self._lock:
            return self._note_global_event(now)

    def global_event_count(self, *, now: float | None = None) -> int:
        """Counted events across all callers in the current window. For the
        alarm's audit row, so a reader sees the scale rather than only the
        breach."""
        now = time.monotonic() if now is None else now
        with self._lock:
            self._prune(self._global_events, now, self._global_window)
            return len(self._global_events)

    def record_hit(self, key: str, *, now: float | None = None) -> None:
        """After a lookup found a referral.

        Clears the miss count. A caller who mistypes and then succeeds holds
        real codes, and holding real codes is the thing the miss budget is
        trying to distinguish.
        """
        if not self._enabled:
            return
        with self._lock:
            self._bucket(key).misses.clear()

    # ── housekeeping ───────────────────────────────────────────────────
    def reset(self) -> None:
        with self._lock:
            self._buckets.clear()
            self._global_events.clear()
            self._global_alarm_until = 0.0
        for name in self.counters:
            self.counters[name] = 0

    def forget(self, key: str) -> None:
        with self._lock:
            self._buckets.pop(key, None)


#: The referral-lookup instance. Handed the module-level `counters` dict so
#: `GET /api/health` keeps reporting exactly the keys it reported before this
#: class became reusable.
lookup_limiter = Limiter(counters=counters, label="referral-lookup")


def client_key(request) -> str:
    """A caller identity for the limiter, and **never for anything else.**

    Delegates to `services/client_address.py`, which is the only place in the
    repository that interprets a forwarding header. The first version of this
    function read `X-Forwarded-For` itself and took the **leftmost** entry --
    the one value in the chain that is entirely caller-controlled. That was
    wrong in a way that matters more here than almost anywhere: a key an
    attacker can vary at will is not a limit at all, because a fresh forged
    value buys a fresh budget on every request.

    The helper takes `TRUSTED_PROXY_HOPS` entries **from the right** and falls
    back to the peer address when the chain is missing, too short, or not an
    IP address. Rightmost-with-one-hop is correct whether Render appends to
    the header or replaces it, so the undocumented question does not have to
    be answered to be safe from it.

    It is still not identity. A caller who controls a real address still gets
    their own bucket, and the limiter raises the cost of enumeration rather
    than preventing it -- which is what it claims to do. It is never used for
    authorisation and never recorded against a person.

    Returns a stable string, never a telephone number or anything about a
    person, because this value reaches a log line.
    """
    from services.client_address import client_address

    return f"ip:{client_address(request)}"


def enforce(request, action: str) -> str:
    """Refuse a caller over either budget, and return the limiter key.

    Lives here rather than in a router because **both** referral-code surfaces
    use it -- `routers/referral_lookup.py` (v1) and `routers/screenings_v2.py`
    (v2) -- and they must share one bucket. A caller is one caller whichever
    surface they walk, and two copies of this would be two budgets to get out
    of step.

    Called before the database is touched, so a refused caller costs one
    dictionary lookup rather than a query and an audit row. That is the write
    amplification this module exists to close.

    In `observe` mode it records everything and raises nothing. In `enforce`
    mode it raises `HTTPException(429)` with `Retry-After`.
    """
    from fastapi import HTTPException

    from services import audit

    # **This try is the fail-open promise, kept.** The module docstring said
    # "if anything in here raises, the request is allowed through" before
    # anything caught -- prose asserting a property the code did not have,
    # which is the defect this repository keeps finding. A test asserts it now.
    try:
        key = client_key(request)
        decision = lookup_limiter.check(key)
    except HTTPException:
        raise
    except Exception as exc:
        # **Loudly.** The exception TYPE only: no code, no address, nothing
        # about a person, because this line goes to a log that is not a
        # privileged surface. The counter is what makes a silent, repeating
        # fault visible from `/api/health` rather than only in a log nobody
        # is reading.
        counters["limiter_failures"] += 1
        logger.warning(
            "referral-lookup limiter failed (%s); allowing the request. "
            "Total failures this process: %d",
            type(exc).__name__, counters["limiter_failures"],
        )
        return "ip:limiter-unavailable"

    if decision.allowed:
        return key

    # One row when a lockout begins, and none afterwards. `suppressed == 1`
    # is the first refused attempt after it started, so the scale is visible
    # from one row rather than from a run of them.
    if decision.reason == "attempt_rate" or decision.suppressed == 1:
        audit.record_refusal(
            audit.FACILITY_LOOKUP, action, object_type="referral",
            object_id="(rate limited)",
            details={
                "reason": decision.reason,
                "retry_after": decision.retry_after,
                "mode": MODE,
            },
        )

    if MODE != "enforce":
        # Observe: counted, logged, audited -- and allowed through. This is
        # how the numbers get read before anything is refused.
        logger.info(
            "referral-lookup limiter would have refused this request (%s); "
            "observe mode, allowing it", decision.reason,
        )
        return key

    counters["requests_refused"] += 1
    raise HTTPException(
        status_code=429,
        # Deliberately says nothing about the budget: not the limit, not how
        # many attempts remain, not which of the two budgets was hit. A caller
        # probing the code space should not be told how fast they may probe.
        detail="Too many attempts. Please wait and try again.",
        headers={"Retry-After": str(decision.retry_after or 60)},
    )


def note_global_alarm(decision: "Decision", action: str) -> None:
    """One audit row and one warning per window when misses cross the global
    threshold across every caller.

    Called by the routers after a miss. Separate from `enforce()` because it
    fires on a *miss*, not on a refusal, and it never changes what the caller
    receives: a distributed walk of the code space -- a thousand callers at
    nine misses each -- trips no per-caller budget at all, and that is exactly
    the shape somebody with a botnet would choose. It is the only signal that
    sees it, and it alerts rather than blocks because a global threshold that
    blocked would let one attacker deny the lookup to every hospital.
    """
    if not decision.global_alarm:
        return
    from services import audit

    total = lookup_limiter.global_event_count()
    logger.warning(
        "referral-lookup global miss alarm: %d unknown codes across all "
        "callers in the last %ds (threshold %d). Nobody has been locked out "
        "by this; it is an alert.",
        total, GLOBAL_MISS_WINDOW_SECONDS, GLOBAL_MISS_THRESHOLD,
    )
    audit.record_refusal(
        audit.FACILITY_LOOKUP, action, object_type="referral",
        object_id="(global miss alarm)",
        details={
            "reason": "global_miss_threshold",
            "misses_in_window": total,
            "threshold": GLOBAL_MISS_THRESHOLD,
            "window_seconds": GLOBAL_MISS_WINDOW_SECONDS,
            "locked_out": False,
        },
    )
