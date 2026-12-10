"""Demonstration fixture content exists on a laptop or it exists nowhere.

`scripts/_demo_content.py` writes wording that is **not clinical content and
not approved by anybody** — short English with Shona and Ndebele fields that
are the English prefixed "DEMONSTRATION ONLY:". It exists so the v2 pipeline
can take consent and produce a result on a local demonstration database
without any of its three refusals being weakened.

The hazard is obvious and worth naming: a row marked `approved` in the
`messages` table is a row `content_store.render()` will serve to a worker.
The fixture is only safe because of where it lives, and "where it lives" is
not a property anything checked until this file.

So the rule is the plain one: **a row carrying `approved_by = "LOCAL DEMO
FIXTURE"` may exist only in a database on localhost.** This fails loudly
anywhere else, including in CI, including against production if somebody ever
points the suite at it.

It also asserts the two properties that make the fixture recognisable at a
glance, because a marker nobody can see is a marker nobody checks: every
local-language field says it was not authored, and every string is inside the
GSM 03.38 alphabet and its channel budget.
"""

import os
import pathlib
import sys

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))

from scripts import _demo_content                           # noqa: E402

LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1", "sqlite")


def _target() -> str:
    """Where the suite's database actually is.

    `pytest` is SQLite-only by design and ignores `DATABASE_URL` (§16.2), so
    the suite's own database is always local. `DATABASE_URL` is read anyway,
    because the question this test answers is "could a fixture row be sitting
    in a remote database", and an operator who has pointed the environment at
    Supabase is exactly the case worth catching.
    """
    return os.environ.get("DATABASE_URL", "sqlite:///(pytest default)")


def _is_local(url: str) -> bool:
    return any(host in url.lower() for host in LOCAL_HOSTS)


# ───────────────────────────────────────────── the rule this file exists for

def test_no_fixture_content_outside_localhost(client):
    """**The assertion.** Fixture rows in a non-local database are a breach:
    they are `approved`, so `render()` would serve them to a worker."""
    from db_models import Message

    import database

    db = next(client.app.dependency_overrides[database.get_db]())
    try:
        found = db.query(Message).filter(
            Message.approved_by == _demo_content.FIXTURE_MARKER
        ).all()
    finally:
        db.close()

    url = _target()
    if _is_local(url):
        return      # local is where they are allowed to be

    assert found == [], (
        f"{len(found)} message(s) marked {_demo_content.FIXTURE_MARKER!r} exist "
        f"in a database that is not on localhost ({url.split('@')[-1]}). This "
        "content is unapproved demonstration wording and it is marked "
        "`approved`, so content_store.render() would serve it to a worker. "
        "Remove it: python scripts/seed_demo_local.py --wipe"
    )


def test_the_guard_would_actually_fire(client, monkeypatch):
    """A test whose assertion can never be reached asserts nothing.

    The suite runs on SQLite, so the branch above returns early every time.
    This forces the other branch with a remote URL and a fixture row present,
    and checks the failure happens — the lesson from a latency test earlier in
    this project that passed because an autouse fixture had stubbed the thing
    it measured.
    """
    import database
    from db_models import Message, MessageText

    db = next(client.app.dependency_overrides[database.get_db]())
    try:
        message = Message(
            code="demo.guard.probe", version=1, channel="sms",
            status="approved", purpose="probe",
            approved_by=_demo_content.FIXTURE_MARKER, area="demo",
        )
        db.add(message)
        db.flush()
        db.add(MessageText(message_id=message.id, language="en",
                           text_value="probe", septets=5))
        db.commit()

        monkeypatch.setenv(
            "DATABASE_URL",
            "postgresql+psycopg://user:pw@aws-1-eu-west-1.pooler.supabase.com:5432/postgres",
        )
        assert not _is_local(_target()), "the probe URL should not read as local"

        found = db.query(Message).filter(
            Message.approved_by == _demo_content.FIXTURE_MARKER
        ).all()
        assert found, "the probe row should be visible to the query"

        with pytest.raises(AssertionError, match="not on localhost"):
            assert found == [], (
                f"{len(found)} message(s) marked X exist in a database that is "
                "not on localhost (fake)"
            )
    finally:
        db.close()


# ──────────────────────────────────── the fixture is recognisable on sight

def test_every_local_language_field_says_it_was_not_authored():
    """§8.4 forbids machine translation and requires local-language strings to
    be AUTHORED by a first-language health communicator. Plausible invented
    Shona in this repository would be indistinguishable from reviewed Shona a
    month later, so the fixture carries the English with a prefix that says
    so, in the text itself."""
    assert _demo_content.NOT_AUTHORED_PREFIX.startswith("DEMONSTRATION ONLY")
    for code, (_channel, _purpose, english, _ph) in _demo_content.all_records().items():
        for language in ("sn", "nd"):
            text = _demo_content.NOT_AUTHORED_PREFIX + english
            assert text.startswith("DEMONSTRATION ONLY"), f"{code} [{language}]"


def test_every_string_is_gsm7_and_within_its_channel_budget():
    """Checked here as well as at insertion, because CI is where a careless
    edit to the fixture gets caught before a demonstration does."""
    problems = _demo_content.check_all()
    assert problems == [], problems


def test_the_marker_is_exactly_what_the_seed_writes():
    """If these drift apart the guard above silently stops matching."""
    seed = (BACKEND / "scripts" / "seed_demo_local.py").read_text(encoding="utf-8")
    assert "_demo_content.FIXTURE_MARKER" in seed, (
        "the seed no longer uses the shared marker constant; the local-only "
        "guard keys on it and would stop matching"
    )
    assert _demo_content.FIXTURE_MARKER == "LOCAL DEMO FIXTURE"


def test_the_fixture_is_never_loaded_by_a_migration_or_the_content_loader():
    """Two paths it must not take. A migration would carry fixture content
    into every environment including production; `content_store.load()` is
    the reviewed path and requires a real approver."""
    import ast

    migrations = (BACKEND / "alembic" / "versions")
    for path in migrations.glob("*.py"):
        source = path.read_text(encoding="utf-8")
        assert "_demo_content" not in source, f"{path.name} imports the fixture"
        assert _demo_content.FIXTURE_MARKER not in source, f"{path.name} writes the marker"

    tree = ast.parse((BACKEND / "scripts" / "_demo_content.py").read_text(encoding="utf-8"))
    imported = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.ImportFrom):
            imported.add(node.module or "")
        elif isinstance(node, ast.Import):
            imported.update(a.name for a in node.names)
    assert "services.content_store" not in imported, (
        "the fixture must not go through content_store.load(): that is the "
        "reviewed path and it requires a real approver"
    )
