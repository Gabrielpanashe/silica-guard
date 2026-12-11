"""The pilot gate fails while demonstration content exists, and only then.

`scripts/pilot_readiness.py` is the control that makes 11 December 2026's
decision reversible. Demonstration wording was written into production for the
Ministry demonstration: English drafted by an engineer, recorded as
Clinical-Lead-approved on the team lead's authority, with Shona and Ndebele
holding the English labelled as awaiting translation.

`tests/test_demo_content_is_local_only.py` could not catch that -- it checks
the LOCAL fixture marker, and the suite cannot reach production. So this file
tests the stricter check instead, and it tests the property that matters:
**the gate is red while the content is there and green when it is gone.**

A gate that is always red is ignored within a week, and a gate that is always
green is decoration. Both failures are asserted against here.
"""

import pathlib
import sys

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from scripts import load_prod_demo_content, pilot_readiness          # noqa: E402


@pytest.fixture()
def db(client):
    """The suite's own SQLite session, via the app's dependency override."""
    import database

    session = next(client.app.dependency_overrides[database.get_db]())
    yield session
    session.close()


def _patch_session(monkeypatch, session):
    """Point `pilot_readiness.findings()` at the suite's session.

    It calls `get_fresh_session()`, which would open a second connection to
    whatever `DATABASE_URL` names. Under pytest that is a different SQLite
    file from the one the fixtures wrote to, so the check would look at an
    empty database and pass for the wrong reason.
    """
    import database

    monkeypatch.setattr(database, "get_fresh_session", lambda: session)
    # `findings()` imports it inside the function, so patching the module
    # attribute is enough -- but a no-op close keeps the fixture usable after.
    monkeypatch.setattr(session, "close", lambda: None)


# ───────────────────────────────────────────────────── green on a clean database

def test_ready_when_no_demonstration_content(db, monkeypatch):
    _patch_session(monkeypatch, db)
    assert pilot_readiness.findings() == []


# ────────────────────────────────────────────── red on production demo content

def test_not_ready_after_the_production_loader_runs(db, monkeypatch):
    from datetime import datetime

    messages, consents = load_prod_demo_content.insert(db, datetime(2026, 12, 11, 6, 0))
    assert messages == 65, "the loader should write every code v1.1 references"
    assert consents == 1

    _patch_session(monkeypatch, db)
    problems = pilot_readiness.findings()
    assert problems, "the gate must be red while demonstration content exists"
    joined = " ".join(problems)
    assert "message(s) are demonstration content" in joined
    assert "consent text(s) are demonstration content" in joined


def test_not_ready_on_the_local_fixture_marker(db, monkeypatch):
    """The older marker is still caught, so the two checks do not have a gap
    between them."""
    from datetime import datetime

    from scripts import _demo_content

    _demo_content.insert(db, datetime(2026, 12, 11, 6, 0))

    _patch_session(monkeypatch, db)
    problems = pilot_readiness.findings()
    assert problems
    assert any("demonstration content" in p for p in problems)


def test_green_again_once_the_content_is_removed(db, monkeypatch):
    """The property that makes this a gate rather than a permanent red light."""
    from datetime import datetime

    from db_models import ConsentText, Message, MessageText

    load_prod_demo_content.insert(db, datetime(2026, 12, 11, 6, 0))
    _patch_session(monkeypatch, db)
    assert pilot_readiness.findings() != []

    db.query(MessageText).delete()
    db.query(Message).delete()
    db.query(ConsentText).delete()
    db.commit()

    assert pilot_readiness.findings() == [], (
        "removing the demonstration rows must clear the gate -- otherwise "
        "nobody can ever satisfy it and it stops being read"
    )


# ───────────────────────────────────────── what the loader promises about itself

def test_loader_never_writes_the_local_fixture_marker():
    """The production loader must not borrow the local marker, or
    `test_demo_content_is_local_only.py` would start failing in CI for a
    reason that has nothing to do with the local fixture."""
    from scripts import _demo_content

    assert _demo_content.FIXTURE_MARKER not in load_prod_demo_content.PROD_DEMO_APPROVER


def test_loader_approver_states_who_actually_drafted_it():
    """The provenance string is the whole defence of this decision. If it ever
    shortens to a bare name, the record becomes a claim nobody can check."""
    approver = load_prod_demo_content.PROD_DEMO_APPROVER
    assert "Gabriel Musemani" in approver
    assert "not authored by Gabriel" in approver
    assert "DEMONSTRATION CONTENT" in approver
    assert "Panashe M. Chandiwana" in approver


def test_every_non_english_field_is_labelled_not_a_translation():
    """No runtime machine translation, and nothing that looks like one."""
    for code, (channel, _p, english, _ph) in load_prod_demo_content._demo_content.all_records().items():
        prefix = load_prod_demo_content.prefix_for(channel, english)
        assert "TRANSLATION PENDING" in prefix, code


def test_all_records_fit_gsm7_and_their_channel_budget():
    assert load_prod_demo_content.check_all() == []
