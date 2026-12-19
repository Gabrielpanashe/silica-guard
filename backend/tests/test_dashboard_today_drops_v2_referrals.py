"""`GET /api/dashboard/today` silently drops every v2 referral.

#75 fixed the loud half of this: `GET /api/referrals` no longer 500s on a
referral that has no miner or screening. `/api/dashboard/today` never 500'd,
and it was tempting to read that as "this route already copes". It does not.
It **inner-joins** `Miner` and `Screening`:

    .join(Miner, Miner.id == Referral.miner_id)
    .join(Screening, Screening.id == Referral.screening_id)

Both columns are NULL on a v2 referral, so every one of them is dropped before
the count is taken. The route answers 200 with a number that is quietly too
low, which is why the 500 looked like an isolated problem when it was half of
one.

Fourteen v2 referrals have been on production since 11 December. The mobile
Home screen's "Refer Now" tile reads this route, so it has been
under-reporting for as long as they have existed. **A queue that errors gets
fixed; a count that is quietly wrong does not**, which is the reason this is
pinned rather than left as a comment.

Not fixed here: the fix is a LEFT join plus a tier read that falls back to the
v2 result, and `mobile/` renders the output. That is Takudzwa's to retest, so
it should land with him rather than be pushed under him.

The marker is **strict**: when the join is fixed this flips to XPASS and the
suite fails until somebody removes it.
"""

import pathlib
import sys
from datetime import datetime, timedelta, timezone

import pytest

BACKEND = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(BACKEND))


def _login(client, email="hospital@silicaguard.health", password="hospital123"):
    return client.post(
        "/api/auth/login", json={"email": email, "password": password}
    ).json()["access_token"]


def _headers(client):
    return {"Authorization": f"Bearer {_login(client)}"}


def _session(client):
    import database

    return next(client.app.dependency_overrides[database.get_db]())


def _v2_referral(db, *, tier="RED", with_person=True, with_result=True,
                 with_site=True, code="SG-V2AA"):
    """Shaped exactly as `services/referrals_v2.py` leaves one: `result_id`
    and `person_id` set, `miner_id` and `screening_id` NULL."""
    from db_models import (Facility, Person, Referral, ScreeningResult,
                           ScreeningSession, Site)

    site = None
    if with_site:
        site = Site(name="Gaika Mine area (demo)", district="Kwekwe")
        db.add(site)
        db.flush()

    # `screening_sessions.person_id` is NOT NULL, so the session always has a
    # person. `with_person=False` means the REFERRAL carries no person_id.
    owner = Person(participant_code="DEMOM003" if with_person else "DEMOX99")
    db.add(owner)
    db.flush()

    result = None
    if with_result:
        session = ScreeningSession(
            person_id=owner.id, channel="APP",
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
        screening_id=None, miner_id=None,
        result_id=result.id if result else None,
        person_id=owner.id if with_person else None,
        condition_code="silicosis", referral_code=code, status="pre_alerted",
        facility_id=facility.id,
        deadline=datetime.now(timezone.utc).replace(tzinfo=None) + timedelta(days=2),
    )
    db.add(referral)
    db.commit()
    return referral


# ───────────────────────────────────────────── the premise, so the xfail holds

def test_the_referral_queue_does_list_the_v2_referral(client):
    """#75's fix, asserted here so the xfail below cannot be blamed on the
    row simply not existing."""
    db = _session(client)
    _v2_referral(db)
    db.close()

    response = client.get("/api/referrals", headers=_headers(client))
    assert response.status_code == 200, response.text
    assert len(response.json()) == 1


# ─────────────────────────────────────────────────────── the unfixed bug

@pytest.mark.xfail(
    reason="GET /api/dashboard/today inner-joins Miner and Screening, so every "
           "v2 referral is dropped from refer_now rather than counted. The fix "
           "is a LEFT join plus a v2 tier fallback, and mobile/ renders the "
           "result, so it belongs with the owner of that screen. Flips to "
           "XPASS when fixed.",
    strict=True,
)
def test_refer_now_counts_a_v2_red_referral(client):
    """**The assertion.** A RED referral a worker is waiting on must be
    counted whichever pipeline created it."""
    db = _session(client)
    _v2_referral(db, tier="RED")
    db.close()

    assert client.get("/api/dashboard/today").json()["refer_now"]["count"] == 1


# ──────────────────────────── degraded v2 rows list rather than crash

@pytest.mark.parametrize("missing", ["person", "result", "site"])
def test_a_v2_referral_with_a_missing_link_still_lists(client, missing):
    """Not covered by #75, and the cases most likely to bite: a referral whose
    result or person cannot be read must degrade visibly, never raise, and
    never invent a tier. A wrong tier on a referral queue is worse than a
    visibly missing one."""
    db = _session(client)
    _v2_referral(
        db,
        with_person=(missing != "person"),
        with_result=(missing != "result"),
        with_site=(missing != "site"),
    )
    db.close()

    response = client.get("/api/referrals", headers=_headers(client))
    assert response.status_code == 200, response.text
    row = response.json()[0]
    if missing == "result":
        assert row["tier"] == "UNKNOWN", "a tier must never be guessed"
    if missing == "site":
        assert row["mine_site"] is None
    assert row["miner_name"], "the row must still carry a label of some kind"


def test_patch_on_a_v2_referral_returns_its_fields(client):
    """The update route shares the helper, so it shared the crash. #75 fixed
    both call sites; this pins the second one, which had no test."""
    db = _session(client)
    referral_id = _v2_referral(db).id
    db.close()

    response = client.patch(
        f"/api/referrals/{referral_id}", json={"status": "attended"},
        headers=_headers(client),
    )
    assert response.status_code == 200, response.text
    body = response.json()
    assert body["status"] == "attended"
    assert body["miner_name"] == "DEMOM003"
    assert body["tier"] == "RED"
