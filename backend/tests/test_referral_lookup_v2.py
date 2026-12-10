"""The hospital lookup page, for a referral keyed to a result.

**The defect this file exists for, reproduced below before it was fixed.**
`GET /api/referrals/lookup/{code}` read `referral.screening.tier` and
`referral.miner.name`. On a referral created by `services/referrals_v2.py`
both of those relationships are null -- `screening_id` and `miner_id` are
empty, and `result_id` and `person_id` carry the keys instead. So the first
attribute raised `AttributeError` and FastAPI returned **500**.

Found on 10 December 2026 by running a v2 referral through the demonstration
preflight. The same structural mismatch that silently killed the referral
cascade in November, and the same way of finding it: put a v2 row through a v1
code path.

**Why this one is worse than the cascade's silent skip.** This is the
hospital-facing page. A clerk opens it, types the code from the worker's card
and confirms he attended -- the single step that makes referral completion
*measured* rather than assumed, and referral completion is the metric the
whole system is judged on. A 500 here means the loop cannot be closed at all,
and it would have appeared in production the moment the first v2 referral
existed.

Two deliberate differences from the v1 response are asserted rather than
assumed, because both are privacy decisions rather than data limitations:
this route is unauthenticated, so it returns a **participant code and not a
name**, and it returns **no advice line** because none is approved.
"""

import database


def _session(client):
    return next(client.app.dependency_overrides[database.get_db]())


def _v2_referral(db, *, tier="ORANGE", code="SG-V2LK", site="Globe & Phoenix"):
    """A referral as `referrals_v2.create_for_result()` makes one."""
    from db_models import (Person, Referral, ScreeningResult, ScreeningSession,
                           Site)

    person = Person(participant_code="LOOKUP1")
    db.add(person)
    db.flush()

    site_row = Site(name=site, district="Kwekwe")
    db.add(site_row)
    db.flush()

    session = ScreeningSession(person_id=person.id, channel="APP", site_id=site_row.id)
    db.add(session)
    db.flush()

    result = ScreeningResult(
        session_id=session.id, condition_code="silicosis", tier=tier,
        score=0, confidence=1.0, method="deterministic_rules",
        instrument_code="SILICA-ASM", instrument_version=2,
        ruleset_version="SILICA-ASM-v2", scored_tier=tier,
    )
    db.add(result)
    db.flush()

    referral = Referral(
        result_id=result.id, person_id=person.id, condition_code="silicosis",
        referral_code=code, status="open", reminder_stage=0,
        hospital="Kwekwe District Hospital",
        # The real shape `services/referrals_v2.py` writes: a provenance
        # DICTIONARY, not a list of reasons. The first version of this test
        # invented a list, so it passed while the route returned 500 on real
        # data -- the live preflight caught what the test had assumed.
        contributing_reasons=(
            '{"condition": "silicosis", "deterioration_changed": false, '
            '"instrument": "SILICA-ASM v2", "override_fired": false, '
            '"override_rule_codes": [], "scored_tier": "ORANGE", '
            '"tier": "ORANGE"}'
        ),
    )
    db.add(referral)
    db.commit()
    return referral


def _v1_referral(db, *, code="SG-V1LK"):
    from db_models import Miner, Referral, Screening

    miner = Miner(name="Tendai Moyo", phone="0771234500", mine_site="Gaika")
    db.add(miner)
    db.flush()
    screening = Screening(miner_id=miner.id, tier="ORANGE", channel="APP",
                          advice_line="Wear your mask.")
    db.add(screening)
    db.flush()
    referral = Referral(screening_id=screening.id, miner_id=miner.id,
                        referral_code=code, status="open",
                        hospital="Kwekwe District Hospital")
    db.add(referral)
    db.commit()
    return referral


# ------------------------------------------------- the defect, reproduced

def test_a_v2_referral_no_longer_returns_500(client):
    """**The regression this file exists for.**"""
    db = _session(client)
    _v2_referral(db)
    db.close()

    response = client.get("/api/referrals/lookup/SG-V2LK")
    assert response.status_code == 200, (
        f"HTTP {response.status_code}: the hospital lookup is reading v1 "
        f"relationships off a v2 referral again. {response.text[:200]}"
    )


def test_it_serves_the_level_from_the_result_row(client):
    db = _session(client)
    _v2_referral(db, tier="RED", code="SG-V2RED")
    db.close()

    body = client.get("/api/referrals/lookup/SG-V2RED").json()
    assert body["tier"] == "RED"
    assert body["referral_code"] == "SG-V2RED"
    assert body["status"] == "open"


def test_it_returns_a_participant_code_and_not_a_name(client):
    """This endpoint is unauthenticated by design -- hospital staff have no
    login. A `Person`'s name is encrypted and §8.2 separates identity from
    clinical content, so returning a decrypted name here would turn a
    six-character code space into a name-harvesting endpoint. The participant
    code is what the worker carries and what the clerk needs."""
    db = _session(client)
    _v2_referral(db, code="SG-V2NAM")
    db.close()

    body = client.get("/api/referrals/lookup/SG-V2NAM").json()
    assert body["miner_name"] == "LOOKUP1"
    assert "Tendai" not in str(body)


def test_it_returns_no_advice_line_rather_than_inventing_one(client):
    """No patient-facing string is approved (item 1.6b), so the field is
    empty rather than filled with something plausible."""
    db = _session(client)
    _v2_referral(db, code="SG-V2ADV")
    db.close()

    assert client.get("/api/referrals/lookup/SG-V2ADV").json()["advice_line"] is None


def test_it_serves_the_site_and_the_contributing_reasons(client):
    db = _session(client)
    _v2_referral(db, code="SG-V2SIT", site="Indarama workings")
    db.close()

    body = client.get("/api/referrals/lookup/SG-V2SIT").json()
    assert body["mine_site"] == "Indarama workings"
    # Rendered from the provenance dictionary into lines a clerk can read,
    # not dumped as JSON and not handed to Pydantic as a dict.
    assert isinstance(body["contributing_factors"], list)
    assert all(isinstance(line, str) for line in body["contributing_factors"])
    assert "Screened for: silicosis" in body["contributing_factors"]
    assert "Instrument: SILICA-ASM v2" in body["contributing_factors"]


def test_a_red_flag_and_a_deterioration_are_named_for_the_clerk(client):
    """The two lines that change what a clerk does: a red flag was recorded,
    and the worker is worse than last time."""
    db = _session(client)
    referral = _v2_referral(db, tier="RED", code="SG-V2RSN")
    referral.contributing_reasons = (
        '{"condition": "silicosis", "deterioration_changed": true, '
        '"instrument": "SILICA-ASM v2", "override_fired": true, '
        '"override_rule_codes": ["haemoptysis_now"], "scored_tier": "ORANGE", '
        '"tier": "RED"}'
    )
    db.commit()
    db.close()

    factors = client.get("/api/referrals/lookup/SG-V2RSN").json()["contributing_factors"]
    assert "Red-flag answer recorded: haemoptysis_now" in factors
    assert "Worse than this worker's previous screening" in factors
    assert "Raised from ORANGE to RED before referral" in factors


def test_a_legacy_list_still_passes_through(client):
    """Any row written before this, and v1 rows, hold a plain list."""
    db = _session(client)
    referral = _v2_referral(db, code="SG-V2LEG")
    referral.contributing_reasons = '["Cough three weeks or more"]'
    db.commit()
    db.close()

    body = client.get("/api/referrals/lookup/SG-V2LEG").json()
    assert body["contributing_factors"] == ["Cough three weeks or more"]


def test_malformed_reasons_do_not_break_the_page(client):
    """A clerk must get the facility and the deadline even if this column is
    unreadable. It is context, not the point of the page."""
    db = _session(client)
    referral = _v2_referral(db, code="SG-V2BAD")
    referral.contributing_reasons = "not json at all"
    db.commit()
    db.close()

    response = client.get("/api/referrals/lookup/SG-V2BAD")
    assert response.status_code == 200
    assert response.json()["contributing_factors"] == []


def test_attendance_can_be_confirmed_on_a_v2_referral(client):
    """The write half. It only ever touched `status` and `attended_at`, so it
    was never broken -- asserted so that a later change cannot break it
    without saying so, since this is the write the headline metric is
    computed from."""
    db = _session(client)
    _v2_referral(db, code="SG-V2ATT")
    db.close()

    assert client.post("/api/referrals/lookup/SG-V2ATT/confirm-attendance").status_code == 200
    body = client.get("/api/referrals/lookup/SG-V2ATT").json()
    assert body["status"] == "attended"
    assert body["attended_at"]

    # A repeat is a 409, not a second attendance: this is the one write on an
    # unauthenticated surface that could make a referral look completed.
    assert client.post("/api/referrals/lookup/SG-V2ATT/confirm-attendance").status_code == 409


# --------------------------------------------------- v1 is left alone

def test_a_v1_referral_still_serves_its_name_and_advice_line(client):
    """The fix must not change the v1 response, which the dashboard and the
    hospital page have been reading since August."""
    db = _session(client)
    _v1_referral(db)
    db.close()

    body = client.get("/api/referrals/lookup/SG-V1LK").json()
    assert body["miner_name"] == "Tendai Moyo"
    assert body["mine_site"] == "Gaika"
    assert body["advice_line"] == "Wear your mask."
    assert body["tier"] == "ORANGE"


def test_an_unknown_code_is_still_a_404(client):
    assert client.get("/api/referrals/lookup/SG-NOPE").status_code == 404
