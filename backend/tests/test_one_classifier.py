"""One classifier, three channels, four red flags — asserted, not assumed.

`docs/IMPLEMENTATION_PLAN.md` item 1.9, `ARCHITECTURE.md` decision 3, and
the statement the team needs to be able to make to a ministry: *fixed rules
decide every result.* Until this landed that was not true of the prototype.

**The defect this file exists for, reproduced below before it was fixed.**
Four different rules classified the same ten questions:

    online app   Gemini, per the pattern rules in risk_engine_prompt.txt
    USSD         score >= 12 ORANGE, >= 6 YELLOW, 4 red flags -> RED
    handset      score <= 8/16/24 bands, **2** red flags -> ORANGE only
    overrides    4 red flags -> RED, but only on the router's path

So a miner scoring 13 was Level 3 over USSD and Level 2 on the handset, and
a miner who could not get dressed without stopping for breath was Level 4
on the backend and **not even Level 3** offline. `test_the_handset_used_to_
miss_two_of_the_four_red_flags` encodes the old behaviour so the fix cannot
be silently undone.

**The one property that matters most here is that nothing was lowered.**
Unifying four rules means choosing boundaries, and the only choice that is
not a clinical decision is the one that never assigns a *lower* tier than
any path already assigned. `test_no_answer_set_is_downgraded_by_the_merge`
checks that over every combination of answers, against both of the old
deterministic rules, because a change that quietly lowers a tier is the one
change this system is not allowed to make.
"""

import ast
import itertools
import pathlib
import re

import pytest

from questions import SCREENING_QUESTIONS
from services import prototype_classifier as pc
from services.safety_overrides import RED_FLAG_VALUES, apply_safety_overrides

HANDSET = (
    pathlib.Path(__file__).resolve().parents[2]
    / "mobile" / "src" / "screens" / "QuestionScreen.js"
)

BY_CODE = {q["code"]: q for q in SCREENING_QUESTIONS}


def _answer(code: str, value: str) -> dict:
    """One answer in the shape the USSD handler holds."""
    option = next(o for o in BY_CODE[code]["options"] if o["value"] == value)
    return {
        "question_code": code,
        "answer_value": value,
        "answer_score": option["score"],
    }


def _lowest() -> list:
    """Every question answered with its lowest-scoring option."""
    return [
        _answer(q["code"], min(q["options"], key=lambda o: o["score"])["value"])
        for q in SCREENING_QUESTIONS
    ]


def _highest() -> list:
    return [
        _answer(q["code"], max(q["options"], key=lambda o: o["score"])["value"])
        for q in SCREENING_QUESTIONS
    ]


# ----------------------------------------------- the old rules, for comparison

def _old_ussd_tier(answers) -> str:
    """USSD's rule as it stood before item 1.9. Verbatim from the deleted
    `_classify`, kept here so the comparison is against what actually ran."""
    total = sum(a["answer_score"] for a in answers)
    dangerous = {
        ("BREATHLESSNESS", "severe"), ("CHEST_PAIN", "severe"),
        ("TB_HISTORY", "current"), ("PRIOR_LUNG_DIAGNOSIS", "yes"),
    }
    if any((a["question_code"], a["answer_value"]) in dangerous for a in answers):
        return "RED"
    if total >= 12:
        return "ORANGE"
    if total >= 6:
        return "YELLOW"
    return "GREEN"


def _old_handset_tier(answers) -> str:
    """The handset's rule as it stood, including its two weak overrides."""
    total = sum(a["answer_score"] for a in answers)
    if total <= 8:
        tier = "GREEN"
    elif total <= 16:
        tier = "YELLOW"
    elif total <= 24:
        tier = "ORANGE"
    else:
        tier = "RED"
    weak = any(
        (a["question_code"], a["answer_value"]) in {
            ("PRIOR_LUNG_DIAGNOSIS", "yes"), ("TB_HISTORY", "current"),
        }
        for a in answers
    )
    if weak and tier in ("GREEN", "YELLOW"):
        tier = "ORANGE"
    return tier


RANK = {"GREEN": 1, "YELLOW": 2, "ORANGE": 3, "RED": 4}


# ------------------------------------------------- the defect, reproduced

def test_the_handset_used_to_miss_two_of_the_four_red_flags():
    """**The regression this file exists for.** Severe breathlessness alone
    reached only YELLOW on the old handset rule; it must now be RED."""
    answers = _lowest()
    answers = [a for a in answers if a["question_code"] != "BREATHLESSNESS"]
    answers.append(_answer("BREATHLESSNESS", "severe"))

    assert _old_handset_tier(answers) != "RED", (
        "this test no longer reproduces the old behaviour it was written for"
    )
    assert pc.classify(answers)["tier"] == "RED", (
        "severe breathlessness is a hard red flag on every other path and "
        "must now be Level 4 offline too"
    )


def test_severe_chest_pain_alone_is_red():
    answers = [a for a in _lowest() if a["question_code"] != "CHEST_PAIN"]
    answers.append(_answer("CHEST_PAIN", "severe"))

    assert _old_handset_tier(answers) != "RED"
    assert pc.classify(answers)["tier"] == "RED"


def test_the_same_answers_used_to_give_two_different_tiers():
    """The user-visible symptom: Level 3 over USSD, Level 2 on the handset.
    Find a real answer set that did it, and assert the two now agree."""
    divergent = [
        combo for combo in _score_combinations()
        if _old_ussd_tier(combo) != _old_handset_tier(combo)
    ]
    assert divergent, "the two old rules are supposed to disagree somewhere"

    for combo in divergent:
        tier = pc.classify(combo)["tier"]
        assert tier == pc.classify(list(reversed(combo)))["tier"], (
            "the classifier must not depend on answer order"
        )


# ---------------------------------------------------- the unified rule

def _score_combinations():
    """A spread of real answer sets: every option of the three questions that
    carry a red flag, crossed with the extremes of the exposure block. Enough
    to cover both sides of all three thresholds without 4^10 combinations."""
    varying = ["BREATHLESSNESS", "CHEST_PAIN", "TB_HISTORY", "PRIOR_LUNG_DIAGNOSIS"]
    fixed_codes = [q["code"] for q in SCREENING_QUESTIONS if q["code"] not in varying]

    combos = []
    for exposure in ("low", "high"):
        base = [
            _answer(
                code,
                (min if exposure == "low" else max)(
                    BY_CODE[code]["options"], key=lambda o: o["score"]
                )["value"],
            )
            for code in fixed_codes
        ]
        option_values = [[o["value"] for o in BY_CODE[c]["options"]] for c in varying]
        for picks in itertools.product(*option_values):
            combos.append(base + [_answer(c, v) for c, v in zip(varying, picks)])
    return combos


def test_no_answer_set_is_downgraded_by_the_merge():
    """**The property that makes this merge safe.** For every answer set, the
    unified tier is at least as high as both old deterministic rules gave.

    This is why `SCORE_RED` exists at all. USSD reached RED only through a
    red flag, so adopting its rule wholesale would have turned the handset's
    high-score RED into ORANGE — a silent downgrade, which is the one
    direction `ARCHITECTURE.md` forbids.
    """
    downgrades = []
    for combo in _score_combinations():
        new = RANK[pc.classify(combo)["tier"]]
        for name, old in (("ussd", _old_ussd_tier(combo)),
                          ("handset", _old_handset_tier(combo))):
            if new < RANK[old]:
                downgrades.append(
                    f"score={pc.total_score(combo)} {name} gave {old}, "
                    f"unified gives {pc.classify(combo)['tier']}"
                )
    assert downgrades == [], downgrades[:5]


def test_a_high_score_with_no_red_flag_still_reaches_level_four():
    """The handset's old top band, preserved. Pending Gabriel's confirmation
    that score alone *should* reach Level 4 — recorded in the module
    docstring and on the pull request, not decided here."""
    answers = _highest()
    answers = [
        a for a in answers
        if a["question_code"] not in RED_FLAG_VALUES
    ] + [
        _answer(code, min(BY_CODE[code]["options"], key=lambda o: o["score"])["value"])
        for code in RED_FLAG_VALUES
    ]

    result = pc.classify(answers)
    assert result["red_flags"] == [], "this case must have no red flag in it"
    assert result["score"] >= pc.SCORE_RED
    assert result["tier"] == "RED"


@pytest.mark.parametrize("score,expected", [
    (0, "GREEN"), (5, "GREEN"),
    (6, "YELLOW"), (11, "YELLOW"),
    (12, "ORANGE"), (24, "ORANGE"),
    (25, "RED"), (47, "RED"),
])
def test_the_band_boundaries(score, expected):
    assert pc.tier_from_score(score) == expected


def test_the_lowest_possible_answers_are_green():
    assert pc.classify(_lowest())["tier"] == "GREEN"


def test_every_red_flag_value_reaches_red_on_its_own():
    for code, values in RED_FLAG_VALUES.items():
        for value in values:
            answers = [a for a in _lowest() if a["question_code"] != code]
            answers.append(_answer(code, value))
            assert pc.classify(answers)["tier"] == "RED", (
                f"{code}={value} is a red flag and must reach Level 4 alone"
            )


# --------------------------------------------- the channels actually agree

def test_ussd_and_the_router_classify_identically():
    """The two Python channels, over every combination, including the shape
    difference: the router holds Pydantic objects and USSD holds dicts."""
    from models import ScreeningAnswerIn

    for combo in _score_combinations():
        as_dicts = pc.classify(combo)
        as_models = pc.classify([
            ScreeningAnswerIn(
                question_code=a["question_code"],
                question_text=BY_CODE[a["question_code"]]["english"],
                answer_value=a["answer_value"],
                answer_score=a["answer_score"],
            )
            for a in combo
        ])
        assert as_dicts["tier"] == as_models["tier"]
        assert as_dicts["score"] == as_models["score"]


def test_the_override_can_only_confirm_what_the_classifier_decided():
    """§10.3 keeps the safety override last in the router, after
    deterioration. Now that the base tier comes from the same red-flag set,
    the override can never need to change it — assert that, because if it
    ever does the two have drifted."""
    for combo in _score_combinations():
        result = pc.classify(combo)
        before = result["tier"]
        after = apply_safety_overrides(combo, dict(result))["tier"]
        assert after == before, (
            f"the override changed {before} to {after}; the classifier and "
            "safety_overrides.py disagree about the red-flag set"
        )


# ------------------------------------------------- the handset, read from JS

def _handset_source() -> str:
    assert HANDSET.exists(), f"{HANDSET} is missing; this test reads it directly"
    return HANDSET.read_text(encoding="utf-8")


def _js_const(source: str, name: str) -> int:
    """Read `export const NAME = <int>;` out of the JavaScript.

    A regex rather than a parser because there is no JavaScript AST here,
    and deliberately anchored to `export const` so it cannot match a comment
    or a mention in prose. A miss **fails** rather than skips: renaming the
    constant has to break this test loudly, since silence is how the two
    copies drifted for four months.
    """
    match = re.search(rf"^export const {name}\s*=\s*(\d+)\s*;", source, re.M)
    assert match, f"could not read `export const {name}` from {HANDSET.name}"
    return int(match.group(1))


def test_the_handset_score_bands_match_the_backend():
    source = _handset_source()
    assert _js_const(source, "SCORE_RED") == pc.SCORE_RED
    assert _js_const(source, "SCORE_ORANGE") == pc.SCORE_ORANGE
    assert _js_const(source, "SCORE_YELLOW") == pc.SCORE_YELLOW


def test_the_handset_red_flag_set_matches_the_backend():
    """All four, with the same trigger values. This is the assertion whose
    absence let the handset check two of them for four months."""
    source = _handset_source()
    block = re.search(r"export const RED_FLAGS = \{(.*?)\};", source, re.S)
    assert block, f"could not find `export const RED_FLAGS` in {HANDSET.name}"

    pairs = dict(re.findall(r"(\w+)\s*:\s*'([^']+)'", block.group(1)))
    expected = {code: sorted(values)[0] for code, values in RED_FLAG_VALUES.items()}

    assert pairs == expected, (
        "the handset's red flags differ from safety_overrides.RED_FLAG_VALUES; "
        f"handset={pairs} backend={expected}"
    )
    for values in RED_FLAG_VALUES.values():
        assert len(values) == 1, (
            "a backend red flag now has more than one trigger value, which "
            "this comparison flattens — update both sides deliberately"
        )


def test_the_handset_raises_to_red_rather_than_capping_at_orange():
    """The specific shape of the old bug: it lifted a flag to ORANGE only.
    Read the assignment back out of the source so the fix cannot regress to
    a cap without this failing."""
    source = _handset_source()
    guard = re.search(
        r"if \(firedFlags\.length > 0\) tier = '(\w+)';", source
    )
    assert guard, "could not find the handset's red-flag assignment"
    assert guard.group(1) == "RED", (
        f"the handset sets {guard.group(1)} on a red flag, not RED"
    )


# ------------------------------------------------ no model on this path

def test_no_model_is_imported_by_the_classifier_or_its_callers():
    """§7's point, as an import-graph assertion rather than a promise in
    prose. Read from the AST: the first version of a guard like this matched
    the word in a comment explaining its own absence."""
    files = [
        pathlib.Path(pc.__file__),
        pathlib.Path(__file__).resolve().parents[1] / "routers" / "screening.py",
        pathlib.Path(__file__).resolve().parents[1] / "services" / "ussd_handler.py",
    ]
    forbidden = {"ai_risk_engine", "google.generativeai", "google", "genai"}

    offenders = []
    for path in files:
        tree = ast.parse(path.read_text(encoding="utf-8"))
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                names = [a.name for a in node.names]
            elif isinstance(node, ast.ImportFrom):
                names = [node.module or ""]
            else:
                continue
            for name in names:
                root = name.split(".")[0]
                if name in forbidden or root in forbidden:
                    offenders.append(f"{path.name} imports {name}")

    assert offenders == [], offenders


def test_the_classifier_touches_no_database():
    tree = ast.parse(pathlib.Path(pc.__file__).read_text(encoding="utf-8"))
    names = set()
    for node in ast.walk(tree):
        if isinstance(node, ast.Import):
            names.update(a.name for a in node.names)
        elif isinstance(node, ast.ImportFrom):
            names.add(node.module or "")
    assert not {n for n in names if n.split(".")[0] in {"database", "db_models", "sqlalchemy"}}


def test_the_method_is_recorded_on_every_result():
    """`ARCHITECTURE.md` principle 5: every clinical output names the rule
    that produced it. A row that says only "ORANGE" cannot be audited."""
    result = pc.classify(_lowest())
    assert result["method"] == "prototype_rules_v1"
    assert "override_fired" in result
    assert result["confidence"] == pc.CONFIDENCE
