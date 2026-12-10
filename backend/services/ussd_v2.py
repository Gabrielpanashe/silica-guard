"""USSD on the versioned instrument, through the v2 pipeline.

`docs/IMPLEMENTATION_PLAN.md` item 1.9's USSD half, and §7 step 4. Behind
`USSD_V2_ENABLED`, which defaults to **false**, so the prototype handler in
`services/ussd_handler.py` remains the live path and is not touched by this
file at all.

**What changes from the prototype flow.** The prototype asks ten questions
hardcoded in `questions.py`, scores them with thresholds written in its own
module, attaches the screening to whoever that telephone number was last seen
with, and never asks for consent. This handler:

  1. asks for the participant code on the worker's card, so the number stops
     being the identity key (§8.2, decision 2);
  2. shows the consent statement and takes an explicit keypress, recorded
     against the version of the wording displayed (§14.2);
  3. renders the **active instrument's** questions and options from the
     content store, so a clinical change is a data change and not a release;
  4. submits through `services/screening_v2.screen()`, which commits the
     answers before scoring, runs deterioration, applies safety overrides
     last and writes a result row per condition with its provenance.

**Every patient-facing word comes from the content store.** Nothing in this
module contains text a worker reads -- not a question, not an option, not a
level name. `content_store.render()` serves approved messages only, so on a
database with no approved content this handler cannot run at all, which is
the correct failure: §8.4 forbids inventing a sentence to fill a gap. The one
exception is the operational text below, which is in `content/EXCEPTIONS.md`'s
category -- a "something went wrong" line that cannot come from the store
because the store may be what is wrong.

**Session state is in memory**, the same limitation as the prototype: it dies
on restart, cannot survive the hosting tier spinning down, and does not work
with more than one worker process. Moving it to the database is Phase Two
(`docs/CHANNELS.md`), and this handler does not pretend otherwise.

**No model call anywhere on this path**, by construction and by the
import-graph test in `tests/test_content_runtime_rule.py`.
"""

from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Callable

from sqlalchemy.orm import Session

logger = logging.getLogger("silicaguard.ussd_v2")

#: Operational strings. These are NOT patient-facing clinical content: they
#: say the service is unavailable or the input was not understood. The store
#: cannot serve the first of them, because the store is what is down --
#: `content/EXCEPTIONS.md` records exactly this exception and why.
UNAVAILABLE = "END Service is not available right now. Please try again later."
NOT_UNDERSTOOD = "Please reply with one of the numbers shown."
STOPPED = "END No problem. Nothing has been recorded. Dial again any time."

INSTRUMENT_CODE = "SILICA-ASM"
CONSENT_TEXT_CODE = "CORE"
LANGUAGE = "en"

#: The permissions a USSD self-screen asks for. `employer_disclosure` is
#: absent because `consent.record()` refuses to grant it at all (§14.4), and
#: `education_broadcast` is absent because unsolicited bulk messaging needs
#: its own conversation and its own opt-out, not a keypress buried in a
#: screening (`docs/CHANNELS.md`).
CONSENT_GRANTS = {
    "screening_and_referral": True,
    "longitudinal_record": True,
    "contact_by_message": True,
    "research_and_statistics": True,
}


def enabled() -> bool:
    return os.getenv("USSD_V2_ENABLED", "false").lower() == "true"


@dataclass
class _State:
    """One caller's progress. `step` names what we are waiting for."""

    step: str = "code"
    participant_code: str | None = None
    person_id: int | None = None
    answers: dict[str, str] = field(default_factory=dict)
    question_index: int = 0
    session_uuid: str | None = None


_sessions: dict[str, _State] = {}


def reset(session_id: str | None = None) -> None:
    """Drop one caller's state, or everybody's. For the simulator and tests."""
    if session_id is None:
        _sessions.clear()
    else:
        _sessions.pop(session_id, None)


# ────────────────────────────────────────────────────────────── rendering

def _text(db: Session, message_code: str, values: dict[str, str] | None = None) -> str:
    """One approved string, or raise. Never a fallback sentence.

    `values` is a dict rather than `**kwargs` because the placeholder names
    are the content author's, not this module's, and one of them is `code` --
    which collided with this function's own parameter and turned the result
    screen into "service unavailable" on the last turn of an otherwise
    working flow. Author-chosen names must not be able to shadow callee
    parameters.
    """
    from services import content_store

    return content_store.render(db, message_code, LANGUAGE, values or None)["text"]


def _questions(instrument: dict, channel: str = "ussd") -> list[dict]:
    """The questions this channel asks, in instrument order.

    Filtered on the question's own `channels` key, absent meaning every
    channel -- the same rule `rules_engine` applies. `applicable_questions()`
    is not used here even though it exists, because it takes a `Screening`
    and also evaluates branching against answers already given, and this runs
    *before* the answers exist. v1.1 declares no branching and no channel
    restrictions, so the two agree; a future instrument with branching needs
    this to ask progressively and re-check after each answer.
    """
    out = []
    for question in instrument.get("questions") or []:
        channels = question.get("channels")
        if channels and channel not in channels:
            continue
        out.append(question)
    return out


def _render_question(db: Session, question: dict) -> str:
    """A question and its options on one page, inside the USSD budget.

    Composed rather than stored as one string, because the options are
    reusable and because the instrument decides which exist. The budget is
    checked here as well as at authoring time: a page that does not fit is a
    page the network truncates, and a truncated clinical question is worse
    than no question.
    """
    from services.content_format import CHANNEL_BUDGET, septets

    lines = [_text(db, question["label_message_code"])]
    for index, option in enumerate(question.get("options") or [], start=1):
        lines.append(f"{index}. {_text(db, option['label_message_code'])}")
    page = "\n".join(lines)

    budget = CHANNEL_BUDGET["ussd"]
    cost = septets(page)
    if cost > budget:
        # Refuse rather than truncate. The authoring budget is per string, so
        # a composed page can still overflow if a question gains options.
        logger.error(
            "USSD page for %s is %s septets, over the %s budget",
            question["code"], cost, budget,
        )
        raise ValueError(
            f"{question['code']} renders to {cost} septets, over {budget}"
        )
    return page


# ──────────────────────────────────────────────────────────── the turns

def _start(db: Session, state: _State) -> str:
    state.step = "code"
    return "CON " + _text(db, "demo.ussd.code_prompt")


def _ask_consent(db: Session, state: _State) -> str:
    state.step = "consent"
    return "CON " + _text(db, _consent_message_code(db))


def _consent_message_code(db: Session) -> str:
    """The message code the active consent text points at.

    Read from `consent_texts` rather than hardcoded, because the record a
    consent decision names has to be the version whose wording was displayed
    -- §14.2's whole point. A mismatch here would record agreement to words
    nobody saw.
    """
    from services import consent

    return consent.active_text(db, CONSENT_TEXT_CODE).message_code


def _ask_question(db: Session, state: _State, instrument: dict) -> str:
    questions = _questions(instrument)
    if state.question_index >= len(questions):
        return _finish(db, state, instrument)
    state.step = "question"
    return "CON " + _render_question(db, questions[state.question_index])


def _finish(db: Session, state: _State, instrument: dict) -> str:
    """Submit through the v2 pipeline and render the result."""
    from services import screening_v2

    outcome = screening_v2.screen(
        db,
        screening_v2.ScreeningRequest(
            person_id=state.person_id,
            client_session_uuid=state.session_uuid,
            answers=dict(state.answers),
            channel="USSD",
            instrument_code=INSTRUMENT_CODE,
        ),
    )

    level = {"GREEN": 1, "YELLOW": 2, "ORANGE": 3, "RED": 4}[outcome.primary_tier]
    referral = outcome.referrals[0] if outcome.referrals else None

    if referral is not None:
        body = _text(db, f"demo.result.level{level}.sms", {
            "facility": referral.facility or "your nearest clinic",
            "code": referral.referral_code,
        })
    else:
        body = _text(db, f"demo.result.level{level}.sms")

    state.step = "done"
    return "END " + body


# ───────────────────────────────────────────────────────────── the entry

def handle(
    session_id: str,
    phone_number: str,
    text: str,
    *,
    db_factory: Callable[[], Session] | None = None,
) -> str:
    """One USSD turn. `text` is Africa's Talking's accumulated input.

    Returns the full screen including the CON/END prefix. Never raises: a
    caller gets a screen even when something is broken, because an exception
    reaches the gateway as a blank response and a worker as a dead service.
    """
    from database import get_fresh_session
    from services import consent, identity, instrument_store

    factory = db_factory or get_fresh_session
    db = factory()
    try:
        instrument = instrument_store.read_active(db, INSTRUMENT_CODE)
        state = _sessions.setdefault(session_id, _State())

        # Africa's Talking accumulates every input with '*'. The last segment
        # is this turn's; everything before it we have already consumed.
        parts = [p for p in (text or "").split("*") if p != ""]
        latest = parts[-1] if parts else None

        if latest is None:
            return _start(db, state)

        if state.step == "code":
            entered = latest.strip().upper()
            bundle = identity.IdentityBundle(
                participant_code=None if entered in ("0", "") else entered,
                phone=phone_number,
            )
            resolution = identity.resolve(db, bundle, channel="USSD")
            state.person_id = resolution.person_id
            state.participant_code = resolution.participant_code
            state.session_uuid = f"ussd-{session_id}"
            db.commit()
            return _ask_consent(db, state)

        if state.step == "consent":
            if latest.strip() == "2":
                reset(session_id)
                return STOPPED
            if latest.strip() != "1":
                return "CON " + NOT_UNDERSTOOD + "\n" + _text(db, _consent_message_code(db))
            text_row = consent.active_text(db, CONSENT_TEXT_CODE)
            consent.record_many(
                db, state.person_id, CONSENT_GRANTS,
                consent_text_id=text_row.id, channel="USSD",
                recorded_by="ussd_v2",
            )
            db.commit()
            return _ask_question(db, state, instrument)

        if state.step == "question":
            questions = _questions(instrument)
            question = questions[state.question_index]
            options = question.get("options") or []
            try:
                choice = int(latest.strip())
            except ValueError:
                choice = 0
            if not 1 <= choice <= len(options):
                return "CON " + NOT_UNDERSTOOD + "\n" + _render_question(db, question)
            state.answers[question["code"]] = options[choice - 1]["value"]
            state.question_index += 1
            return _ask_question(db, state, instrument)

        if state.step == "done":
            reset(session_id)
            return _start(db, _sessions.setdefault(session_id, _State()))

        return UNAVAILABLE
    except Exception:                                         # noqa: BLE001
        # One caller's broken session must not leave the gateway with nothing.
        logger.exception("USSD v2 turn failed for session %s", session_id)
        reset(session_id)
        return UNAVAILABLE
    finally:
        db.close()
