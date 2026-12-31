import base64
import os
import sys
from pathlib import Path

import pytest
from fastapi.testclient import TestClient
from sqlalchemy import create_engine
from sqlalchemy.orm import sessionmaker

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

# Long enough for HS256. It was `"test-secret"` -- eleven bytes -- until the
# move from python-jose to PyJWT on 31 December 2026, which warns
# `InsecureKeyLengthWarning` below the 32 bytes RFC 7518 3.2 asks for. The
# warning is about a key this short, not about the test, and a suite that
# models a configuration we would never ship is a suite that stops reporting
# the problem. Still readable ASCII rather than a random literal, because
# `test_crypto.py` asserts the suite commits no high-entropy string anywhere
# and the secret scanner would be right to flag one.
os.environ.setdefault(
    "SECRET_KEY", "test-signing-key-deliberately-readable-not-random"
)
os.environ.setdefault("HOSPITAL_EMAIL", "hospital@silicaguard.health")
os.environ.setdefault("HOSPITAL_PASSWORD", "hospital123")
os.environ.setdefault("CIMAS_EMAIL", "cimas@silicaguard.health")
os.environ.setdefault("CIMAS_PASSWORD", "cimas123")
# Identity keys (§16.2, item 1.7). services/crypto.py deliberately has no
# fallback — a production instance must fail loudly rather than hash national
# identity numbers under a guessable default — so the suite supplies its own.
#
# DERIVED from readable ASCII rather than written as base64 literals. Two
# reasons, and the second is the real one: a digest has to be reproducible
# across runs, and a committed high-entropy string is indistinguishable from
# a real key to the secret scanner. Both literals were flagged by gitleaks
# when they were written out (PR #40), and the honest fix is to commit
# nothing that looks like key material rather than to allowlist this file.
# tests/test_crypto.py covers the missing-key path by clearing these.
_TEST_KEY_MATERIAL = b"silicaguard-test-key-not-a-secret!!"[:32]
os.environ.setdefault(
    "IDENTITY_HMAC_KEY", base64.urlsafe_b64encode(_TEST_KEY_MATERIAL).decode()
)
os.environ.setdefault(
    "CONTACT_ENCRYPTION_KEY", base64.urlsafe_b64encode(_TEST_KEY_MATERIAL).decode()
)
# Outbound restrictions are CLEARED, not defaulted, and that difference is
# the whole point. `OUTBOUND_ALLOWLIST` and `DEMO_EMAIL_RECIPIENT` are set in
# `backend/.env` on a machine that has run a demonstration, and
# `services/outbound_allowlist.py` reads them at call time -- so on 11
# December 2026 the full suite failed fourteen tests locally and passed
# cleanly in CI, purely because CI had no `.env`. Every one of those failures
# was a send test behaving correctly under a restriction it never asked for.
#
# `setdefault` would not fix it: the variable is already set. The suite has to
# unset it, for the same reason it is SQLite-only and ignores `DATABASE_URL`
# (§16.2) -- a test result that depends on the operator's environment is not
# a test result. Tests that want the allowlist on set it themselves with
# `monkeypatch.setenv`.
#
# It is an autouse fixture rather than a module-level `pop`, and that is not
# tidiness. The first attempt popped them at import time -- but conftest
# imports `main`, and `main.py` line 8 calls `load_dotenv()`, which put all
# three straight back before a single test ran. A fixture runs after every
# import has finished, which is the only place this can work.
# Plain configuration, not a "detect pytest" hack — no test should ever
# start a background scheduler thread (would leak across the per-test
# TestClient instances and slow the suite down for no benefit; the cascade
# logic itself is tested directly in test_referral_cascade.py).
os.environ.setdefault("SCHEDULER_ENABLED", "false")

import database  # noqa: E402
import main  # noqa: E402
from services import email_notifications, notifications  # noqa: E402


@pytest.fixture(autouse=True)
def _reset_lookup_limiter():
    """Empty the referral-lookup limiter between tests.

    It is module-level state shared by every test that touches
    `/api/referrals/lookup/{code}` or `/api/v2/referrals/{code}`. Without this
    the budgets carry across tests, so a file that makes a dozen lookups makes
    the next file fail -- and which file fails depends on collection order.
    That is the same class of defect as the suite reading `backend/.env`:
    a result that depends on something other than the code under test.
    """
    from services.rate_limit import lookup_limiter

    lookup_limiter.reset()
    yield
    lookup_limiter.reset()


@pytest.fixture(autouse=True)
def _reset_login_limiter():
    """Empty the login limiter between tests, for the same reason.

    More pressing here than for the lookup: the account budget is five
    failures, so three tests that each post two bad passwords would lock the
    account for whichever test ran fourth -- and in `enforce` mode, which is
    this budget's default, that test would fail on a 401 it never asked for.
    """
    from services import login_rate_limit

    login_rate_limit.reset()
    yield
    login_rate_limit.reset()


@pytest.fixture(autouse=True)
def _no_ambient_outbound_restrictions(monkeypatch):
    """Clear demonstration messaging settings leaking in from `backend/.env`."""
    for name in ("OUTBOUND_ALLOWLIST", "DEMO_EMAIL_RECIPIENT",
                 "OUTBOX_ALLOW_ANY_RECIPIENT"):
        monkeypatch.delenv(name, raising=False)


@pytest.fixture(autouse=True)
def _mock_notifications(monkeypatch):
    """services/notifications.py sends real SMS via Africa's Talking. Tests
    must never hit that live API — costs real quota, is non-deterministic,
    and would silently fail without a registered sandbox simulator number
    anyway. Every test gets this mocked automatically."""
    monkeypatch.setattr(notifications, "send_miner_result", lambda *a, **k: None)
    monkeypatch.setattr(
        notifications, "send_screening_result_sms", lambda *a, **k: True
    )
    monkeypatch.setattr(
        notifications, "send_hospital_prealert", lambda *a, **k: True
    )
    monkeypatch.setattr(
        notifications, "send_referral_reminder", lambda *a, **k: True
    )
    monkeypatch.setattr(
        notifications, "send_referral_escalation", lambda *a, **k: True
    )
    monkeypatch.setattr(
        notifications, "send_outreach_announcement", lambda *a, **k: True
    )
    monkeypatch.setattr(
        notifications, "send_education_tip", lambda *a, **k: True
    )
    # services/email_notifications.py (10 August) — same reasoning: without
    # this, every test that creates an ORANGE/RED referral would actually
    # run the real function (its own no-credentials guard means no network
    # call, since EMAIL_ADDRESS/EMAIL_APP_PASSWORD are never set in tests,
    # but it would still write a real 'skipped' row to `notifications`,
    # inconsistent with every other channel being fully mocked here).
    monkeypatch.setattr(
        email_notifications, "send_referral_alert_email", lambda *a, **k: True
    )


@pytest.fixture
def client(tmp_path, monkeypatch):
    """Points every test at a throwaway SQLite file, so we never touch
    backend/data/silicaguard.db (real dev/demo data) while testing.

    Two mechanisms cover the codebase during the ongoing SQLAlchemy ORM
    migration (see CLAUDE.md's "Current sprint status", 14 August 2026):
    modules already converted to `Depends(database.get_db)` get a real
    dependency override bound to a fresh per-test engine; modules not yet
    converted (still calling `database.get_connection()`) get the same
    result via a `DATABASE_URL` monkeypatch, since that legacy shim reads
    `DATABASE_URL` fresh on every call. Both point at the same file, so
    data is consistent no matter which style a given test's route uses.
    `database.engine` is also monkeypatched, so `init_db()` — called by
    main.py's lifespan on TestClient startup — creates tables on the test
    engine, not the real module-level one built at import time.

    Once every router/service is converted (tracked in the sprint status),
    delete the DATABASE_URL/engine monkeypatching and get_connection()
    itself, keeping only the dependency-override half of this fixture.
    """
    test_db_url = f"sqlite:///{tmp_path / 'test.db'}"
    test_engine = create_engine(test_db_url, connect_args={"check_same_thread": False})
    database.enable_sqlite_foreign_keys(test_engine)
    TestSessionLocal = sessionmaker(bind=test_engine, autoflush=False, autocommit=False)

    monkeypatch.setattr(database, "DATABASE_URL", test_db_url)
    monkeypatch.setattr(database, "engine", test_engine)

    def _override_get_db():
        db = TestSessionLocal()
        try:
            yield db
        finally:
            db.close()

    main.app.dependency_overrides[database.get_db] = _override_get_db
    try:
        with TestClient(main.app) as test_client:
            yield test_client
    finally:
        main.app.dependency_overrides.pop(database.get_db, None)
