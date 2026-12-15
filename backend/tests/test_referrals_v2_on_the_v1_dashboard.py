"""One v2 referral must not take the whole referral queue down.

**The outage.** A referral created by the v2 pipeline is keyed to a
`result_id` and a `person_id`; it has no `miner_id` and no `screening_id`, and
`db_models.Referral` says so in its own comments. `_referral_to_out` read
`referral.miner.name` and `referral.screening.tier` unconditionally, so a
single v2 row made `GET /api/referrals` raise `AttributeError` and answer 500
-- and because a 500 goes out without CORS headers, the dashboard showed a
CORS error instead of the real one, which is what sent the first diagnosis
looking in the wrong place.

Fourteen such rows reached production with the 11 December 2026 demonstration
seed. The route had been failing ever since, and `/api/dashboard/today` kept
answering 200 throughout -- not because it copes, but because it inner-joins
`Miner` and `Screening` and therefore drops every v2 referral silently. That
second bug is tested here too: a queue that 500s gets fixed, and a count that
is quietly wrong does not.
"""

import pathlib
import sys
from datetime import datetime, timedelta, timezone

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


def _login(client, email="hospital@silicaguard.health", password="hospital123"):
    resp = client.post("/api/auth/login", json={"email": email, "password": password})
    return resp.json()["access_token"]


def _headers(client):
    return {"Authorization": f"Bearer {_login(client)}"}


def _session(client):
    import database

    return next(client.app.dependency_overrides[database.get_db]())


def _make_v2_referral(db, *, tier="RED", with_site=True, with_person=True,
                      with_result=True, code="SG-V2AA"):
    """A referral shaped exactly as `services/referrals_v2.py` leaves one:
    `result_id` and `person_id` set, `miner_id` and `screening_id` NULL."""
    from db_models import (Facility, Person, Referral, ScreeningResult,
                           ScreeningSession, Site)

    site = None
    if with_site:
        site = Site(name="Gaika Mine area (demo)", district="Kwekwe")
        db.add(site)
        db.flush()

    # The session always needs a person -- `screening_sessions.person_id` is
    # NOT NULL. `with_person=False` means the REFERRAL carries no person_id,
    # which is the case being tested; it does not mean the session is
    # orphaned, which the schema forbids anyway.
    session_person = Person(participant_code="DEMOM003" if with_person else "DEMOX99")
    db.add(session_person)
    db.flush()
    person = session_person if with_person else None

    result = None
    if with_result:
        session = ScreeningSession(
            person_id=session_person.id,
            channel="APP",
            site_id=site.id if site else None,
        )
        db.add(session)
        db.flush()
        result = ScreeningResult(
            session_id=session.id, condition_code="silicosis", tier=tier,
            method="deterministic_rules",
        )
        db.add(result)
        db.flush()

    facility = Facility(name="Kwekwe District Hospital")
    db.add(facility)
    db.flush()

    referral = Referral(
        screening_id=None,
        miner_id=None,
        result_id=result.id if result else None,
        person_id=person.id if person else None,
        condition_code="silicosis",
        referral_code=code,
        status="pre_alerted",
        facility_id=facility.id,
        deadline=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=2),
    )
    db.add(referral)
    db.commit()
    return referral


# ───────────────────────────────────────────────── the route no longer 500s

def test_the_referral_queue_answers_with_a_v2_referral_in_it(client):
    """**The assertion.** Before the fix this was a 500."""
    db = _session(client)
    _make_v2_referral(db)
    db.close()

    response = client.get("/api/referrals", headers=_headers(client))
    assert response.status_code == 200, response.text
    rows = response.json()
    assert len(rows) == 1


def test_a_v2_referral_shows_the_participant_code_not_a_decrypted_name(client):
    """Identity stays out of a route guarded only by a flat Bearer token.

    `CLAUDE.md` records the 3 November defect: every route in `persons.py`
    took any valid token, so "a researcher, a national stakeholder or a
    programme sponsor could read a decrypted name". This route has the same
    flat guard, so it answers with the code the worker carries on a card --
    the same answer `routers/referral_lookup.py` already gives.
    """
    db = _session(client)
    _make_v2_referral(db)
    db.close()

    row = client.get("/api/referrals", headers=_headers(client)).json()[0]
    assert row["miner_name"] == "DEMOM003"
    assert row["tier"] == "RED"
    assert row["mine_site"] == "Gaika Mine area (demo)"


def test_the_tier_comes_from_the_v2_result_not_from_a_guess(client):
    db = _session(client)
    _make_v2_referral(db, tier="ORANGE")
    db.close()

    assert client.get("/api/referrals", headers=_headers(client)).json()[0]["tier"] == "ORANGE"


# ───────────────────────────────────── v1 rows are untouched by the change

def test_a_v1_referral_still_shows_the_miner_name(client):
    from db_models import Facility, Miner, Referral, Screening

    db = _session(client)
    miner = Miner(name="Tendai Moyo", phone="+263791000900", mine_site="Empress Nickel")
    db.add(miner)
    db.flush()
    screening = Screening(miner_id=miner.id, tier="RED", channel="APP")
    db.add(screening)
    db.flush()
    facility = Facility(name="Kwekwe District Hospital")
    db.add(facility)
    db.flush()
    db.add(Referral(screening_id=screening.id, miner_id=miner.id, status="pre_alerted",
                    referral_code="SG-V1AA", facility_id=facility.id))
    db.commit()
    db.close()

    row = client.get("/api/referrals", headers=_headers(client)).json()[0]
    assert row["miner_name"] == "Tendai Moyo"
    assert row["mine_site"] == "Empress Nickel"
    assert row["tier"] == "RED"


def test_v1_and_v2_referrals_are_listed_together(client):
    from db_models import Facility, Miner, Referral, Screening

    db = _session(client)
    _make_v2_referral(db, code="SG-V2BB")
    miner = Miner(name="Farai Ncube", phone="+263791000901", mine_site="Globe & Phoenix")
    db.add(miner)
    db.flush()
    screening = Screening(miner_id=miner.id, tier="ORANGE", channel="APP")
    db.add(screening)
    db.flush()
    facility = db.query(Facility).first()
    db.add(Referral(screening_id=screening.id, miner_id=miner.id, status="pre_alerted",
                    referral_code="SG-V1BB", facility_id=facility.id))
    db.commit()
    db.close()

    rows = client.get("/api/referrals", headers=_headers(client)).json()
    assert len(rows) == 2
    assert {r["miner_name"] for r in rows} == {"DEMOM003", "Farai Ncube"}


# ──────────────────────────────── a broken v2 row degrades, never crashes

@pytest.mark.parametrize("missing", ["person", "result", "site"])
def test_a_v2_referral_with_a_missing_link_still_lists(client, missing):
    """Degrade visibly rather than crash, and never invent a tier.

    A wrong tier on a referral queue is worse than a visibly missing one.
    """
    db = _session(client)
    _make_v2_referral(
        db,
        with_person=(missing != "person"),
        with_result=(missing != "result"),
        with_site=(missing != "site"),
    )
    db.close()

    response = client.get("/api/referrals", headers=_headers(client))
    assert response.status_code == 200, response.text
    row = response.json()[0]
    if missing == "person":
        assert row["miner_name"] == "(unidentified)"
    if missing == "result":
        assert row["tier"] == "UNKNOWN"
    if missing == "site":
        assert row["mine_site"] is None


def test_patch_returns_the_v2_fields_rather_than_placeholders(client):
    """The update route shares the helper, so it shared the crash."""
    db = _session(client)
    referral = _make_v2_referral(db)
    referral_id = referral.id
    db.close()

    response = client.patch(
        f"/api/referrals/{referral_id}",
        json={"status": "attended"},
        headers=_headers(client),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "attended"
    assert body["miner_name"] == "DEMOM003"
    assert body["tier"] == "RED"


# ───────────────────── the quieter bug: today's counts drop v2 referrals

@pytest.mark.xfail(
    reason="GET /api/dashboard/today inner-joins Miner and Screening, so every "
           "v2 referral is dropped from Refer Now rather than counted. Known, "
           "separate from the 500, and not fixed in the same change: the Home "
           "screen reads this and mobile/ is not mine to retest today.",
    strict=True,
)
def test_refer_now_counts_a_v2_red_referral(client):
    db = _session(client)
    _make_v2_referral(db, tier="RED")
    db.close()

    assert client.get("/api/dashboard/today").json()["refer_now"]["count"] == 1
