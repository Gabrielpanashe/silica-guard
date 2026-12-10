"""The one classifier the prototype channels share.

`docs/IMPLEMENTATION_PLAN.md` item 1.9, §7's steps 3 and 4, and
`ARCHITECTURE.md` decision 3 — the classification decision.

**What this replaces.** Until now the prototype ran *four* different
classification rules over the same ten questions in `questions.py`:

  1. `routers/screening.py` asked **Gemini** for the base tier, using the
     pattern rules written in `prompts/risk_engine_prompt.txt`.
  2. `services/ussd_handler.py` scored and thresholded at `>= 12` ORANGE,
     `>= 6` YELLOW, with four red flags forcing RED.
  3. `mobile/src/screens/QuestionScreen.js` scored and thresholded at
     `<= 8` GREEN, `<= 16` YELLOW, `<= 24` ORANGE, else RED — and checked
     only **two** of the four red flags, lifting them to ORANGE rather
     than RED.
  4. `services/safety_overrides.py` enforced all four flags → RED, but
     only on the path that went through the router.

So the same miner could be told Level 3 over USSD and Level 2 on the
handset, and on the online app no fixed rule decided the tier at all. That
makes "deterministic rules decide every result" false as a statement about
the prototype, which is the reason this module exists now rather than when
instrument version one lands.

**Where the numbers come from.** Nothing here is newly invented. The red
flags are the set stated identically in `safety_overrides.py`, in the USSD
triggers and in the prompt's own safety rule, and recorded in
`docs/CLINICAL.md` ("Overrides forcing RED, in code"). The score bands are
the **safe envelope** of the two deterministic rules that already ship:
each band is set so that no set of answers receives a *lower* tier than it
would have received on any current path.

    ORANGE at >= 12   USSD's threshold, the earlier of the two
    YELLOW at >= 6    USSD's threshold, the earlier of the two
    RED   at >= 25    the handset's top band, kept so that a very high
                      score with no red flag is not quietly downgraded

That last line is the whole reason this is an envelope and not simply
"adopt the USSD rule". USSD reaches RED only through a red flag, so a
miner scoring 30 with no flag is ORANGE there — while the handset called
that RED. Taking USSD's rule wholesale would have *lowered* a tier for
those answers, and a change that lowers a tier is the one change this
system is not allowed to make quietly (`ARCHITECTURE.md`, principle 1 and
the override rule).

**This is still draft clinical content and is marked as such.**
`docs/CLINICAL.md` records the deployed ten questions as "Draft, never
signed off". Unifying four rules into one does not sign them off; it means
there is now a single place for the Clinical Lead to correct, and one
correction reaches every channel. Three questions are his, and are listed
in the pull request rather than decided here:

  - whether 6 / 12 / 25 are the right boundaries at all;
  - whether a high score with no red flag should reach Level 4, which is
    what `SCORE_RED` asserts and what only the handset did before;
  - whether the three pattern conditions in the retired prompt — long
    exposure with any symptom, past TB with any breathlessness, severe
    cough with over five years — should become explicit rules. The real
    engine's predicate grammar (`services/rules_engine.py`) expresses
    them directly, so they belong in instrument version one rather than
    being hand-coded here.

**This module is temporary by design.** It classifies the hardcoded
`questions.py` set, which instrument version one (item 1.4) replaces. When
the v1 routes move onto the versioned instrument through the adapter, this
module is deleted — not extended. It carries no database access and no
model call, and a test asserts the second of those.
"""

from __future__ import annotations

from typing import Iterable, List

from services.safety_overrides import RED_FLAG_VALUES, triggered_red_flags

#: Score at or above which the tier is RED on score alone, with no red flag
#: present. The handset's old top band, preserved so that unifying the rules
#: never lowers a tier. **Pending clinical confirmation** — see the module
#: docstring.
SCORE_RED = 25

#: Score at or above which the tier is ORANGE. USSD's threshold.
SCORE_ORANGE = 12

#: Score at or above which the tier is YELLOW. USSD's threshold.
SCORE_YELLOW = 6

#: Recorded on every result so a row can say which rule produced it, and so
#: the day instrument version one lands the two are distinguishable in the
#: data rather than only in the git history.
METHOD = "prototype_rules_v1"

#: Fixed, and deliberately not 1.0. The tier is now fully determined by the
#: answers, so there is no probability to report — but a value of 1.0 would
#: read as "this result is certain", which is a claim about the instrument's
#: accuracy and not one anybody has earned yet (`docs/VALIDATION.md`: no
#: sensitivity, no specificity, no validation of any kind). 0.75 is the
#: value the USSD path already recorded for rule-based results.
CONFIDENCE = 0.75

__all__ = [
    "SCORE_RED",
    "SCORE_ORANGE",
    "SCORE_YELLOW",
    "METHOD",
    "CONFIDENCE",
    "RED_FLAG_VALUES",
    "total_score",
    "tier_from_score",
    "classify",
]


def total_score(answers: Iterable) -> int:
    """Sum of the option scores the miner's answers carry.

    Accepts the Pydantic `ScreeningAnswerIn` the router holds and the plain
    dictionaries the USSD handler holds, because the two channels never
    agreed on a shape and converting one of them is a larger change than
    this one needs to be.
    """
    total = 0
    for answer in answers:
        score = (
            answer.get("answer_score")
            if isinstance(answer, dict)
            else getattr(answer, "answer_score", None)
        )
        total += int(score or 0)
    return total


def tier_from_score(score: int) -> str:
    """The score band alone, before any red flag is considered.

    Separate from `classify` so that the band and the override can be tested
    independently, and so the ordering in §10.3 — score, then tier rule,
    then deterioration, then overrides **last** — is visible in the code
    rather than implied by it.
    """
    if score >= SCORE_RED:
        return "RED"
    if score >= SCORE_ORANGE:
        return "ORANGE"
    if score >= SCORE_YELLOW:
        return "YELLOW"
    return "GREEN"


def _factors(answers: Iterable, flags: List[str], score: int) -> List[str]:
    """Plain-English reasons, assembled from the answers themselves.

    Read by hospital staff and on the coordinator dashboard, never sent to a
    miner — `prompts/risk_engine_prompt.txt` said as much about the field
    this replaces. Assembled from the answers rather than written by a model
    because `ARCHITECTURE.md` principle 5 requires every clinical output to
    be traceable to a rule, and a sentence a model wrote is traceable to
    nothing.
    """
    factors: List[str] = []
    for flag in flags:
        factors.append(f"Red-flag answer to {flag} — Level 4 regardless of score")
    if not flags and score >= SCORE_RED:
        factors.append(f"Cumulative score {score} at or above the Level 4 threshold")
    elif score >= SCORE_ORANGE:
        factors.append(f"Cumulative score {score} at or above the Level 3 threshold")
    elif score >= SCORE_YELLOW:
        factors.append(f"Cumulative score {score} at or above the Level 2 threshold")
    else:
        factors.append(f"Cumulative score {score}, below the Level 2 threshold")
    return factors


def classify(answers: Iterable) -> dict:
    """Score the answers and return the tier with its provenance.

    Deterministic, pure, and the same for every channel: the router, the
    USSD handler and — mirrored in JavaScript and asserted by a test — the
    handset offline. No database access and no model call.

    Red flags are applied here as well as by
    `safety_overrides.apply_safety_overrides`, which still runs last in the
    router after deterioration. That is deliberate belt and braces: this
    function has to be correct on its own because USSD and the handset call
    it without a later override step, and the router's override can then
    only ever confirm what this already decided.
    """
    answers = list(answers)
    score = total_score(answers)
    flags = triggered_red_flags(answers)

    tier = tier_from_score(score)
    if flags:
        # Raise only, never lower — the same direction as every other
        # override in the system.
        tier = "RED"

    return {
        "tier": tier,
        "score": score,
        "confidence": CONFIDENCE,
        "method": METHOD,
        "red_flags": flags,
        "override_fired": bool(flags),
        "contributing_factors": _factors(answers, flags, score),
        "explanation_english": _explanation(tier, flags, score),
    }


def _explanation(tier: str, flags: List[str], score: int) -> str:
    """Two sentences for a clinician, built from the rule that fired."""
    level = {"GREEN": 1, "YELLOW": 2, "ORANGE": 3, "RED": 4}[tier]
    if flags:
        named = ", ".join(flags)
        return (
            f"Level {level}. A hard red-flag answer was recorded ({named}), "
            f"which sets Level 4 regardless of the cumulative score of {score}. "
            "Screening does not diagnose; this indicates urgency of assessment only."
        )
    return (
        f"Level {level}. Assigned from a cumulative exposure and symptom score of "
        f"{score} against the fixed thresholds, with no red-flag answer recorded. "
        "Screening does not diagnose; this indicates priority for assessment only."
    )
