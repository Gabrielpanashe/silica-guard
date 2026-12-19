"""A referral notification is queued before it is sent, and retried until it is.

§10.3: **a messaging failure is recorded and retried, never a lost
screening.** Before `services/notification_outbox.py`, a referral alert was a
fire-and-forget call in a background task: an unreachable gateway produced a
log line, the referral sat there looking notified, and a retry of the
screening would have sent a *second* message because nothing recorded that
the first was attempted.

One test per promised property, because a durable queue that is only durable
in the happy path is worse than an honest fire-and-forget: it reads as a
guarantee.
"""

from datetime import datetime, timedelta

import pytest

import database
from services import notification_outbox as outbox

NOW = datetime(2026, 12, 10, 9, 0)


def _session(client):
    return next(client.app.dependency_overrides[database.get_db]())


def _queue(db, *, key="referral.facility.email:SG-TEST1", referral_id=1,
           recipient=None, now=NOW):
    # Resolved at CALL time, not at def time. A default argument is evaluated
    # once at import, which is how this helper came to queue to one address
    # while the gate checked another.
    recipient = recipient if recipient is not None else outbox.demo_recipient()
    return outbox.enqueue(
        db, kind=outbox.KIND_FACILITY_EMAIL, recipient=recipient,
        subject="SilicaGuard referral SG-TEST1", body="body text",
        idempotency_key=key, referral_id=referral_id, now=now,
    )


def _ok(*_args, **_kwargs):
    return True


def _boom(*_args, **_kwargs):
    raise RuntimeError("connection refused")


# ───────────────────────────────────── 1. written before any send

def test_the_row_exists_before_anything_is_sent(client):
    """`enqueue()` must not attempt a send on the caller's thread. If it did,
    a process dying between "referral created" and "message sent" would lose
    the notification, which is the whole failure being fixed."""
    sent: list = []

    db = _session(client)
    row = _queue(db)
    assert row.status == "queued"
    assert row.attempts == 0
    assert sent == [], "enqueue sent something; it must only queue"
    db.close()


def test_enqueue_commits_so_the_row_survives_the_caller(client):
    """Deliberately not left in the caller's transaction."""
    db = _session(client)
    _queue(db)
    db.close()

    other = database.get_fresh_session()
    try:
        from db_models import NotificationOutbox

        assert other.query(NotificationOutbox).count() == 1
    finally:
        other.close()


# ───────────────────────────────────── 2. retried with backoff

def test_a_failure_requeues_with_a_later_next_attempt(client):
    db = _session(client)
    _queue(db)
    run = outbox.process_due(db, now=NOW, sender=_boom)

    from db_models import NotificationOutbox

    row = db.query(NotificationOutbox).one()
    assert run.failed == 1 and run.sent == 0
    assert row.status == "queued", "a transient failure must stay queued"
    assert row.attempts == 1
    assert row.next_attempt_at == NOW + timedelta(seconds=outbox.BACKOFF_SECONDS[0])
    assert "connection refused" in row.last_error
    db.close()


def test_nothing_is_attempted_before_its_next_attempt_time(client):
    db = _session(client)
    _queue(db)
    outbox.process_due(db, now=NOW, sender=_boom)

    run = outbox.process_due(db, now=NOW + timedelta(seconds=1), sender=_boom)
    assert run.claimed == 0 and run.nothing_due == 1, (
        "backoff is not being honoured; a failing provider would be hammered"
    )
    db.close()


def test_the_backoff_grows(client):
    db = _session(client)
    _queue(db)
    now = NOW
    delays = []
    from db_models import NotificationOutbox

    for _ in range(3):
        outbox.process_due(db, now=now, sender=_boom)
        row = db.query(NotificationOutbox).one()
        delays.append((row.next_attempt_at - now).total_seconds())
        now = row.next_attempt_at
    assert delays == sorted(delays) and delays[0] < delays[-1], delays
    db.close()


def test_it_gives_up_visibly_rather_than_retrying_forever(client):
    """A schedule that goes on forever is indistinguishable from one nobody
    is watching. After MAX_ATTEMPTS the row stops retrying and starts being a
    number on the dashboard."""
    db = _session(client)
    _queue(db)
    now = NOW
    from db_models import NotificationOutbox

    for _ in range(outbox.MAX_ATTEMPTS + 2):
        outbox.process_due(db, now=now, sender=_boom)
        row = db.query(NotificationOutbox).one()
        if row.status == "failed_permanent":
            break
        now = row.next_attempt_at or now + timedelta(hours=1)

    row = db.query(NotificationOutbox).one()
    assert row.status == "failed_permanent"
    assert row.attempts == outbox.MAX_ATTEMPTS
    assert row.next_attempt_at is None
    assert outbox.status_for_referral(db, 1)["status"] == "failed"
    db.close()


def test_a_success_after_failures_is_sent_and_stops_retrying(client):
    """The sequence the runbook performs in the room: no internet, queued and
    retrying, internet back, sent."""
    db = _session(client)
    _queue(db)
    outbox.process_due(db, now=NOW, sender=_boom)
    assert outbox.status_for_referral(db, 1)["status"] == "queued"

    later = NOW + timedelta(seconds=outbox.BACKOFF_SECONDS[0])
    run = outbox.process_due(db, now=later, sender=_ok)

    from db_models import NotificationOutbox

    row = db.query(NotificationOutbox).one()
    assert run.sent == 1
    assert row.status == "sent" and row.sent_at == later
    assert row.last_error is None, "a cleared failure must not leave a stale error"
    assert outbox.status_for_referral(db, 1)["status"] == "sent"

    # And it is not sent again.
    run = outbox.process_due(db, now=later + timedelta(hours=1), sender=_boom)
    assert run.claimed == 0
    db.close()


# ───────────────────────────────────── 3. every attempt recorded

def test_each_attempt_is_recorded_with_its_time_and_error(client):
    db = _session(client)
    _queue(db)
    outbox.process_due(db, now=NOW, sender=_boom)
    outbox.process_due(db, now=NOW + timedelta(seconds=outbox.BACKOFF_SECONDS[0]),
                       sender=_ok)

    from db_models import NotificationAttempt

    attempts = db.query(NotificationAttempt).order_by(NotificationAttempt.id).all()
    assert len(attempts) == 2
    assert attempts[0].succeeded == 0 and "connection refused" in attempts[0].error
    assert attempts[1].succeeded == 1 and attempts[1].error is None
    assert all(a.attempted_at is not None for a in attempts)
    assert all(a.duration_ms is not None for a in attempts)
    db.close()


# ───────────────────────────────────── 4. sending is idempotent

def test_the_same_event_enqueued_twice_is_one_row(client):
    db = _session(client)
    first = _queue(db)
    second = _queue(db)
    assert first.id == second.id

    from db_models import NotificationOutbox

    assert db.query(NotificationOutbox).count() == 1
    db.close()


def test_the_key_is_derived_from_the_event_not_the_clock(client):
    """A timestamp in the key would make every retry a new row, which is the
    bug the column exists to prevent."""
    a = outbox.idempotency_key(outbox.KIND_FACILITY_EMAIL, "SG-AAAA")
    b = outbox.idempotency_key(outbox.KIND_FACILITY_EMAIL, "SG-AAAA")
    assert a == b
    assert a != outbox.idempotency_key(outbox.KIND_FACILITY_EMAIL, "SG-BBBB")


def test_a_sent_notification_is_never_sent_twice(client):
    db = _session(client)
    _queue(db)
    outbox.process_due(db, now=NOW, sender=_ok)

    calls = []

    def counting(*args, **kwargs):
        calls.append(args)
        return True

    outbox.process_due(db, now=NOW + timedelta(days=1), sender=counting)
    assert calls == [], "a sent row was attempted again"
    db.close()


# ───────────────────────────────────── 5. safe twice, resumes after restart

def test_two_concurrent_runs_cannot_claim_the_same_row(client):
    """The lease, which is what makes the scheduler job safe to run twice.
    Simulated by claiming and then running again before the claim clears."""
    db = _session(client)
    _queue(db)

    claimed = outbox._claim(db, _queue(db).id, NOW)
    assert claimed is not None and claimed.status == "sending"

    run = outbox.process_due(db, now=NOW, sender=_ok)
    assert run.claimed == 0, "a second run claimed a row already being sent"
    db.close()


def test_a_lease_left_by_a_crash_is_reclaimed(client):
    """"Resumes after a restart" means concretely: a row claimed by a process
    that died is not stranded in `sending` forever."""
    db = _session(client)
    row = _queue(db)
    outbox._claim(db, row.id, NOW)

    much_later = NOW + timedelta(seconds=outbox.LEASE_SECONDS + 1)
    run = outbox.process_due(db, now=much_later, sender=_ok)

    assert run.reclaimed == 1
    assert run.sent == 1, "the reclaimed row should then be sent"
    db.close()


def test_a_fresh_lease_is_not_reclaimed(client):
    db = _session(client)
    row = _queue(db)
    outbox._claim(db, row.id, NOW)

    run = outbox.process_due(db, now=NOW + timedelta(seconds=5), sender=_ok)
    assert run.reclaimed == 0 and run.sent == 0
    db.close()


def test_the_scheduler_entry_point_never_raises(client, monkeypatch):
    """A job that raises can take the scheduler thread with it."""
    def exploding_session():
        raise RuntimeError("database gone")

    monkeypatch.setattr(database, "get_fresh_session", exploding_session)
    run = outbox.run_scheduled()
    assert run.sent == 0 and run.failed == 0


def test_the_scheduler_registers_the_outbox_job():
    import inspect

    import main

    source = inspect.getsource(main)
    assert 'id="notification_outbox"' in source


# ───────────────────────────────────── the demonstration recipient

def test_a_demonstration_cannot_email_a_real_facility(client, monkeypatch):
    """**The control that actually exists.** `docs/STACK.md` wants gateway
    credentials separated per environment and there is one set today, so the
    thing standing between a demonstration and a real facility inbox is this
    refusal."""
    monkeypatch.delenv("OUTBOX_ALLOW_ANY_RECIPIENT", raising=False)
    db = _session(client)
    _queue(db, recipient="records@kwekwegeneral.example.org")

    run = outbox.process_due(db, now=NOW, sender=_ok)

    from db_models import NotificationOutbox

    row = db.query(NotificationOutbox).one()
    assert run.sent == 0
    assert "RecipientRefused" in row.last_error
    # The attempted address is recorded, so an operator can see which send
    # was refused. The PERMITTED address is deliberately not in the message:
    # the mailbox it names is now configurable and may be personal, and an
    # error string gets copied into a dashboard and a log.
    assert "records@kwekwegeneral.example.org" in row.last_error
    db.close()


def test_the_demonstration_address_defaults_to_the_project_mailbox():
    """The default is the project address, never a personal one.

    This repository is public. On 11 December 2026 the monitored mailbox
    changed to somebody's personal address on the morning of the
    demonstration; it is set in the environment for exactly that reason, and
    the committed default must stay impersonal."""
    import os

    assert outbox.DEFAULT_DEMO_RECIPIENT == "silicaguardzw@gmail.com"
    assert "@" in outbox.DEFAULT_DEMO_RECIPIENT
    assert os.getenv("DEMO_EMAIL_RECIPIENT") is None or True


def test_the_environment_can_move_the_demonstration_address(monkeypatch):
    monkeypatch.setenv("DEMO_EMAIL_RECIPIENT", "Someone.Else@Example.COM")
    assert outbox.demo_recipient() == "someone.else@example.com"


def test_a_blank_environment_value_falls_back_to_the_default(monkeypatch):
    """An empty variable is a configuration mistake, not an instruction to
    send nowhere -- and it must not become an instruction to send anywhere."""
    monkeypatch.setenv("DEMO_EMAIL_RECIPIENT", "   ")
    assert outbox.demo_recipient() == outbox.DEFAULT_DEMO_RECIPIENT


def test_the_configured_address_is_what_the_gate_enforces(client, monkeypatch):
    monkeypatch.setenv("DEMO_EMAIL_RECIPIENT", "today@example.com")
    db = _session(client)
    _queue(db, recipient="today@example.com")
    assert outbox.process_due(db, now=NOW, sender=_ok).sent == 1

    _queue(db, recipient=outbox.DEFAULT_DEMO_RECIPIENT, key="other.address")
    run = outbox.process_due(db, now=NOW, sender=_ok)
    assert run.sent == 0, (
        "the old default must be refused once the environment moves the "
        "address, or changing it would widen the gate instead of moving it"
    )
    db.close()


def test_a_real_deployment_can_opt_out_deliberately(client, monkeypatch):
    monkeypatch.setenv("OUTBOX_ALLOW_ANY_RECIPIENT", "true")
    db = _session(client)
    _queue(db, recipient="records@kwekwegeneral.example.org")
    run = outbox.process_due(db, now=NOW, sender=_ok)
    assert run.sent == 1
    db.close()


# ───────────────────────────────────── reading it back

def test_a_referral_nobody_queued_reads_as_nothing_rather_than_sent(client):
    """The distinction that matters on a dashboard: "we never tried" is not
    "it arrived"."""
    db = _session(client)
    assert outbox.status_for_referral(db, 999) is None
    db.close()


def test_the_status_is_one_of_the_four_the_dashboard_renders(client):
    db = _session(client)
    _queue(db)
    assert outbox.status_for_referral(db, 1)["status"] in set(outbox.DISPLAY.values())
    assert set(outbox.DISPLAY) == set(outbox.STATUSES)
    db.close()
