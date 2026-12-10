"""SILICA-ASM v1: what it does, and the eight things nobody has confirmed.

`docs/IMPLEMENTATION_PLAN.md` item 1.4. Gabriel authored the ten questions
and the four tier profiles and supplied them on 10 December 2026; they are
transcribed into `clinical/instruments/SILICA-ASM-v1.yaml` and approved on
his relayed attestation, recorded as such in `approved_by`.

**This file exists because approval and consequence came apart.** He approved
the questions. Eight consequences of them were found *after* he wrote them,
by transcribing the specification and running it, so his approval cannot
cover them -- they were not yet known. Rather than leave that in prose
somebody might not read, each one is a test.

The one that matters most is
`test_four_answers_are_downgraded_relative_to_the_previous_rules`. Severe
breathlessness, chest pain, current TB treatment and a prior lung diagnosis
were Level 4 with a 48-hour urgent referral under the rules running before
this version; here they are Level 3 with fourteen days. **That is live.** The
test is the standing record that it was a decision and not an accident: if
Gabriel confirms it, this is the evidence it was deliberate; if he does not,
the failure message says what to change.

The behaviour assertions are transcription claims, not clinical ones -- "this
file says what that document said". The clinical claims live in
`clinical/instruments/SILICA-ASM-v1.fixtures.yaml`, which the regression
harness gates and which carries the same approval chain.
"""

import pathlib

import pytest
import yaml

from services import rules_engine
from services.rules_engine import Screening

INSTRUMENT = (
    pathlib.Path(__file__).resolve().parents[2]
    / "clinical" / "instruments" / "SILICA-ASM-v1.yaml"
)

LEVEL = {"GREEN": 1, "YELLOW": 2, "ORANGE": 3, "RED": 4}


@pytest.fixture(scope="module")
def doc():
    assert INSTRUMENT.exists(), f"{INSTRUMENT} is missing"
    return yaml.safe_load(INSTRUMENT.read_text(encoding="utf-8"))


def _all_negative(doc) -> dict:
    answers = {
        q["code"]: "no"
        for q in doc["questions"]
        if q["response_type"] == "single_select"
    }
    answers["DUST_EXPOSURE_MONTHS"] = "under_12"
    return answers


def _tier(doc, **overrides) -> str:
    answers = _all_negative(doc)
    answers.update(overrides)
    return rules_engine.classify(doc, Screening(answers=answers, channel="app"))[0].tier


# ------------------------------------------------- approval, and its limits

def test_the_version_is_approved_and_says_who_approved_it(doc):
    """An approved instrument with no name against it is the thing §11.4
    exists to prevent."""
    assert doc["status"] == "approved"
    assert doc.get("approved_by"), "approved with nobody named"
    assert doc.get("approved_at") == "2026-12-10"


def test_the_approval_chain_is_recorded_honestly(doc):
    """**The point of this test.** The approval reached the file relayed by
    the team leader rather than entered by Gabriel on the pull request, which
    is what §11.4 ordinarily asks for. `approved_by` has to say so.

    Recording "Gabriel" alone would read as his own signature and would be
    the one thing that must never be written here: a clinical approval that
    looks stronger in the record than it was in fact. If he later disputes
    what was recorded, the chain must be legible from the file alone.
    """
    who = doc["approved_by"]
    assert "Gabriel" in who, "the author must be named"
    assert "attestation" in who.lower(), (
        "approved_by must record that the approval was relayed rather than "
        "entered directly -- see the file header"
    )


def test_the_approved_version_is_the_one_a_screening_would_select(client):
    """`read_active()` filters on `status == "approved"`, so this is what
    `POST /api/v2/screenings` would classify against once the migration has
    run. Asserted against the real selector rather than the status field.

    The pytest database is SQLite and built from the models rather than from
    the migrations, so the instrument is loaded here through the same
    `instrument_store.load()` the migration calls -- which is the function
    whose rules matter: `status: example` refused, an approved version
    immutable.
    """
    import database
    from services import instrument_store

    db = next(client.app.dependency_overrides[database.get_db]())
    try:
        instrument_store.load(db, yaml.safe_load(INSTRUMENT.read_text(encoding="utf-8")))
        db.commit()

        active = instrument_store.read_active(db, "SILICA-ASM")
        assert active["version"] == 1
        assert active["status"] == "approved"
        assert len(active["questions"]) == 10
    finally:
        db.close()


def test_an_approved_version_cannot_be_rewritten(client):
    """§8.3: a change to an approved instrument is a new version, because
    every result stores the version that produced it. So if Gabriel reverses
    the downgrade, that is SILICA-ASM v2 and not an edit to this file."""
    import database
    from services import instrument_store

    db = next(client.app.dependency_overrides[database.get_db]())
    try:
        doc = yaml.safe_load(INSTRUMENT.read_text(encoding="utf-8"))
        instrument_store.load(db, doc)
        db.commit()

        with pytest.raises(Exception) as caught:
            instrument_store.load(db, doc)
        assert "immutable" in str(caught.value).lower()
    finally:
        db.close()


def test_every_citation_is_still_outstanding(doc):
    """`docs/CLINICAL.md` makes a citation mandatory per question and per
    threshold. None were supplied, and that must stay visible rather than
    being quietly filled in with something plausible."""
    missing = []
    for q in doc["questions"]:
        if "TODO-CLINICAL" not in (q.get("citation") or ""):
            missing.append(q["code"])
    assert missing == [], (
        f"{missing} now carry a citation that is not marked TODO-CLINICAL. If "
        "the Clinical Lead supplied real citations this test should be "
        "deleted in the same change; it must not be edited to pass."
    )


# ----------------------------------------- the transcription says what it said

@pytest.mark.parametrize("answer,expected", [
    # Tier 1 — baseline
    ({}, "GREEN"),
    # Tier 2 — unprotected cumulative exposure, or a mild isolated symptom
    ({"DUST_EXPOSURE_MONTHS": "over_12", "PPE_COMPLIANCE": "no"}, "YELLOW"),
    ({"SPUTUM_PRODUCTION": "yes"}, "YELLOW"),
    # Tier 3 — core chronic symptoms or prior pulmonary disease
    ({"PERSISTENT_COUGH": "yes"}, "ORANGE"),
    ({"EXERTIONAL_DYSPNOEA": "yes"}, "ORANGE"),
    ({"CHEST_PAIN_TIGHTNESS": "yes"}, "ORANGE"),
    ({"PAST_PULMONARY_HISTORY": "yes"}, "ORANGE"),
    # Tier 4 — the three supplied red flags
    ({"HAEMOPTYSIS": "yes"}, "RED"),
    ({"CONSTITUTIONAL_SYMPTOMS": "yes"}, "RED"),
    ({"PROGRESSIVE_FATIGUE": "yes"}, "RED"),
])
def test_the_supplied_tier_profiles(doc, answer, expected):
    assert _tier(doc, **answer) == expected


def test_over_a_year_of_exposure_with_ppe_is_not_escalated(doc):
    """The supplied Tier 2 profile requires long exposure **and** poor PPE
    compliance, not either alone."""
    assert _tier(doc, DUST_EXPOSURE_MONTHS="over_12", PPE_COMPLIANCE="yes") == "GREEN"


def test_a_red_flag_outranks_a_symptom(doc):
    """Safety rules run last and raise only."""
    assert _tier(doc, PERSISTENT_COUGH="yes", HAEMOPTYSIS="yes") == "RED"


# ------------------------------------------- the hole the engine found

def test_a_red_flag_alone_still_produces_a_tier(doc):
    """**The regression this test exists for.** Transcribed literally, the
    supplied Tier 1 profile excluded anyone with a red flag, and Tiers 2 and 3
    did not list the red-flag questions either — so a miner whose only finding
    was haemoptysis matched no tier rule and the engine raised
    `no tier rule matched for condition 'silicosis'`. Not a wrong tier: no
    tier at all. Tier 1 is now the unconditional baseline and every finding
    raises from it."""
    assert _tier(doc, HAEMOPTYSIS="yes") == "RED"
    assert _tier(doc, CONSTITUTIONAL_SYMPTOMS="yes") == "RED"
    assert _tier(doc, PROGRESSIVE_FATIGUE="yes") == "RED"


def test_an_unanswered_red_flag_question_does_not_read_as_a_negative(doc):
    """§12.2 item 10. Not in the supplied specification; added as an
    engineering rule with the tier flagged for confirmation."""
    assert _tier(doc, HAEMOPTYSIS="unknown") == "ORANGE"


# --------------------------------- the downgrade, measured rather than described

LIVE_RULES_TODAY = {
    # services/safety_overrides.py RED_FLAG_VALUES — a 48-hour urgent referral
    # under the rules in production today.
    "EXERTIONAL_DYSPNOEA": "severe breathlessness (getting dressed / resting)",
    "CHEST_PAIN_TIGHTNESS": "severe chest pain",
    "PAST_PULMONARY_HISTORY": "current TB treatment, or a prior lung diagnosis",
}


@pytest.mark.parametrize("code,description", sorted(LIVE_RULES_TODAY.items()))
def test_four_answers_are_downgraded_relative_to_the_previous_rules(doc, code, description):
    """**Read the failure message, not the assertion.** These answers were
    Level 4 under the previous rules and are Level 3 here, live. The test
    passes while that is true and documents it; it is not an endorsement.

    If the Clinical Lead decides these should stay at Level 4, this test
    fails and should be deleted in the same change that fixes the
    instrument. If he confirms the downgrade, it stays as the record that it
    was taken knowingly.
    """
    from services.safety_overrides import RED_FLAG_VALUES

    assert RED_FLAG_VALUES, "the live red-flag set has gone; this comparison is stale"

    tier_here = _tier(doc, **{code: "yes"})
    assert LEVEL[tier_here] == 3, (
        f"{code} ({description}) now produces {tier_here} in the draft. This "
        "test recorded a deliberate Level 4 -> Level 3 downgrade awaiting the "
        "Clinical Lead's confirmation; if that was resolved, delete this test."
    )


def test_haemoptysis_is_a_gap_the_live_rules_do_not_cover_at_all(doc):
    """The other direction, and the strongest argument for this draft:
    coughing up blood scores **nothing** under the instrument running today —
    there is no haemoptysis question in `backend/questions.py` at all."""
    from questions import SCREENING_QUESTIONS

    live_codes = {q["code"] for q in SCREENING_QUESTIONS}
    assert not {c for c in live_codes if "HAEMO" in c or "BLOOD" in c}, (
        "the live instrument now asks about haemoptysis; this comparison is stale"
    )
    assert _tier(doc, HAEMOPTYSIS="yes") == "RED"


# ----------------------------------------------- nothing patient-facing in here

def test_the_instrument_carries_message_codes_and_not_wording(doc):
    """§8.4 and the content store: patient-facing text is authored, reviewed
    and versioned in three languages, not written inline in a rules file. The
    supplied English lives in the review notes for the Clinical Lead to author
    against, which is not the same as shipping it."""
    for q in doc["questions"]:
        assert q.get("label_message_code"), f"{q['code']} has no label_message_code"
        for option in q.get("options") or []:
            assert option.get("label_message_code")
        for band in q.get("bands") or []:
            assert band.get("label_message_code")


def test_no_shortcode_and_no_hardcoded_facility_reached_the_instrument(doc):
    """Two things in the supplied prose that cannot ship: `*365#`, when no
    shortcode has been allocated (`docs/CHANNELS.md`), and a hardcoded
    "Kwekwe General Hospital", which facility matching replaced in August."""
    raw = INSTRUMENT.read_text(encoding="utf-8")
    assert "*365#" not in raw, "a shortcode that does not exist is in the instrument"
    assert "Kwekwe General" not in raw, (
        "a hardcoded facility is in the instrument; referral routing is "
        "services/facility_matching.py's job"
    )


def test_the_review_notes_exist_beside_it(doc):
    """The instrument on its own is not reviewable: the conflicts, the
    downgrade table and the list of what is still outstanding are what make
    it actionable."""
    notes = INSTRUMENT.with_name("SILICA-ASM-v1.REVIEW-NOTES.md")
    assert notes.exists()
    body = notes.read_text(encoding="utf-8")
    for required in ("downgrade", "TODO-CLINICAL", "Shona", "Ndebele", "citation"):
        assert required in body, f"the review notes no longer mention {required}"
