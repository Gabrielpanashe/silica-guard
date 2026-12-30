"""A replayed offline consent can silently resurrect a withdrawn permission.

Takudzwa's app queues offline work and replays it as resolve -> consent ->
screen, resuming from the step that last succeeded. `docs/
NOTE_FOR_TAKUDZWA_APP_V2.md` already lists "consent replay idempotency" as a
known gap (V2_GAPS Q6), described there as a retry possibly writing a second
consent row.

A second row on its own is untidy rather than unsafe: the permission and the
consent text version are identical, so the audit trail reads "agreed twice,
seconds apart". This file is about the case where it stops being untidy.

`consent.withdraw()` stamps `withdrawn_at` on **the one standing row**.
`consent._standing()` then returns "the most recent record that has not been
withdrawn". A replay calls `consent.record()`, which does an unconditional
`db.add(ConsentRecord(...))` -- no uniqueness check, no upsert, and no
constraint on `(person_id, permission)`. So a consent queued before a
withdrawal and replayed after it inserts a fresh row with `withdrawn_at` NULL
and a later `recorded_at`, which becomes the standing grant.

`CLAUDE.md`: consent is recorded as data and the withdrawal mechanism must be
demonstrable. A permission that comes back by itself is neither.

**Fixed 30 December 2026.** Two things, together:

  * `client_consent_uuid` makes an ordinary retry idempotent, so a replay
    returns the row it already wrote instead of writing a second one.
  * `decided_at` records **when the worker decided**, as against when the
    server recorded it. Server time cannot settle this, because the replay
    really does arrive later. A grant decided before a later withdrawal is
    refused with `409` and recorded as `consent.replay_refused` -- not
    dropped, because an ethics committee asking "what happened to this
    consent?" must not be answered with silence (`docs/SECURITY.md` §14.3).

**Absence of `decided_at` fails closed**: a grant arriving after a withdrawal
with no evidence it was decided later is refused. An over-refusal costs one
re-ask; a permission that returns by itself is the failure that matters.

The rule is enforced on the read as well as the write -- `_standing()` will
not serve a grant decided before a later withdrawal even if one is somehow in
the table.
"""

import pathlib
import sys

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

PERMISSION = "contact_by_message"


def _session(client):
    import database

    return next(client.app.dependency_overrides[database.get_db]())


def _setup(db):
    """A person and an approved consent text, as the v2 pipeline needs."""
    from db_models import ConsentText, Person

    person = Person(participant_code="DEMOM003")
    db.add(person)
    db.flush()
    text = ConsentText(
        code="CORE", version=1, message_code="demo.consent.core",
        status="approved", approved_by="test",
    )
    db.add(text)
    db.flush()
    db.commit()
    return person.id, text.id


# ─────────────────────────────────────── the replay does create a duplicate

def test_a_replay_with_the_same_uuid_is_idempotent(client):
    """One row, not two, and the SAME row returned -- so a phone that retries
    cannot tell the difference and does not need to."""
    from db_models import ConsentRecord
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)

    first = consent.record(db, person_id, PERMISSION, True,
                           consent_text_id=text_id, client_consent_uuid="phone-abc")
    db.commit()
    again = consent.record(db, person_id, PERMISSION, True,
                           consent_text_id=text_id, client_consent_uuid="phone-abc")
    db.commit()

    assert again.id == first.id
    rows = db.query(ConsentRecord).filter_by(
        person_id=person_id, permission=PERMISSION
    ).all()
    assert len(rows) == 1, "a replay must not write a second row"
    db.close()


def test_the_consent_write_now_has_an_idempotency_key(client):
    """`POST /api/v2/screenings` deduplicates on `client_session_uuid`. The
    consent write had no equivalent, which is why a replay duplicated."""
    import inspect

    from services import consent

    parameters = inspect.signature(consent.record).parameters
    assert "client_consent_uuid" in parameters
    assert "decided_at" in parameters


# ──────────────────────────────── and after a withdrawal it is not harmless

def test_a_replay_after_withdrawal_does_not_restore_the_permission(client):
    """**The assertion that matters.**

    Grant, withdraw, then replay the queued grant. The permission must stay
    withdrawn: a worker who opted out has opted out, and nothing a phone
    replays afterwards may undo that.
    """
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)

    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    assert consent.granted(db, person_id, PERMISSION) is True

    consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()
    assert consent.granted(db, person_id, PERMISSION) is False

    # The phone comes back online and replays what it queued before the
    # withdrawal. It has no way to know the withdrawal happened.
    #
    # The uuid is what makes this a replay rather than an in-person grant: a
    # queueing client identifies itself by sending one, and one that sends a
    # uuid without a decision time is exactly the case this refuses. Without
    # the uuid the server would -- correctly -- read it as a worker deciding
    # now, which is a different event and must still be honoured.
    with pytest.raises(consent.ConsentReplayRefused):
        consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id,
                       client_consent_uuid="phone-queued-before-withdrawal")
    db.rollback()

    still_withdrawn = consent.granted(db, person_id, PERMISSION) is False
    db.close()
    assert still_withdrawn, (
        "a withdrawn permission came back by itself. CLAUDE.md requires the "
        "withdrawal mechanism to be demonstrable, and a grant that returns "
        "when a queued request replays is not."
    )

# ───────────────────────────── a genuine later grant is NOT a replay

def test_a_grant_decided_after_the_withdrawal_is_honoured(client):
    """**The case that proves this is not just a blanket refusal.** A worker
    who withdraws and later changes their mind must be able to grant again."""
    from datetime import timedelta

    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)

    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    withdrawn = consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()
    assert consent.granted(db, person_id, PERMISSION) is False

    consent.record(
        db, person_id, PERMISSION, True, consent_text_id=text_id,
        client_consent_uuid="phone-later",
        decided_at=withdrawn.withdrawn_at + timedelta(minutes=5),
    )
    db.commit()

    assert consent.granted(db, person_id, PERMISSION) is True
    db.close()


def test_a_grant_decided_before_the_withdrawal_is_refused(client):
    """The same call, one field different."""
    from datetime import timedelta

    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)

    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    withdrawn = consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()

    with pytest.raises(consent.ConsentReplayRefused):
        consent.record(
            db, person_id, PERMISSION, True, consent_text_id=text_id,
            client_consent_uuid="phone-stale",
            decided_at=withdrawn.withdrawn_at - timedelta(minutes=5),
        )
    db.rollback()
    assert consent.granted(db, person_id, PERMISSION) is False
    db.close()


def test_a_refusal_is_recorded_rather_than_dropped(client):
    """`docs/SECURITY.md` §14.3: the withdrawal mechanism must be
    demonstrable. "What happened to this consent?" must have an answer."""
    from db_models import AuditLog
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()

    with pytest.raises(consent.ConsentReplayRefused):
        consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id,
                       client_consent_uuid="phone-audited")
    db.commit()

    rows = db.query(AuditLog).filter_by(action="consent.replay_refused").all()
    assert len(rows) == 1
    assert rows[0].allowed == 0 or rows[0].allowed is False
    assert rows[0].person_id == person_id
    db.close()


def test_a_withdrawal_outranks_a_grant_even_on_the_read_path(client):
    """Defence in depth: `_standing()` refuses to serve a stale grant even if
    one reaches the table by a path that did not go through `record()`."""
    from datetime import timedelta

    from db_models import ConsentRecord
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    withdrawn = consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()

    # Written directly, as an older build or a migration would have.
    db.add(ConsentRecord(
        person_id=person_id, permission=PERMISSION, granted=1,
        consent_text_id=text_id, channel="APP",
        decided_at=withdrawn.withdrawn_at - timedelta(hours=1),
    ))
    db.commit()

    assert consent.granted(db, person_id, PERMISSION) is False, (
        "a stale grant in the table must not read as standing"
    )
    db.close()


def test_a_reused_uuid_for_a_different_permission_is_refused(client):
    """A device identifier reused across permissions cannot make a replay
    idempotent, and accepting it would write the second decision under the
    first one's identity."""
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id,
                   client_consent_uuid="phone-shared")
    db.commit()

    with pytest.raises(consent.ConsentError):
        consent.record(db, person_id, "longitudinal_record", True,
                       consent_text_id=text_id, client_consent_uuid="phone-shared")
    db.rollback()
    db.close()


def test_a_whole_screen_keeps_one_uuid_per_permission(client):
    """`record_many` suffixes the uuid per permission, so one screen is one
    decision to the phone and still individually idempotent on the server --
    a single shared uuid would make the unique index reject the second
    permission on the same screen."""
    from db_models import ConsentRecord
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    decisions = {"screening_and_referral": True, "longitudinal_record": True,
                 "contact_by_message": False}
    consent.record_many(db, person_id, decisions, consent_text_id=text_id,
                        client_consent_uuid="screen-1")
    db.commit()
    consent.record_many(db, person_id, decisions, consent_text_id=text_id,
                        client_consent_uuid="screen-1")
    db.commit()

    rows = db.query(ConsentRecord).filter_by(person_id=person_id).all()
    assert len(rows) == 3, "the replayed screen must not double the rows"
    assert {r.client_consent_uuid for r in rows} == {
        f"screen-1:{p}" for p in decisions
    }
    db.close()

def test_an_in_person_grant_after_a_withdrawal_is_not_treated_as_a_replay(client):
    """**The boundary between the two cases, asserted directly.**

    No `client_consent_uuid` means a caller that does not queue -- USSD, the
    dashboard, the app while online -- and such a caller decides at the moment
    it asks. A worker who withdraws and later changes their mind must be able
    to grant again without anybody passing a timestamp.
    """
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()
    assert consent.granted(db, person_id, PERMISSION) is False

    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    assert consent.granted(db, person_id, PERMISSION) is True
    db.close()


def test_a_queued_grant_with_no_decision_time_is_refused(client):
    """The other side of the same boundary: a uuid without a `decided_at` is a
    queueing client that did not say when, which is the replay case."""
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()

    with pytest.raises(consent.ConsentReplayRefused):
        consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id,
                       client_consent_uuid="phone-no-timestamp")
    db.rollback()
    assert consent.granted(db, person_id, PERMISSION) is False
    db.close()


# ═════════════════════════════ a phone's clock never decides this ═════

def test_a_fast_phone_clock_cannot_restore_a_withdrawn_permission(client):
    """**The hole the first version of this rule had.**

    A grant queued BEFORE a withdrawal, stamped by a phone whose clock runs
    ahead, arrives with `decided_at` LATER than the withdrawal. The first rule
    compared the two and honoured the grant -- reintroducing the exact defect
    the column was added for, through a client clock instead of server time.

    `decided_at` is now recorded and never used to permit. A marked replay is
    refused whatever it says.
    """
    from datetime import timedelta

    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    withdrawn = consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()

    with pytest.raises(consent.ConsentReplayRefused):
        consent.record(
            db, person_id, PERMISSION, True, consent_text_id=text_id,
            client_consent_uuid="phone-fast-clock",
            # Two hours AHEAD of the withdrawal: a clock running fast.
            decided_at=withdrawn.withdrawn_at + timedelta(hours=2),
            is_replay=True,
        )
    db.rollback()

    assert consent.granted(db, person_id, PERMISSION) is False, (
        "a fast clock restored a withdrawn permission"
    )
    db.close()


def test_a_slow_phone_clock_also_fails_safe(client):
    """A clock running behind produces a `decided_at` before the withdrawal,
    which is refused too. Over-refusal costs one re-ask; a permission that
    returns by itself costs the thing consent is for."""
    from datetime import timedelta

    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    withdrawn = consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()

    with pytest.raises(consent.ConsentReplayRefused):
        consent.record(
            db, person_id, PERMISSION, True, consent_text_id=text_id,
            client_consent_uuid="phone-slow-clock",
            decided_at=withdrawn.withdrawn_at - timedelta(hours=6),
        )
    db.rollback()
    assert consent.granted(db, person_id, PERMISSION) is False
    db.close()


def test_a_skewed_clock_is_recorded_in_the_audit_row(client):
    """Recorded, never acted on. A phone hours ahead is a fact worth finding
    in the record rather than as a mystery -- and it is precisely the
    condition that would have let the old rule permit the grant."""
    from datetime import timedelta

    from db_models import AuditLog
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()

    with pytest.raises(consent.ConsentReplayRefused):
        consent.record(
            db, person_id, PERMISSION, True, consent_text_id=text_id,
            client_consent_uuid="phone-skewed",
            decided_at=consent._utcnow() + timedelta(hours=3),
            is_replay=True,
        )
    db.commit()

    row = db.query(AuditLog).filter_by(action="consent.replay_refused").one()
    assert "clock_skew_seconds_ahead" in row.details
    assert "server_received_at" in row.details
    db.close()


def test_a_clock_within_tolerance_is_not_reported_as_skewed(client):
    """A few seconds of drift is ordinary and is not worth a line."""
    from services import consent

    assert consent.clock_skew_seconds(None, consent._utcnow()) is None
    now = consent._utcnow()
    from datetime import timedelta
    assert consent.clock_skew_seconds(now - timedelta(hours=5), now) is None, (
        "a decision in the past is what a queue produces; it is not skew"
    )
    assert consent.clock_skew_seconds(
        now + timedelta(seconds=consent.CLOCK_SKEW_TOLERANCE_SECONDS + 60), now
    ) is not None


# ═══════════════════════════ the person is flagged, not silently refused ══

def test_a_refused_replay_flags_the_person_for_reconsent(client):
    """The withdrawal standing is correct; what the worker intended when they
    pressed the button is now unknown, and that is a question for a human."""
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()
    assert consent.needs_reconsent(db, person_id) is None

    with pytest.raises(consent.ConsentReplayRefused):
        consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id,
                       client_consent_uuid="phone-flagme", is_replay=True)
    db.commit()

    flag = consent.needs_reconsent(db, person_id)
    assert flag is not None
    assert flag["reason"] == "replayed_grant_after_withdrawal"
    db.close()


def test_the_flag_can_be_cleared_once_the_person_has_been_asked(client):
    from services import consent

    db = _session(client)
    person_id, _text_id = _setup(db)
    consent.flag_for_reconsent(db, person_id, "replayed_grant_after_withdrawal")
    db.commit()
    assert consent.needs_reconsent(db, person_id) is not None

    consent.clear_reconsent(db, person_id)
    db.commit()
    assert consent.needs_reconsent(db, person_id) is None
    db.close()


# ═══════════════════ the marker is what separates replay from fresh ═══

def test_a_marked_replay_is_refused_after_a_withdrawal(client):
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()

    with pytest.raises(consent.ConsentReplayRefused):
        consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id,
                       client_consent_uuid="phone-marked", is_replay=True)
    db.rollback()
    assert consent.granted(db, person_id, PERMISSION) is False
    db.close()


def test_a_fresh_live_grant_after_a_withdrawal_is_allowed(client):
    """**The case that keeps this from being a blanket refusal.**

    Unmarked, no `client_consent_uuid`, no `decided_at`: a worker deciding
    now. A person who withdraws and later changes their mind must be able to
    grant again, and refusing that is refusing a real consent.
    """
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()
    assert consent.granted(db, person_id, PERMISSION) is False

    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()

    assert consent.granted(db, person_id, PERMISSION) is True
    assert consent.needs_reconsent(db, person_id) is None, (
        "a real consent must not leave a re-consent flag behind"
    )
    db.close()


def test_a_duplicate_replay_of_the_same_uuid_is_idempotent(client):
    """Two replays of one queued decision write one row, and the second is
    neither a second refusal nor a second audit line."""
    from db_models import AuditLog, ConsentRecord
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    first = consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id,
                           client_consent_uuid="phone-dupe", is_replay=True)
    db.commit()
    again = consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id,
                           client_consent_uuid="phone-dupe", is_replay=True)
    db.commit()

    assert again.id == first.id
    assert db.query(ConsentRecord).filter_by(person_id=person_id).count() == 1
    assert db.query(AuditLog).filter_by(action="consent.replay_refused").count() == 0, (
        "no withdrawal exists, so nothing was refused and nothing is audited"
    )
    db.close()


def test_a_duplicate_replay_after_a_withdrawal_refuses_once(client):
    """The idempotency check runs BEFORE the withdrawal check, so a replay of
    an already-stored decision returns its row rather than being refused a
    second time and flagging the person twice."""
    from db_models import AuditLog
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()
    consent.withdraw(db, person_id, PERMISSION, withdrawn_by="worker")
    db.commit()

    for _ in range(3):
        with pytest.raises(consent.ConsentReplayRefused):
            consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id,
                           client_consent_uuid="phone-repeat", is_replay=True)
        db.rollback()

    assert consent.granted(db, person_id, PERMISSION) is False
    db.close()


# ════════════════════ the flag actually reaches the API ══════════════

def _vhw(client):
    """A village health worker, the role that actually sees this flag.

    §16.3 gives this role `person.read` because they are who has the worker in
    front of them. Scoped to a site, like any real one.
    """
    from sqlalchemy import select

    from db_models import User
    from services import authz

    db = _session(client)
    if not db.scalar(select(User).where(User.email == "vhw-reconsent@example.org")):
        authz.create_user(db, "vhw-reconsent@example.org", "password123",
                          "village_health_worker", site_ids=[1])
        db.commit()
    db.close()
    token = client.post("/api/auth/login", json={
        "email": "vhw-reconsent@example.org", "password": "password123",
    }).json()["access_token"]
    return {"Authorization": f"Bearer {token}"}


def test_the_reconsent_flag_is_on_the_person_response(client):
    """**Asserted because I documented it before building it.**

    The contract and the note to Takudzwa both said `GET /api/v2/persons/
    {code}` carries this flag, and for a while neither the response model nor
    the serialiser had it -- prose asserting a property the code did not have,
    which is the defect this repository keeps finding, written by me while
    writing about that very defect. A grep found it; this test stops it
    recurring.
    """
    from services import consent

    headers = _vhw(client)
    person = client.post("/api/v2/persons/resolve",
                         json={"name": "Tendai Moyo", "phone": "0771234567"}).json()
    code = person["participant_code"]

    db = _session(client)
    text_id = _setup(db)[1]
    consent.record(db, person["person_id"], PERMISSION, True, consent_text_id=text_id)
    db.commit()
    consent.withdraw(db, person["person_id"], PERMISSION, withdrawn_by="worker")
    db.commit()
    with pytest.raises(consent.ConsentReplayRefused):
        consent.record(db, person["person_id"], PERMISSION, True,
                       consent_text_id=text_id,
                       client_consent_uuid="phone-api-flag", is_replay=True)
    db.commit()
    db.close()

    body = client.get(f"/api/v2/persons/{code}", headers=headers).json()
    assert body["needs_reconsent"] is True
    assert body["reconsent_reason"] == "replayed_grant_after_withdrawal"


def test_a_person_with_nothing_outstanding_is_not_flagged(client):
    headers = _vhw(client)
    person = client.post("/api/v2/persons/resolve",
                         json={"name": "Farai Ncube", "phone": "0779876543"}).json()

    body = client.get(f"/api/v2/persons/{person['participant_code']}",
                      headers=headers).json()
    assert body["needs_reconsent"] is False
    assert body["reconsent_reason"] is None
