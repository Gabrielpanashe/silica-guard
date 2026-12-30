"""`GET /api/dashboard/today` counts v2 referrals. It used not to.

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

**Fixed 30 December 2026** with outer joins and a tier read from whichever
side of the pipeline produced it. The strict `xfail` that pinned the bug is
now a plain assertion, which is what a strict marker is for: it made removing
the marker a required part of fixing the thing.

A v2 row shows the **participant code and no telephone number**. This route is
unauthenticated; the name and number are encrypted on `persons` and `contacts`
and decrypting either here would hand identified data to anyone who can reach
the URL. `phone` is a required field, so it is `""` rather than null and the
response shape is unchanged. That is a real functional loss -- a health worker
cannot ring the miner back from this list -- and it is the correct trade until
the device credential and the scoped v2 worklist exist.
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

def test_refer_now_counts_a_v2_red_referral(client):
    """**The assertion this file was written for.** A RED referral a worker is
    waiting on must be counted whichever pipeline created it."""
    db = _session(client)
    _v2_referral(db, tier="RED")
    db.close()

    body = client.get("/api/dashboard/today").json()
    assert body["refer_now"]["count"] == 1
    assert len(body["refer_now"]["items"]) == 1


def test_the_v2_row_carries_the_code_and_no_phone_number(client):
    """Unauthenticated route: the participant code, and nothing identified."""
    db = _session(client)
    _v2_referral(db, tier="RED")
    db.close()

    item = client.get("/api/dashboard/today").json()["refer_now"]["items"][0]
    assert item["miner_name"] == "DEMOM003"
    assert item["phone"] == "", "no telephone number on an unauthenticated route"
    assert item["tier"] == "RED"
    assert item["mine_site"] == "Gaika Mine area (demo)"


def test_a_v1_red_referral_is_still_counted_with_its_name_and_number(client):
    """The outer join must not change v1 behaviour. This route has always
    returned a name and number without a login -- see the handler's own
    docstring on that tradeoff -- and that is not what this change is for."""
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
                    referral_code="SG-V1RED", facility_id=facility.id))
    db.commit()
    db.close()

    item = client.get("/api/dashboard/today").json()["refer_now"]["items"][0]
    assert item["miner_name"] == "Tendai Moyo"
    assert item["phone"] == "+263791000900"


def test_v1_and_v2_red_referrals_are_counted_together(client):
    """The regression that started this: the count, not just the list."""
    from db_models import Facility, Miner, Referral, Screening

    db = _session(client)
    _v2_referral(db, tier="RED", code="SG-V2RED")
    miner = Miner(name="Farai Ncube", phone="+263791000901", mine_site="Globe & Phoenix")
    db.add(miner)
    db.flush()
    screening = Screening(miner_id=miner.id, tier="RED", channel="APP")
    db.add(screening)
    db.flush()
    db.add(Referral(screening_id=screening.id, miner_id=miner.id, status="pre_alerted",
                    referral_code="SG-V1RED", facility_id=db.query(Facility).first().id))
    db.commit()
    db.close()

    body = client.get("/api/dashboard/today").json()
    assert body["refer_now"]["count"] == 2
    assert {i["miner_name"] for i in body["refer_now"]["items"]} == {
        "DEMOM003", "Farai Ncube"
    }


def test_a_non_red_v2_referral_is_not_counted(client):
    """**The failure case.** Refer Now is RED and open. An ORANGE v2 referral
    is a real referral and belongs on the dashboard queue, not on this list --
    the outer join must not sweep it in."""
    db = _session(client)
    _v2_referral(db, tier="ORANGE")
    db.close()

    assert client.get("/api/dashboard/today").json()["refer_now"]["count"] == 0


def test_a_closed_v2_referral_is_not_counted(client):
    """Also a failure case: status, not just tier, still filters."""
    from db_models import Referral

    db = _session(client)
    referral = _v2_referral(db, tier="RED")
    referral.status = "attended"
    db.commit()
    db.close()

    assert client.get("/api/dashboard/today").json()["refer_now"]["count"] == 0


def test_an_orphaned_v2_referral_is_excluded_rather_than_guessed(client):
    """A referral whose result row cannot be read has no knowable tier, so it
    cannot be known to be RED and is not counted. It must not crash the route
    either. `services/referrals_v2.py` refuses to create one, so this is a
    data-integrity case rather than an expected one -- and the route answering
    200 while silently excluding it is exactly the shape of the bug this file
    exists for, which is why it is asserted rather than assumed."""
    db = _session(client)
    _v2_referral(db, tier="RED", with_result=False)
    db.close()

    response = client.get("/api/dashboard/today")
    assert response.status_code == 200, response.text
    assert response.json()["refer_now"]["count"] == 0


def test_the_site_filter_matches_a_v2_referral_by_its_session_site(client):
    """`?site=` filtered on `miners.mine_site` only, which would have put every
    v2 row back in the bin the outer join just took it out of."""
    db = _session(client)
    _v2_referral(db, tier="RED")
    db.close()

    hit = client.get("/api/dashboard/today?site=Gaika Mine area (demo)").json()
    assert hit["refer_now"]["count"] == 1
    miss = client.get("/api/dashboard/today?site=Somewhere Else").json()
    assert miss["refer_now"]["count"] == 0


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
