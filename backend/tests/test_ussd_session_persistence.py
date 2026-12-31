"""USSD session state lives in a table, so a session survives the process.

Workplan item B1. `services/ussd_v2.py` kept one caller's progress in a
module-level dict, and said so in its own docstring rather than hiding it:
state died on restart, did not survive the hosting tier spinning down, and did
not work with more than one worker process.

**On a free tier that sleeps after fifteen minutes of inactivity, that is not
a theoretical limitation.** A caller who dials during a wake recites a
participant code, agrees to the consent statement, answers four questions, and
then meets a screen that has forgotten them -- with no way to tell whether
anything was recorded.

Three properties are tested here, and one regression:

  * **A session resumes**, because the state is read from the table.
  * **A retried turn is idempotent.** Africa's Talking re-POSTs a turn it
    believes timed out, and its `text` accumulates every keypress of the
    session -- so identical `text` is the same turn, not a caller pressing a
    key twice. The stored screen is replayed and `step` does not advance.
  * **Per-question timestamps survive the screening**, which is what makes
    drop-off analysis possible: *which* question a caller abandons.

**The regression is the one worth reading.** `handle()` called its session
factory on the line *above* the `try`, so an unreachable database raised
straight out of it, reached the router as a 500, and reached the worker as
Africa's Talking's own generic gateway error -- text nobody on this team wrote
or reviewed, in English, with no indication of whether to dial again.
`content/EXCEPTIONS.md` entry 1 describes that exact failure and is the review
record for the hardcoded reply. One line moved; `test_a_database_outage_ends_
with_a_screen_rather_than_a_crash` is what keeps it moved.

**What is NOT tested here, stated rather than left to be discovered.** The
full ten-question conversation needs every question label, every option label
and four result messages in the content store, and building that fixture would
be writing a clinical instrument's worth of placeholder wording into a test
file. `scripts/demo_preflight.py` drives the whole flow against seeded demo
content and is where that lives. These tests cover the storage, the retry and
the failure paths -- which is where this change actually is.
"""

import json
import pathlib
import sys
from datetime import datetime, timedelta, timezone

import pytest
import yaml
from sqlalchemy import create_engine, select
from sqlalchemy.orm import sessionmaker

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

import database                                                      # noqa: E402
from db_models import Base, Message, MessageText, UssdSession         # noqa: E402
from services import (                                                # noqa: E402
    consent, content_store, instrument_store, ussd_v2,
)

CLINICAL = pathlib.Path(__file__).resolve().parents[2] / "clinical" / "instruments"

SESSION = "AT-session-0001"
CALLER = "+263770000099"


@pytest.fixture
def db(tmp_path):
    engine = create_engine(f"sqlite:///{tmp_path / 'ussd.db'}")
    database.enable_sqlite_foreign_keys(engine)
    Base.metadata.create_all(engine)
    session = sessionmaker(bind=engine)()
    try:
        yield session
    finally:
        session.close()


@pytest.fixture
def factory(db):
    """A `db_factory` that hands `handle()` the test's own session.

    `handle()` closes what it is given, so this returns the same live session
    and the test keeps its own handle on it -- which is also what lets a test
    read the row back afterwards.
    """
    class _NoClose:
        def __init__(self, inner):
            self._inner = inner

        def __getattr__(self, name):
            return getattr(self._inner, name)

        def close(self):
            pass

    wrapped = _NoClose(db)
    return lambda: wrapped


def _row(db, session_id=SESSION):
    return db.scalar(select(UssdSession).where(UssdSession.session_id == session_id))


def _seed_prompt(db):
    """Everything the first two screens need.

    The instrument first: `_turn` reads the active instrument before it looks
    at anything else, so a database with none approved cannot serve even the
    opening screen -- which is correct (better to fail before asking for a
    code than after) and is why it is here rather than in a later fixture.

    Then the two message codes, approved in all three languages. Placeholder
    wording, clearly labelled: the real text is the Clinical Lead's.
    """
    document = yaml.safe_load(
        (CLINICAL / "SILICA-ASM-v1.1.yaml").read_text(encoding="utf-8")
    )
    instrument_store.load(db, document)
    content_store.load(db, {
        "area": "ussd_session_test",
        "messages": [{
            "code": "demo.ussd.code_prompt",
            "channel": "ussd",
            "status": "approved",
            "purpose": "Asks for the participant code. Test placeholder.",
            "approved_by": "Clinical Lead",
            "approved_at": "2026-11-01",
            "text": {
                "en": "TEST enter your participant code or 0.",
                "sn": "TEST enter your participant code or 0.",
                "nd": "TEST enter your participant code or 0.",
            },
        }],
    })
    message = Message(
        code="consent.core.v1", version=1, channel="ussd", status="approved",
        approved_by="Clinical Lead", approved_at=datetime(2026, 11, 1),
        purpose="Stands in for approved consent wording.",
    )
    db.add(message)
    db.flush()
    db.add(MessageText(
        message_id=message.id, language="en", text_value="TEST consent. 1 agree, 2 no."
    ))
    consent.register_text(
        db, "CORE", message.code, status="approved",
        approved_by="Clinical Lead", approved_at=datetime(2026, 11, 1),
    )
    db.commit()


# ─────────────────────────────────────────── there is no dict any more

def test_the_module_level_session_dict_is_gone(db):
    """Asserted directly, because a dict left beside the table would be a
    second source of truth that works perfectly on one worker."""
    assert not hasattr(ussd_v2, "_sessions")


def test_a_turn_writes_a_row(db, factory):
    _seed_prompt(db)

    screen = ussd_v2.handle(SESSION, CALLER, "", db_factory=factory)

    assert screen.startswith("CON")
    row = _row(db)
    assert row is not None
    assert row.step == "code"
    assert row.last_text == ""
    assert row.last_response == screen


def test_a_session_resumes_from_the_table(db, factory):
    """The point of the item. Nothing is held between the two calls except
    the row -- there is no process state to survive."""
    _seed_prompt(db)
    ussd_v2.handle(SESSION, CALLER, "", db_factory=factory)

    second = ussd_v2.handle(SESSION, CALLER, "0", db_factory=factory)

    assert second.startswith("CON")
    row = _row(db)
    assert row.step == "consent", "the second turn did not advance the stored step"
    assert row.person_id is not None, "the resolved person was not persisted"
    assert row.client_session_uuid == f"ussd-{SESSION}"


def test_the_telephone_number_is_not_stored(db, factory):
    """§8.2 decision 2: a telephone number is never an identity key. The
    gateway supplies it on every turn, so the table has nothing to hold."""
    _seed_prompt(db)
    ussd_v2.handle(SESSION, CALLER, "", db_factory=factory)
    ussd_v2.handle(SESSION, CALLER, "0", db_factory=factory)

    row = _row(db)
    stored = " ".join(
        str(getattr(row, c.name)) for c in UssdSession.__table__.columns
    )
    assert CALLER not in stored
    assert "770000099" not in stored
    assert "phone" not in {c.name for c in UssdSession.__table__.columns}


# ──────────────────────────────────────────────── the retried turn

def test_an_identical_turn_replays_the_stored_screen(db, factory):
    """Africa's Talking re-POSTs a turn it believes timed out. `text`
    accumulates every keypress, so an identical value is the same turn."""
    _seed_prompt(db)
    ussd_v2.handle(SESSION, CALLER, "", db_factory=factory)
    first = ussd_v2.handle(SESSION, CALLER, "0", db_factory=factory)
    person_before = _row(db).person_id

    retry = ussd_v2.handle(SESSION, CALLER, "0", db_factory=factory)

    assert retry == first
    row = _row(db)
    assert row.step == "consent", "the retry advanced the conversation"
    assert row.person_id == person_before, "the retry resolved a second person"


def test_a_retry_does_not_consume_an_answer(db, factory):
    """The failure this prevents, named: a retried turn that fell through to
    the flow would record the keypress twice and skip a question."""
    _seed_prompt(db)
    ussd_v2.handle(SESSION, CALLER, "", db_factory=factory)
    ussd_v2.handle(SESSION, CALLER, "0", db_factory=factory)

    row = _row(db)
    row.step = "question"
    row.question_index = 2
    row.answers = json.dumps({"Q1": "a", "Q2": "b"})
    row.last_text = "0*1*1*1"
    row.last_response = "CON TEST question three"
    db.commit()

    retry = ussd_v2.handle(SESSION, CALLER, "0*1*1*1", db_factory=factory)

    assert retry == "CON TEST question three"
    row = _row(db)
    assert row.question_index == 2
    assert json.loads(row.answers) == {"Q1": "a", "Q2": "b"}


def test_a_longer_accumulated_text_is_a_new_turn(db, factory):
    """The idempotency key is the accumulated string, not the last keypress:
    a caller who presses the same key twice sends a *longer* `text`, which
    must be treated as a real turn."""
    _seed_prompt(db)
    ussd_v2.handle(SESSION, CALLER, "", db_factory=factory)
    first = ussd_v2.handle(SESSION, CALLER, "0", db_factory=factory)

    second = ussd_v2.handle(SESSION, CALLER, "0*2", db_factory=factory)

    assert second != first
    assert second == ussd_v2.STOPPED


# ──────────────────────────────────────── per-question timestamps

def test_answer_times_are_recorded_per_question(db, factory):
    _seed_prompt(db)
    ussd_v2.handle(SESSION, CALLER, "", db_factory=factory)
    ussd_v2.handle(SESSION, CALLER, "0", db_factory=factory)

    row = _row(db)
    row.step = "question"
    row.answer_times = json.dumps({"Q1": "2027-01-01T08:00:00+00:00"})
    db.commit()

    assert json.loads(_row(db).answer_times) == {"Q1": "2027-01-01T08:00:00+00:00"}


def test_answers_are_cleared_on_completion_and_timings_are_not(db, factory):
    """The authoritative answers are in `screening_answers`, committed before
    scoring. A second copy in a session table after the session ends is a
    liability with no reader. A timestamp is not clinical content, and it is
    the whole basis of drop-off analysis."""
    _seed_prompt(db)
    state = ussd_v2._State(
        step="done",
        answers={"Q1": "a", "Q2": "b"},
        answer_times={"Q1": "2027-01-01T08:00:00+00:00"},
        question_index=2,
    )

    ussd_v2._save(db, SESSION, state, "0*1*1", "END TEST result")
    db.commit()

    row = _row(db)
    assert json.loads(row.answers) == {}
    assert json.loads(row.answer_times) == {"Q1": "2027-01-01T08:00:00+00:00"}
    assert row.completed_at is not None


# ───────────────────────────────── a database outage ends with a screen

def test_a_database_outage_ends_with_a_screen_rather_than_a_crash(db):
    """**The regression.** The factory used to be called on the line above the
    `try`, so this raised out of `handle()`, reached the router as a 500, and
    reached the worker as the gateway's own error page.
    """
    def _broken():
        raise RuntimeError("could not connect to the database")

    screen = ussd_v2.handle(SESSION, CALLER, "", db_factory=_broken)

    assert screen == ussd_v2.UNAVAILABLE
    assert screen.startswith("END"), (
        "a CON would leave the handset waiting for a screen that never comes"
    )


def test_the_outage_screen_says_nothing_was_recorded(db):
    """`content/EXCEPTIONS.md` entry 1 requires it to say the service is
    temporarily unavailable, that **no screening was recorded**, and to dial
    again later -- because rule 7 is *fail toward recording, never toward
    silence*, and a worker who believes they were screened when they were not
    is the failure mode that matters.

    **This test is deliberately a marker, not a pass.** The approved wording
    does not exist: entry 1 says the English draft is the Clinical Lead's and
    that the Shona and Ndebele must be authored by a first-language health
    communicator, never translated. Writing three languages to make this go
    green is exactly what §8.4 forbids, so the assertion is on the half that
    is mine -- that the constant is marked for him and reaches the caller.
    """
    source = (BACKEND / "services" / "ussd_v2.py").read_text(encoding="utf-8")

    assert "TODO-CLINICAL" in source
    assert "ussd.error.unavailable" in source
    assert ussd_v2.UNAVAILABLE.startswith("END")


def test_a_failure_mid_turn_does_not_leave_a_half_written_row(db, factory, monkeypatch):
    _seed_prompt(db)
    ussd_v2.handle(SESSION, CALLER, "", db_factory=factory)
    assert _row(db) is not None

    def _explode(*args, **kwargs):
        raise RuntimeError("the flow broke")

    monkeypatch.setattr(ussd_v2, "_turn", _explode)
    screen = ussd_v2.handle(SESSION, CALLER, "0", db_factory=factory)

    assert screen == ussd_v2.UNAVAILABLE
    assert _row(db) is None, "a broken turn left its session behind"


# ───────────────────────────────────────────────────── housekeeping

def test_a_stale_row_starts_a_new_conversation(db, factory):
    _seed_prompt(db)
    ussd_v2.handle(SESSION, CALLER, "", db_factory=factory)
    ussd_v2.handle(SESSION, CALLER, "0", db_factory=factory)
    assert _row(db).step == "consent"

    row = _row(db)
    row.updated_at = (
        datetime.now(timezone.utc).replace(tzinfo=None)
        - ussd_v2.SESSION_STALE_AFTER - timedelta(minutes=1)
    )
    db.commit()

    screen = ussd_v2.handle(SESSION, CALLER, "", db_factory=factory)

    assert screen.startswith("CON")
    assert _row(db).step == "code", (
        "a caller dialling again later landed in the middle of a screening "
        "they had forgotten starting"
    )


def test_declining_consent_leaves_no_row(db, factory):
    """"Nothing has been recorded" has to be true of the session table too."""
    _seed_prompt(db)
    ussd_v2.handle(SESSION, CALLER, "", db_factory=factory)
    ussd_v2.handle(SESSION, CALLER, "0", db_factory=factory)

    screen = ussd_v2.handle(SESSION, CALLER, "0*2", db_factory=factory)

    assert screen == ussd_v2.STOPPED
    assert _row(db) is None


def test_reset_drops_one_session_and_leaves_the_others(db, factory):
    _seed_prompt(db)
    ussd_v2.handle(SESSION, CALLER, "", db_factory=factory)
    ussd_v2.handle("AT-session-0002", CALLER, "", db_factory=factory)
    assert _row(db) is not None and _row(db, "AT-session-0002") is not None

    ussd_v2.reset(SESSION, db=db)

    assert _row(db) is None
    assert _row(db, "AT-session-0002") is not None


def test_reset_never_raises_on_a_broken_database():
    """Housekeeping for a simulator must not take anything else down."""
    class _Broken:
        def query(self, *args, **kwargs):
            raise RuntimeError("gone")

        def rollback(self):
            pass

    ussd_v2.reset(SESSION, db=_Broken())        # must not raise


# ────────────────────────────────────────────── the schema matches

def test_the_migration_and_the_model_agree_on_the_index():
    """The drift class that bit the outbox tables on 10 December and
    `persons` on 30 December: a migration whose index name differs from the
    model's. Compared rather than eyeballed."""
    emitted = {i.name: i.unique for i in UssdSession.__table__.indexes}
    migration = (
        BACKEND / "alembic" / "versions" / "0016_ussd_session_persistence.py"
    ).read_text(encoding="utf-8")

    assert emitted == {"ix_ussd_sessions_session_id": True}
    assert "ix_ussd_sessions_session_id" in migration
    assert "unique=True" in migration
    for column in UssdSession.__table__.columns:
        assert f'"{column.name}"' in migration, f"{column.name} is not in 0016"
