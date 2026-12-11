"""SILICA-ASM v1.1: the transcription assertions for version two.

Item 1.4's follow-up. Built to the Clinical Lead's specification of
10 December 2026 and held as `clinical/proposed/SILICA-ASM-v1.1.yaml` with
`status: draft`, so `instrument_store.read_active()` keeps selecting v1 and
this version classifies nobody until it is approved.

**Why the profiles are not a `*.fixtures.yaml` file.** The regression harness
and `scripts/validate_fixtures.py` both require any fixtures file to carry
`approved_by` -- "an expected tier is a clinical assertion" -- and this
version has no approval yet. Rather than relax that gate for a draft, the
profiles live in `backend/tests/fixtures/silica_asm_v1_1_profiles.yaml` under
a name the validators do not claim, and this module runs them. The gates are
untouched; `scripts/approve_instrument.py` moves both files under them, with
the Clinical Lead's name attached, in one command.

So the split is the same one that holds everywhere else in this repository:
**Approved on 11 December 2026** and moved to
`clinical/instruments/SILICA-ASM-v1.1.yaml` by
`scripts/approve_instrument.py`, which also placed the profiles beside it as
`SILICA-ASM-v1.1.fixtures.yaml`. `instrument_store.read_active()` now selects
it, because it is the highest approved version.

**What moved out of this file.** The per-profile tier assertions are gone
from here: `tests/test_instrument_regression.py` runs the same 27 profiles
through the same cascade from the fixtures file, which is the gate that is
supposed to own them. Keeping a second copy would mean two places to update
and one of them going stale. `test_every_approved_version_is_actually_
regressed` in that file asserts the coverage really did transfer rather than
quietly disappear -- which matters, because a mispairing bug in that harness
had been silently regressing version one's profiles twice and version 1.1's
not at all.

**What stays here.** The transcription assertions that are specific to this
version and that a generic harness cannot express: the four restorations to
Level 4, the 48-hour and 14-day windows, exactly six tracked answers, no tier
rule reading a score, deterioration raising by exactly one level and never
lowering, every citation still marked as pending clinical confirmation, and
no patient-facing wording in the instrument.
"""

import pathlib

import pytest
import yaml

from services import instrument_store, rules_engine
from services.rules_engine import IncompleteScreeningError, Screening

CLINICAL = pathlib.Path(__file__).resolve().parents[2] / "clinical" / "instruments"
INSTRUMENT = CLINICAL / "SILICA-ASM-v1.1.yaml"
PROFILES = CLINICAL / "SILICA-ASM-v1.1.fixtures.yaml"

LEVEL = {"GREEN": 1, "YELLOW": 2, "ORANGE": 3, "RED": 4}


def _load(path: pathlib.Path) -> dict:
    assert path.exists(), f"{path} is missing"
    return yaml.safe_load(path.read_text(encoding="utf-8"))


@pytest.fixture(scope="module")
def doc():
    return _load(INSTRUMENT)


@pytest.fixture(scope="module")
def profiles():
    return _load(PROFILES)


def _classify(doc: dict, profile: dict):
    return rules_engine.classify(
        doc,
        Screening(
            answers=profile["answers"],
            channel=profile.get("channel", "app"),
            previous_answers=profile.get("previous_answers"),
        ),
    )


# ---------------------------------------------------- it classifies nobody yet

def test_it_is_approved_and_the_approval_says_how_it_was_obtained(doc):
    """Approved 11 December 2026. The provenance is asserted, not just the
    status: the Clinical Lead approved this by signed summary and verbally to
    the team lead, who recorded it, and `approved_by` has to say so. A bare
    name here would be a claim nobody could check."""
    assert doc["status"] == "approved"
    approver = doc.get("approved_by") or ""
    assert "Gabriel Musemani" in approver
    assert "not entered by Gabriel directly" in approver, (
        "the approval record must state that the Clinical Lead did not enter "
        "it himself, because he did not"
    )
    assert doc.get("approved_at")


def test_it_is_a_new_version_rather_than_an_edit_to_v1(doc):
    """§8.3: an approved version is immutable, so a clinical change is a new
    version. v1 is approved, therefore v1.1 is `version: 2` and `supersedes: 1`
    -- not a rewrite of the file that is live."""
    assert doc["version"] == 2
    assert doc["supersedes"] == 1
    live = _load(CLINICAL / "SILICA-ASM-v1.yaml")
    assert live["version"] == 1 and live["status"] == "approved"


def test_version_two_is_what_the_selector_now_serves(client):
    """The real selector, run. With both versions approved, the highest wins
    -- which is what makes v1.1 live and is the only thing that does."""
    import database

    db = next(client.app.dependency_overrides[database.get_db]())
    try:
        # Both versions in one database, which is production's state after
        # migration 0013.
        live = _load(CLINICAL / "SILICA-ASM-v1.yaml")
        instrument_store.load(db, live)
        instrument_store.load(db, _load(INSTRUMENT))
        db.commit()

        active = instrument_store.read_active(db, "SILICA-ASM")
        assert active["version"] == 2, (
            "v1.1 is approved and is the higher version, so it must be the "
            "one a screening is stamped with"
        )
        assert active["status"] == "approved"
    finally:
        db.close()


def test_it_is_inside_the_gated_directory_with_its_fixtures_beside_it():
    """The four gates on `clinical/instruments/` now apply to it in full, and
    its fixtures sit beside it under the name the regression harness derives
    -- not version one's, which is the bug that made this assertion worth
    writing down."""
    assert INSTRUMENT.parent.name == "instruments"
    assert INSTRUMENT.exists()
    assert PROFILES.exists()
    assert PROFILES.name == "SILICA-ASM-v1.1.fixtures.yaml"
    assert not (CLINICAL.parent / "proposed" / "SILICA-ASM-v1.1.yaml").exists(), (
        "the draft must not linger in clinical/proposed/ after approval, or "
        "two files claim to be version two"
    )


# ------------------------------------------------------- the whole profile set

def test_the_profiles_name_this_instrument(profiles, doc):
    assert profiles["instrument"] == doc["code"]
    assert profiles["version"] == doc["version"]
    assert profiles["status"] == doc["status"] == "approved", (
        "the profiles and the instrument must carry the same status, so they "
        "are approved together or not at all"
    )


def test_there_are_enough_profiles_to_be_a_regression(profiles):
    """The specification asked for the three demo miners plus at least ten
    more. A thin set that happens to pass is the failure mode here."""
    assert len(profiles["profiles"]) >= 13
    names = [p["name"] for p in profiles["profiles"]]
    for miner in ("demo-miner-1", "demo-miner-2", "demo-miner-3"):
        assert any(miner in n for n in names), f"{miner} has no profile"


# The per-profile tier assertions used to live here. They are now in
# tests/test_instrument_regression.py, which reads the same profiles from
# SILICA-ASM-v1.1.fixtures.yaml and runs them through the same cascade. One
# copy, in the gate that owns it.


# ------------------------------- the four restorations, checked against v1

RESTORED = {
    "BREATHLESSNESS": "rest_or_dressing",
    "CHEST_PAIN": "severe",
    "PAST_LUNG_HISTORY": "tb_current",
}
ALSO_RESTORED = {"PAST_LUNG_HISTORY": "other_chronic"}


def _baseline(doc) -> dict:
    out = {}
    for q in doc["questions"]:
        first = q["options"][0]["value"]
        out[q["code"]] = first
    return out


@pytest.mark.parametrize("code,value", sorted(RESTORED.items()) + sorted(ALSO_RESTORED.items()))
def test_the_four_v1_downgrades_are_restored_to_level_four(doc, code, value):
    """**The headline clinical change.** These four were Level 4 with a
    48-hour referral before v1, Level 3 in v1, and are Level 4 again here.

    The specification's four and `SILICA-ASM-v1.REVIEW-NOTES.md`'s four were
    checked against each other and match one-for-one; this test is the
    standing proof for the pair.
    """
    answers = _baseline(doc)
    answers[code] = value
    results = _classify(doc, {"answers": answers})
    assert results[0].tier == "RED", f"{code}={value} must be Level 4"


def test_the_level_four_window_is_forty_eight_hours(doc):
    """v1 recorded 24 because its prose said "24 to 48 hours"; this
    specification says 48 plainly."""
    red = next(i for i in doc["intervals"] if i["tier"] == "RED")
    assert red["referral_window_hours"] == 48


def test_level_three_is_a_fourteen_day_window(doc):
    orange = next(i for i in doc["intervals"] if i["tier"] == "ORANGE")
    assert orange["referral_window_hours"] == 336


# ------------------------------------------------- deterioration is actually on

TRACKED = {"COUGH", "SPUTUM", "BREATHLESSNESS", "CHEST_PAIN", "FATIGUE", "HAEMOPTYSIS"}


def test_exactly_the_six_specified_answers_are_tracked(doc):
    tracked = {q["code"] for q in doc["questions"] if q.get("tracked_for_trajectory")}
    assert tracked == TRACKED


def test_every_tracked_question_carries_scores(doc):
    """**The reason deterioration was dead in v1.** `_deterioration` compares
    by score and skips a question with none, so a scoreless instrument turns
    the longitudinal module off entirely. These scores are ordinal ranks of
    the grades the specification lists in order -- not clinical weights."""
    for q in doc["questions"]:
        if q["code"] in TRACKED:
            assert q.get("scores"), f"{q['code']} is tracked but has no scores"


def test_no_tier_rule_reads_a_score(doc):
    """The scores exist only so "worse than last time" is computable. If a
    tier rule started reading one, the ordinal ranks would silently become
    clinical weights -- which nobody has supplied."""
    import json

    for rule in doc["tier_rules"] + doc["safety_rules"]:
        assert '"score"' not in json.dumps(rule["predicate"]), rule["code"] if "code" in rule else rule["tier"]


def test_deterioration_raises_by_exactly_one_level(doc):
    answers = _baseline(doc)
    answers["COUGH"] = "under_3w"          # Level 2 on its own
    previous = _baseline(doc)
    plain = _classify(doc, {"answers": answers})[0]
    worse = _classify(doc, {"answers": answers, "previous_answers": previous})[0]
    assert LEVEL[worse.tier] == LEVEL[plain.tier] + 1


def test_deterioration_cannot_lower_a_level(doc):
    """An improvement is not an escalation, and must never be a de-escalation
    either -- nothing in this system lowers a tier."""
    answers = _baseline(doc)
    previous = _baseline(doc)
    previous["COUGH"] = "3w_or_more"
    improved = _classify(doc, {"answers": answers, "previous_answers": previous})[0]
    assert improved.tier == "GREEN"
    assert not (improved.deterioration and improved.deterioration.changed)


# --------------------------------------------------- citations and provenance

CITATION_SOURCES = (
    "WHO consolidated guidelines on TB screening 2021",
    "Modified Medical Research Council",
    "Moyo et al. 2021 and 2022",
    "Knight et al. 2020",
    "Howlett et al. 2023",
)


def test_every_citation_is_marked_as_a_draft(doc):
    """The five sources were supplied as a list, not mapped question by
    question, so the mapping is the transcriber's. Every field says so."""
    for q in doc["questions"]:
        assert "draft, pending clinical confirmation" in q["citation"], q["code"]
    for rule in doc["safety_rules"] + doc["tier_rules"]:
        if rule.get("code") == "unknown_red_flag_escalates":
            # Deliberately not a draft clinical citation: this rule is
            # §12.2 item 10, an engineering requirement that an unanswered
            # red flag must not read as a negative. Its citation says so and
            # asks the Clinical Lead to confirm the level rather than the
            # source. Exempted by name so the exemption is visible.
            assert "not a clinical threshold" in rule["citation"]
            continue
        assert "draft, pending clinical confirmation" in rule["citation"], rule.get("code") or rule["tier"]


def test_the_five_supplied_sources_all_appear(doc):
    blob = yaml.safe_dump(doc)
    missing = [s for s in CITATION_SOURCES if s not in blob]
    assert missing == [], f"supplied citations not used: {missing}"


def test_no_patient_facing_wording_is_in_the_instrument(doc):
    for q in doc["questions"]:
        assert q.get("label_message_code")
        for option in q.get("options") or []:
            assert option.get("label_message_code")
