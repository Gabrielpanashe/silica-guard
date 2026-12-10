from datetime import datetime, timezone
from unittest.mock import patch

import database
from services import notifications

FAKE_RESULT = {
    "tier": "YELLOW",
    "confidence": 0.82,
    "contributing_factors": ["test factor one", "test factor two"],
    "explanation_english": "test explanation in english",
}


def _register_miner(client, phone="+263700000001"):
    resp = client.post(
        "/api/workers",
        json={"name": "Test Miner", "phone": phone, "site": "Test Site"},
    )
    assert resp.status_code == 200
    return resp.json()["id"]


def _ten_answers():
    return [
        {"question_code": f"Q{i}", "answer_value": "x", "answer_score": 1}
        for i in range(10)
    ]


def test_create_worker(client):
    miner_id = _register_miner(client)
    assert miner_id > 0


def test_duplicate_phone_returns_409(client):
    _register_miner(client, phone="+263700000002")
    resp = client.post(
        "/api/workers", json={"name": "Duplicate", "phone": "+263700000002"}
    )
    assert resp.status_code == 409


def test_screen_miner_persists_and_returns_result(client):
    miner_id = _register_miner(client, phone="+263700000003")

    with patch("routers.screening.classify", return_value=FAKE_RESULT):
        resp = client.post(
            "/api/screen",
            json={"miner_id": miner_id, "answers": _ten_answers(), "channel": "APP"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["tier"] == "YELLOW"
    assert body["confidence"] == 0.82
    assert body["contributing_factors"] == FAKE_RESULT["contributing_factors"]
    assert body["previous_screening_id"] is None
    assert body["provisional"] is False


def test_second_screening_links_previous_screening_id(client):
    miner_id = _register_miner(client, phone="+263700000009")

    with patch("routers.screening.classify", return_value=FAKE_RESULT):
        first = client.post(
            "/api/screen", json={"miner_id": miner_id, "answers": _ten_answers()}
        ).json()
        second = client.post(
            "/api/screen", json={"miner_id": miner_id, "answers": _ten_answers()}
        ).json()

    assert first["previous_screening_id"] is None
    assert second["previous_screening_id"] is not None


def test_offline_fallback_used_marks_screening_provisional(client):
    miner_id = _register_miner(client, phone="+263700000010")

    with patch("routers.screening.classify", return_value=FAKE_RESULT):
        resp = client.post(
            "/api/screen",
            json={
                "miner_id": miner_id,
                "answers": _ten_answers(),
                "offline_fallback_used": True,
            },
        )

    assert resp.json()["provisional"] is True


def test_screen_unknown_miner_returns_404(client):
    with patch("routers.screening.classify", return_value=FAKE_RESULT):
        resp = client.post(
            "/api/screen", json={"miner_id": 999999, "answers": _ten_answers()}
        )
    assert resp.status_code == 404


def test_screen_empty_answers_rejected(client):
    miner_id = _register_miner(client, phone="+263700000004")
    resp = client.post("/api/screen", json={"miner_id": miner_id, "answers": []})
    assert resp.status_code == 422  # Pydantic min_length=1 rejects before our code runs


def test_screen_response_carries_advice_line_and_deterioration(client):
    miner_id = _register_miner(client, phone="+263700000011")

    with patch("routers.screening.classify", return_value=FAKE_RESULT):
        resp = client.post(
            "/api/screen",
            json={"miner_id": miner_id, "answers": _ten_answers(), "channel": "APP"},
        )

    body = resp.json()
    assert body["advice_line"]  # non-negotiable rule: never absent
    assert body["deterioration"]["compared_to_screening_id"] is None
    assert body["deterioration"]["changed"] is False


def test_screen_response_carries_explanation_shona(client):
    miner_id = _register_miner(client, phone="+263700000018")

    with patch("routers.screening.classify", return_value=FAKE_RESULT):
        resp = client.post(
            "/api/screen",
            json={"miner_id": miner_id, "answers": _ten_answers(), "channel": "APP"},
        )

    body = resp.json()
    assert body["explanation_shona"]  # never absent, same guarantee as advice_line


def test_screen_response_carries_real_referral_code_for_red_tier(client):
    """Real bug, fixed 16 August 2026: POST /api/screen's response never
    included the real referral_code create_referral_and_notify generates,
    so the only unauthenticated caller with no login (the VHW mobile app)
    had no way to get it and was fabricating its own client-side code
    instead — one that could never actually be looked up at a hospital.
    See models.py's ScreeningResult.referral_code docstring."""
    miner_id = _register_miner(client, phone="+263700000021")
    red_result = {**FAKE_RESULT, "tier": "RED"}

    with patch("routers.screening.classify", return_value=red_result):
        resp = client.post(
            "/api/screen",
            json={"miner_id": miner_id, "answers": _ten_answers(), "channel": "APP"},
        )

    assert resp.status_code == 200
    body = resp.json()
    assert body["referral_code"] is not None
    assert body["referral_code"].startswith("SG-")
    assert body["facility_name"]
    assert body["deadline"] is not None

    # And it must be the SAME code a hospital would actually look up —
    # not just present, but correct.
    lookup = client.get(f"/api/referrals/lookup/{body['referral_code']}")
    assert lookup.status_code == 200
    assert lookup.json()["referral_code"] == body["referral_code"]


def test_screen_response_has_no_referral_code_for_non_referred_tiers(client):
    """GREEN/YELLOW never create a referral — the new fields must stay
    None, not an empty string or a stale value from another request."""
    miner_id = _register_miner(client, phone="+263700000022")

    with patch("routers.screening.classify", return_value=FAKE_RESULT):  # YELLOW
        resp = client.post(
            "/api/screen",
            json={"miner_id": miner_id, "answers": _ten_answers(), "channel": "APP"},
        )

    body = resp.json()
    assert body["referral_code"] is None
    assert body["facility_name"] is None
    assert body["deadline"] is None


def test_green_tier_sends_screening_result_sms_not_referral(client):
    miner_id = _register_miner(client, phone="+263700000019")
    green_result = {**FAKE_RESULT, "tier": "GREEN"}

    with patch("routers.screening.classify", return_value=green_result), \
         patch.object(notifications, "send_screening_result_sms", return_value=True) as mock_sms:
        resp = client.post(
            "/api/screen",
            json={"miner_id": miner_id, "answers": _ten_answers(), "channel": "APP"},
        )

    assert resp.status_code == 200
    mock_sms.assert_called_once()
    args = mock_sms.call_args[0]
    assert args[0] == miner_id
    assert args[2] == "GREEN"
    # No referral should be created for GREEN.
    conn = database.get_connection()
    try:
        referral = conn.execute(
            "SELECT 1 FROM referrals WHERE miner_id = ?", (miner_id,)
        ).fetchone()
    finally:
        conn.close()
    assert referral is None


def test_red_tier_does_not_call_screening_result_sms_directly(client):
    """RED goes through create_referral_and_notify's own SMS (send_miner_result),
    not the GREEN/YELLOW-only send_screening_result_sms path."""
    miner_id = _register_miner(client, phone="+263700000020")
    red_result = {**FAKE_RESULT, "tier": "RED"}

    with patch("routers.screening.classify", return_value=red_result), \
         patch.object(notifications, "send_screening_result_sms", return_value=True) as mock_sms:
        resp = client.post(
            "/api/screen",
            json={"miner_id": miner_id, "answers": _ten_answers(), "channel": "APP"},
        )

    assert resp.status_code == 200
    mock_sms.assert_not_called()


def test_screen_hard_red_flag_overrides_ai_tier_even_when_ai_says_green(client):
    """The model can never downgrade a RED — a red-flag answer forces RED
    even when the (mocked) AI result says GREEN."""
    miner_id = _register_miner(client, phone="+263700000012")

    green_from_model = {
        "tier": "GREEN",
        "confidence": 0.9,
        "contributing_factors": ["looked fine"],
        "explanation_english": "Low risk overall",
    }
    answers = _ten_answers()
    answers[0] = {"question_code": "BREATHLESSNESS", "answer_value": "severe", "answer_score": 5}

    with patch("routers.screening.classify", return_value=green_from_model):
        resp = client.post(
            "/api/screen",
            json={"miner_id": miner_id, "answers": answers, "channel": "APP"},
        )

    body = resp.json()
    assert body["tier"] == "RED"


def test_second_screening_with_worsened_symptom_escalates_tier(client):
    miner_id = _register_miner(client, phone="+263700000013")

    with patch("routers.screening.classify", return_value=FAKE_RESULT):
        first_answers = _ten_answers()
        first_answers[0] = {"question_code": "COUGH_DURATION", "answer_value": "no", "answer_score": 0}
        client.post(
            "/api/screen",
            json={"miner_id": miner_id, "answers": first_answers, "channel": "APP"},
        )

        second_answers = _ten_answers()
        second_answers[0] = {"question_code": "COUGH_DURATION", "answer_value": "severe", "answer_score": 5}
        second = client.post(
            "/api/screen",
            json={"miner_id": miner_id, "answers": second_answers, "channel": "APP"},
        ).json()

    # FAKE_RESULT's tier is YELLOW; worsened cough should escalate it to ORANGE.
    assert second["tier"] == "ORANGE"
    assert second["deterioration"]["changed"] is True
    assert second["deterioration"]["compared_to_screening_id"] is not None


def _seed_outreach_visit(site: str, scheduled_date: str) -> int:
    conn = database.get_connection()
    try:
        cur = conn.execute(
            """INSERT INTO outreach_visits
               (site, scheduled_date, expected_headcount, screened_count, health_workers, report_generated)
               VALUES (?, ?, 10, 0, '[]', 0)""",
            (site, scheduled_date),
        )
        conn.commit()
        return cur.lastrowid
    finally:
        conn.close()


def test_screen_explicit_outreach_visit_id_links_and_increments_count(client):
    miner_id = _register_miner(client, phone="+263700000014")
    visit_id = _seed_outreach_visit("Test Site", "2026-01-01")  # not date-matched — explicit wins anyway

    with patch("routers.screening.classify", return_value=FAKE_RESULT):
        client.post(
            "/api/screen",
            json={
                "miner_id": miner_id,
                "outreach_visit_id": visit_id,
                "answers": _ten_answers(),
                "channel": "APP",
            },
        )

    conn = database.get_connection()
    try:
        visit = conn.execute(
            "SELECT screened_count FROM outreach_visits WHERE id = ?", (visit_id,)
        ).fetchone()
        screening = conn.execute(
            "SELECT outreach_visit_id FROM screenings WHERE miner_id = ?", (miner_id,)
        ).fetchone()
    finally:
        conn.close()

    assert visit["screened_count"] == 1
    assert screening["outreach_visit_id"] == visit_id


def test_screen_implicit_app_channel_matches_active_visit_by_site(client):
    miner_id = _register_miner(client, phone="+263700000015")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    visit_id = _seed_outreach_visit("Test Site", today)  # same site as _register_miner's default

    with patch("routers.screening.classify", return_value=FAKE_RESULT):
        client.post(
            "/api/screen",
            json={"miner_id": miner_id, "answers": _ten_answers(), "channel": "APP"},
        )

    conn = database.get_connection()
    try:
        screening = conn.execute(
            "SELECT outreach_visit_id FROM screenings WHERE miner_id = ?", (miner_id,)
        ).fetchone()
    finally:
        conn.close()

    assert screening["outreach_visit_id"] == visit_id


def test_screen_ussd_channel_never_auto_links_even_with_matching_visit(client):
    miner_id = _register_miner(client, phone="+263700000016")
    today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    _seed_outreach_visit("Test Site", today)

    with patch("routers.screening.classify", return_value=FAKE_RESULT):
        client.post(
            "/api/screen",
            json={"miner_id": miner_id, "answers": _ten_answers(), "channel": "USSD"},
        )

    conn = database.get_connection()
    try:
        screening = conn.execute(
            "SELECT outreach_visit_id FROM screenings WHERE miner_id = ?", (miner_id,)
        ).fetchone()
    finally:
        conn.close()

    assert screening["outreach_visit_id"] is None


def test_screen_unknown_explicit_outreach_visit_id_degrades_to_none(client):
    miner_id = _register_miner(client, phone="+263700000017")

    with patch("routers.screening.classify", return_value=FAKE_RESULT):
        resp = client.post(
            "/api/screen",
            json={
                "miner_id": miner_id,
                "outreach_visit_id": 999999,
                "answers": _ten_answers(),
                "channel": "APP",
            },
        )

    assert resp.status_code == 200  # never fails the screening over a bad reference
    conn = database.get_connection()
    try:
        screening = conn.execute(
            "SELECT outreach_visit_id FROM screenings WHERE miner_id = ?", (miner_id,)
        ).fetchone()
    finally:
        conn.close()

    assert screening["outreach_visit_id"] is None


# ------------------------------------------------------------------
# The three tests that used to live here covered a failure mode that no
# longer exists. `POST /api/screen` called Gemini for the base tier, so the
# call could fail, return 502, and — the part that mattered — **delete the
# just-committed screening and its answers** so a mobile retry would not
# accumulate duplicate rows. That delete was a real fix for a real incident
# (23 August 2026: one miner accumulated eighteen rows during a Gemini
# flakiness window), but it broke §10.3's rule that a completed screening is
# never discarded.
#
# Item 1.9 removed the thing that could fail rather than keeping the
# compensation for it. `services/prototype_classifier.classify` touches no
# network and no database, so there is no 502 and nothing to clean up. The
# duplicate-row problem is solved properly on the v2 route by
# `client_session_uuid` idempotency, which returns the first session's
# stored result instead of re-classifying.
#
# What replaces them asserts the guarantee that is now true, because the
# absence of a test is not evidence of a property.
# ------------------------------------------------------------------


def test_a_screening_is_never_discarded(client):
    """§10.3, and the inversion of the deleted behaviour: the answers and the
    screening survive, because nothing on this path can fail after they are
    committed."""
    from db_models import Screening, ScreeningAnswer

    miner_id = _register_miner(client, phone="+263700000005")
    resp = client.post(
        "/api/screen", json={"miner_id": miner_id, "answers": _ten_answers()}
    )
    assert resp.status_code == 200

    db = database.get_fresh_session()
    try:
        assert db.query(Screening).filter_by(miner_id=miner_id).count() == 1
        assert db.query(ScreeningAnswer).count() == 10
    finally:
        db.close()


def test_the_router_no_longer_has_a_path_that_deletes_a_screening(client):
    """Read from the AST rather than by searching the text, because the
    source still *discusses* the delete in a comment explaining why it is
    gone — the same false positive the clinical-constant guard hit."""
    import ast
    import pathlib

    tree = ast.parse(
        (pathlib.Path(__file__).resolve().parents[1] / "routers" / "screening.py")
        .read_text(encoding="utf-8")
    )
    deletes = [
        node for node in ast.walk(tree)
        if isinstance(node, ast.Call)
        and isinstance(node.func, ast.Attribute)
        and node.func.attr == "delete"
    ]
    assert deletes == [], (
        "routers/screening.py calls .delete(); a completed screening is "
        "never discarded (ARCHITECTURE.md §10.3)"
    )


def test_the_tier_is_produced_without_any_patching(client):
    """The point of the whole change: no mock, no model, a real tier from the
    real rule. `_ten_answers()` scores 10, which is Level 2."""
    miner_id = _register_miner(client, phone="+263700000007")
    resp = client.post(
        "/api/screen", json={"miner_id": miner_id, "answers": _ten_answers()}
    )
    assert resp.status_code == 200
    body = resp.json()
    assert body["tier"] == "YELLOW", body
    assert body["confidence"] == 0.75


def test_a_red_flag_reaches_level_four_with_no_mock_in_sight(client):
    """The handset bug's server-side twin: severe breathlessness alone."""
    miner_id = _register_miner(client, phone="+263700000008")
    answers = _ten_answers()
    answers[0] = {
        "question_code": "BREATHLESSNESS",
        "answer_value": "severe",
        "answer_score": 5,
    }
    resp = client.post(
        "/api/screen", json={"miner_id": miner_id, "answers": answers, "channel": "APP"}
    )
    assert resp.json()["tier"] == "RED"
