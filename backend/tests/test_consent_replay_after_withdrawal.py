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

The test is a strict xfail: it documents a defect that is NOT fixed here,
because the fix is a change to the consent write path and that was explicitly
deferred. When somebody fixes it, this flips to XPASS and the suite fails
until the marker is removed -- which is the point.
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

def test_a_replayed_consent_writes_a_second_row(client):
    """Confirms the known gap, so the premise of the xfail below is tested
    rather than assumed."""
    from db_models import ConsentRecord
    from services import consent

    db = _session(client)
    person_id, text_id = _setup(db)

    for _ in range(2):          # the original, then the replay
        consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()

    rows = db.query(ConsentRecord).filter_by(
        person_id=person_id, permission=PERMISSION
    ).all()
    assert len(rows) == 2, "no uniqueness constraint; a replay duplicates"
    db.close()


def test_there_is_no_idempotency_key_on_the_consent_write(client):
    """`POST /api/v2/screenings` deduplicates on `client_session_uuid`.
    The consent write has no equivalent, which is why the replay duplicates."""
    import inspect

    from services import consent

    signature = inspect.signature(consent.record)
    assert "idempotency_key" not in signature.parameters
    assert "client_session_uuid" not in signature.parameters


# ──────────────────────────────── and after a withdrawal it is not harmless

@pytest.mark.xfail(
    reason="KNOWN DEFECT, not fixed here. consent.record() appends "
           "unconditionally and consent._standing() takes the newest "
           "non-withdrawn row, so a consent queued offline before a "
           "withdrawal and replayed after it silently restores the "
           "permission. The fix changes the consent write path, which was "
           "deferred deliberately. Flips to XPASS when fixed.",
    strict=True,
)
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
    consent.record(db, person_id, PERMISSION, True, consent_text_id=text_id)
    db.commit()

    still_withdrawn = consent.granted(db, person_id, PERMISSION) is False
    db.close()
    assert still_withdrawn, (
        "a withdrawn permission came back by itself. CLAUDE.md requires the "
        "withdrawal mechanism to be demonstrable, and a grant that returns "
        "when a queued request replays is not."
    )
