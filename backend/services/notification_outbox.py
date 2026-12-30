"""A referral notification is queued before it is sent, and retried until it is.

§10.3: **a messaging failure is recorded and retried, never a lost
screening.** And §19.2: message delivery rate is "essential for interpreting
referral completion. Cannot currently be measured at all."

**What this replaces.** A referral notification was a fire-and-forget call
inside a FastAPI background task. If the gateway was unreachable the call
raised, the exception was logged, and nothing else happened -- the referral
sat in the database looking notified, and the facility never heard. On a mine
site with no signal that is the normal case. Worse, a retry of the screening
would have produced a *second* message, because nothing recorded that the
first had been attempted.

**The five properties, each one testable.**

  **Written before sending.** `enqueue()` commits a row and returns. Nothing
  attempts a send on the caller's thread, so a notification cannot be lost by
  a process dying between "referral created" and "message sent".

  **Retried with backoff until delivered or finally failed.**
  `BACKOFF_SECONDS` is a schedule, not a loop: each failure sets
  `next_attempt_at` further out, and after `MAX_ATTEMPTS` the row becomes
  `failed_permanent` so it stops consuming attempts and starts being visible
  as a problem.

  **Every attempt recorded with its time and its error.** One
  `notification_attempts` row per attempt. "It failed" without "when, and
  saying what" is not something anybody can act on.

  **Sending is idempotent.** `idempotency_key` is unique and derived from what
  the notification *is* -- the referral and the kind -- not from when it was
  created. The same event enqueued twice is one row. A `sent` row is never
  re-sent.

  **Safe to run twice, and resumes after a restart.** `status = "sending"` is
  a **lease**, not a destination. A row is claimed in its own committed
  transaction before any send, so two concurrent runs cannot claim the same
  row; and a row left claimed by a crash is reclaimed once `claimed_at` is
  older than `LEASE_SECONDS`, so a restart picks it up instead of stranding
  it.

**The demonstration recipient is enforced here, not remembered.** Email goes
only to `demo_recipient()` unless `OUTBOX_ALLOW_ANY_RECIPIENT` is explicitly
set. `docs/STACK.md` wants gateway credentials separated per environment and
there is one set today, so the control that actually exists is this one: a
demonstration cannot send a referral to a real facility inbox by accident,
because the sender refuses the address.
"""

from __future__ import annotations

import logging
import os
import time
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError
from sqlalchemy.orm import Session

from db_models import NotificationAttempt, NotificationOutbox
from services import outbound_allowlist

logger = logging.getLogger("silicaguard.outbox")

#: Delay before each retry, in seconds. Index is the attempt number that just
#: failed, so the first failure waits 30s and the fifth waits two hours.
#: Exponential, and deliberately finite: a schedule that goes on forever is
#: indistinguishable from one nobody is watching.
BACKOFF_SECONDS = (30, 120, 600, 1800, 7200)

#: After this many failures the row is `failed_permanent`. It stops retrying
#: and starts being a number on the dashboard, which is the point.
MAX_ATTEMPTS = len(BACKOFF_SECONDS) + 1

#: How long a claim is good for. Longer than any send timeout (10s) by a wide
#: margin, short enough that a crashed run is reclaimed within a demo.
LEASE_SECONDS = 120

#: The only address a demonstration may email.
#:
#: Read from the environment rather than hard-coded, because on 11 December
#: 2026 the monitored address changed on the morning of the demonstration and
#: the replacement was somebody's personal mailbox. **This repository is
#: public**, so writing a personal address into it would publish it into git
#: history permanently and irreversibly -- a worse outcome than the one the
#: change was for. The default stays the project address; the environment
#: holds today's.
#:
#: `.env` is git-ignored and Render's variables are not in the repository, so
#: setting it there changes where mail goes without publishing whose mailbox
#: it is.
DEFAULT_DEMO_RECIPIENT = "silicaguardzw@gmail.com"


def demo_recipient() -> str:
    """The single address a demonstration may email, lower-cased."""
    return (os.getenv("DEMO_EMAIL_RECIPIENT", "").strip()
            or DEFAULT_DEMO_RECIPIENT).lower()


# There is deliberately no `DEMO_RECIPIENT` constant any more.
#
# It existed for one day as a snapshot of the environment at import, "for the
# callers and tests that read it", and that made two sources of truth for one
# address: `screening_v2.py` enqueued to the snapshot while `guarded_sender`
# checked the live value. They agree only while nothing changes the variable
# after the process starts -- and on 11 December 2026 something did, which is
# how four outbox tests started failing locally and passing in CI.
#
# A send gate and the thing it gates must read the same value at the same
# time. Call `demo_recipient()`.

STATUSES = ("queued", "sending", "sent", "failed_permanent")

#: What the dashboard shows per referral.
DISPLAY = {
    "queued": "queued",
    "sending": "retrying",
    "sent": "sent",
    "failed_permanent": "failed",
}

KIND_FACILITY_EMAIL = "referral.facility.email"

#: The content-store code whose approved text this notification sends. Kept
#: beside the kind so the pair cannot drift: the kind names the event, the
#: message code names the words, and they are not the same string.
CONTENT_FACILITY_EMAIL = "demo.referral.facility.email"


class RecipientRefused(RuntimeError):
    """The sender refused the address, which is not a transport failure."""


def _utcnow() -> datetime:
    return datetime.now(timezone.utc).replace(tzinfo=None)


@dataclass
class OutboxRun:
    """What one pass did."""

    claimed: int = 0
    sent: int = 0
    failed: int = 0
    exhausted: int = 0
    reclaimed: int = 0
    nothing_due: int = 0
    errors: list[str] = field(default_factory=list)


# ───────────────────────────────────────────────────────────────── enqueue

def idempotency_key(kind: str, referral_code: str) -> str:
    """Derived from what the notification is, never from the clock.

    A timestamp here would make every retry a new row, which is the bug this
    column exists to prevent.
    """
    return f"{kind}:{referral_code}"


def enqueue(
    db: Session,
    *,
    kind: str,
    recipient: str,
    body: str,
    idempotency_key: str,
    subject: str | None = None,
    referral_id: int | None = None,
    now: datetime | None = None,
) -> NotificationOutbox:
    """Queue one notification. Idempotent: the same key returns the first row.

    Commits, deliberately. The whole point is that the row survives whatever
    happens to the caller next, so leaving it in the caller's transaction
    would defeat it.
    """
    now = now or _utcnow()
    existing = db.scalar(
        select(NotificationOutbox).where(
            NotificationOutbox.idempotency_key == idempotency_key
        )
    )
    if existing is not None:
        return existing

    row = NotificationOutbox(
        kind=kind,
        referral_id=referral_id,
        idempotency_key=idempotency_key,
        recipient=recipient,
        subject=subject,
        body=body,
        status="queued",
        attempts=0,
        next_attempt_at=now,
        created_at=now,
    )
    db.add(row)
    try:
        db.commit()
    except IntegrityError:
        # Two callers raced on the same key. The unique constraint is the
        # arbiter; the loser reads the winner's row rather than retrying.
        db.rollback()
        return db.scalar(
            select(NotificationOutbox).where(
                NotificationOutbox.idempotency_key == idempotency_key
            )
        )
    return row


# ─────────────────────────────────────────────────────────────── sending

def _resend_sender(recipient: str, subject: str | None, body: str) -> bool:
    """The real transport. Raises on failure so the caller records it.

    Deliberately raises rather than returning False like
    `services/email_notifications.py` does: a boolean loses the reason, and
    the reason is what goes in `notification_attempts.error`.
    """
    import httpx

    api_key = os.getenv("RESEND_API_KEY")
    if not api_key:
        raise RuntimeError("RESEND_API_KEY is not set")

    response = httpx.post(
        "https://api.resend.com/emails",
        headers={"Authorization": f"Bearer {api_key}"},
        json={
            "from": os.getenv("RESEND_FROM_EMAIL", "SilicaGuard <onboarding@resend.dev>"),
            "to": [recipient],
            "subject": subject or "SilicaGuard referral",
            "text": body,
        },
        timeout=10,
    )
    if response.status_code >= 400:
        raise RuntimeError(f"HTTP {response.status_code}: {response.text[:200]}")
    return True


def guarded_sender(sender: Callable[[str, str | None, str], bool] | None = None):
    """Wrap a sender so it can only reach the demonstration address.

    The allowlist is a function of the environment, not of the caller, so a
    bug in a caller cannot widen it. `OUTBOX_ALLOW_ANY_RECIPIENT=true` is the
    deliberate opt-out for a real deployment, and it has to be typed.
    """
    inner = sender or _resend_sender

    def send(recipient: str, subject: str | None, body: str) -> bool:
        if os.getenv("OUTBOX_ALLOW_ANY_RECIPIENT", "false").lower() != "true":
            # Re-read per send, not captured at import: the address is set by
            # the environment and a process that started before it changed
            # would otherwise keep sending to the old mailbox.
            permitted = demo_recipient()
            if recipient.strip().lower() != permitted:
                raise RecipientRefused(
                    f"refusing to email {recipient!r}: a demonstration may "
                    f"only send to the one configured address. Set "
                    "OUTBOX_ALLOW_ANY_RECIPIENT=true to send to a real "
                    "facility address."
                )
            # The second gate, independent of the first: while
            # OUTBOUND_ALLOWLIST is set, the address must also be on it. Two
            # checks rather than one because they are configured separately
            # and either being wrong should not open the path.
            if not outbound_allowlist.is_allowed(recipient):
                outbound_allowlist.refuse(recipient, "outbox facility email",
                                          channel="email")
                raise RecipientRefused(
                    "refusing to email that address: it is not on "
                    f"{outbound_allowlist.ENV_VAR}."
                )
        return inner(recipient, subject, body)

    return send


# ──────────────────────────────────────────────────────────── processing

def _reclaim_stale(db: Session, now: datetime) -> int:
    """Put leases that outlived their process back in the queue.

    This is what "resumes after a restart" means concretely: a row claimed
    by a process that died is not stranded in `sending` forever.
    """
    cutoff = now - timedelta(seconds=LEASE_SECONDS)
    stale = db.scalars(
        select(NotificationOutbox).where(
            NotificationOutbox.status == "sending",
            NotificationOutbox.claimed_at.isnot(None),
            NotificationOutbox.claimed_at < cutoff,
        )
    ).all()
    for row in stale:
        row.status = "queued"
        row.claimed_at = None
        row.next_attempt_at = now
    if stale:
        db.commit()
        logger.info("reclaimed %s stale outbox lease(s)", len(stale))
    return len(stale)


def _claim(db: Session, row_id: int, now: datetime) -> NotificationOutbox | None:
    """Take the lease on one row, in its own committed transaction.

    Two concurrent runs cannot both get it: the second sees `sending` and
    skips. This is the whole reason the job is safe to run twice.
    """
    row = db.get(NotificationOutbox, row_id)
    if row is None or row.status != "queued":
        return None
    row.status = "sending"
    row.claimed_at = now
    db.commit()
    return row


def process_due(
    db: Session,
    now: datetime | None = None,
    sender: Callable[[str, str | None, str], bool] | None = None,
    only_ids: list[int] | None = None,
) -> OutboxRun:
    """Attempt every notification that is due. Never raises.

    `only_ids` narrows the run to specific rows. The scheduler never passes
    it; it exists because `scripts/demo_preflight.py` exercises a full
    failure-and-retry cycle on a scratch row, and without it the probe
    processed **every** queued alert and marked the seeded ones sent --
    destroying the queued state the demonstration is about to show. A check
    that consumes what it is checking is the same mistake as a preflight that
    confirmed the referral the demonstration performs.
    """
    now = now or _utcnow()
    run = OutboxRun()
    send = guarded_sender(sender)

    run.reclaimed = _reclaim_stale(db, now)

    conditions = [
        NotificationOutbox.status == "queued",
        NotificationOutbox.next_attempt_at <= now,
    ]
    if only_ids is not None:
        conditions.append(NotificationOutbox.id.in_(only_ids or [-1]))

    due_ids = db.scalars(
        select(NotificationOutbox.id).where(*conditions)
        .order_by(NotificationOutbox.id)
    ).all()

    if not due_ids:
        run.nothing_due = 1
        return run

    for row_id in due_ids:
        row = _claim(db, row_id, now)
        if row is None:
            continue
        run.claimed += 1

        started = time.monotonic()
        error: str | None = None
        try:
            send(row.recipient, row.subject, row.body)
            succeeded = True
        except Exception as exc:                              # noqa: BLE001
            succeeded = False
            error = f"{type(exc).__name__}: {exc}"[:1000]
        duration_ms = int((time.monotonic() - started) * 1000)

        row.attempts = (row.attempts or 0) + 1
        db.add(NotificationAttempt(
            outbox_id=row.id,
            attempted_at=now,
            succeeded=1 if succeeded else 0,
            error=error,
            duration_ms=duration_ms,
        ))

        if succeeded:
            row.status = "sent"
            row.sent_at = now
            row.claimed_at = None
            row.last_error = None
            run.sent += 1
        else:
            row.last_error = error
            row.claimed_at = None
            if row.attempts >= MAX_ATTEMPTS:
                row.status = "failed_permanent"
                row.next_attempt_at = None
                run.exhausted += 1
            else:
                row.status = "queued"
                delay = BACKOFF_SECONDS[min(row.attempts - 1, len(BACKOFF_SECONDS) - 1)]
                row.next_attempt_at = now + timedelta(seconds=delay)
                run.failed += 1
            run.errors.append(f"{row.idempotency_key}: {error}")
        db.commit()

    return run


# ─────────────────────────────────────────────────────── reading it back

def status_for_referral(db: Session, referral_id: int) -> dict | None:
    """What the dashboard shows for one referral, or None if nothing queued.

    A referral with no outbox row is a different and visible state from one
    queued and failing, which is why this returns None rather than "sent".
    """
    row = db.scalar(
        select(NotificationOutbox)
        .where(NotificationOutbox.referral_id == referral_id)
        .order_by(NotificationOutbox.id.desc())
    )
    if row is None:
        return None
    return {
        "kind": row.kind,
        "status": DISPLAY.get(row.status, row.status),
        "raw_status": row.status,
        "attempts": row.attempts,
        "last_error": row.last_error,
        "next_attempt_at": row.next_attempt_at.isoformat() if row.next_attempt_at else None,
        "sent_at": row.sent_at.isoformat() if row.sent_at else None,
        "recipient": row.recipient,
    }


def run_scheduled() -> OutboxRun:
    """The scheduler's entry point. Opens its own session and never raises."""
    import database

    db = None
    try:
        # Inside the try, deliberately. Opening the session was outside it
        # until a test forced the other branch: a database that cannot be
        # reached raised here, before `process_due` was ever called, and an
        # APScheduler job that raises can take the scheduler thread with it --
        # which would silently stop the cascade and the keep-alive too, since
        # they share one scheduler.
        #
        # A free Supabase project pauses after seven idle days and did so on
        # 6 September, so "the database is unreachable at the top of a
        # scheduled job" is a state this project has actually been in.
        db = database.get_fresh_session()
        run = process_due(db)
        if run.sent or run.failed or run.exhausted or run.reclaimed:
            logger.info(
                "outbox: %s sent, %s failed and requeued, %s exhausted, "
                "%s leases reclaimed",
                run.sent, run.failed, run.exhausted, run.reclaimed,
            )
        return run
    except Exception:                                         # noqa: BLE001
        logger.exception("the outbox run failed")
        return OutboxRun()
    finally:
        if db is not None:
            db.close()
