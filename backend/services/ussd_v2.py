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

**Session state is in the database** (`ussd_sessions`, migration `0016`,
workplan item B1). It was a module-level dict, with the consequence recorded
here and in `docs/CHANNELS.md` rather than hidden: state died on restart, did
not survive the hosting tier spinning down, and did not work with more than
one worker. On a free tier that sleeps after fifteen minutes, a caller who
dialled during a wake lost every answer already given -- after reciting a
participant code and consenting -- and saw a screen that had forgotten them.

Three properties follow, and each has a test:

  * **A session resumes.** State is read from the table on every turn, so a
    restart, a sleep/wake or a second worker process costs nothing.
  * **A retried turn is idempotent.** Africa's Talking re-POSTs a turn it
    believes timed out, and its `text` accumulates every keypress of the
    session -- so identical `text` is by definition the same turn, not a
    caller pressing a key twice. The stored screen is replayed and `step`
    does not advance, which is what stops a retry consuming an answer twice.
  * **A database outage ends with a screen, not with nothing.** This mattered
    more than it looks: the session factory used to be called *outside* the
    try block, so an unreachable database raised out of `handle()`, reached
    the router as a 500, and reached the worker as Africa's Talking's own
    generic gateway error -- text nobody on this team wrote or reviewed, with
    no indication of whether to dial again. `content/EXCEPTIONS.md` entry 1
    describes exactly that defect.

**The "service unavailable" words are still not authored, and are listed
rather than invented.** `content/EXCEPTIONS.md` entry 1 reviews the
*exception* -- that this one string cannot come from the store, because the
store is the database -- and says in the same breath that the English draft is
the Clinical Lead's to write and that the Shona and Ndebele must be authored
by a first-language health communicator, never translated. So `UNAVAILABLE`
below is the developer-written English it has always been, now marked
`TODO-CLINICAL` with the message codes it needs. Writing three languages here
to close the item would be the precise thing §8.4 forbids.

**No model call anywhere on this path**, by construction and by the
import-graph test in `tests/test_content_runtime_rule.py`.
"""

from __future__ import annotations

import json
import logging
import os
from dataclasses import dataclass, field
from datetime import datetime, timedelta, timezone
from typing import Callable

from sqlalchemy import select
from sqlalchemy.orm import Session

logger = logging.getLogger("silicaguard.ussd_v2")

#: Operational strings. These are NOT patient-facing clinical content: they
#: say the service is unavailable or the input was not understood. The store
#: cannot serve the first of them, because the store is what is down --
#: `content/EXCEPTIONS.md` records exactly this exception and why.
#: TODO-CLINICAL. Codes for Gabriel to author, in all three languages:
#:   ussd.error.unavailable   -- the service is temporarily unavailable, NO
#:                               screening was recorded, dial again later.
#:   ussd.error.not_understood -- reply with one of the numbers shown.
#:   ussd.error.stopped       -- nothing has been recorded, dial again any time.
#: `content/EXCEPTIONS.md` entry 1 requires the first to say all three things,
#: because rule 7 is *fail toward recording, never toward silence* and a
#: worker who believes they were screened when they were not is the failure
#: mode that matters. The English below is developer-written and is NOT the
#: reviewed text; it is what ships until the real wording exists, because a
#: reviewed exception with placeholder English still beats the gateway's own
#: error, which is what a caller saw before this change.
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


#: How long a row may sit untouched before a new keypress is treated as a
#: fresh conversation. Africa's Talking abandons a session well inside this;
#: the margin is for a caller who dials again a minute later, who should get a
#: clean start rather than the middle of a conversation they have forgotten.
#: Not a clinical figure -- it describes gateway behaviour.
SESSION_STALE_AFTER = timedelta(
    minutes=int(os.getenv("USSD_SESSION_STALE_MINUTES", "15"))
)


@dataclass
class _State:
    """One caller's progress, in memory for the length of one turn.

    Hydrated from `ussd_sessions` at the start of a turn and written back at
    the end. Keeping this dataclass rather than passing the ORM row around is
    what kept the flow below unchanged: every branch still mutates a plain
    object, and exactly one place knows about the table.
    """

    step: str = "code"
    participant_code: str | None = None
    person_id: int | None = None
    answers: dict[str, str] = field(default_factory=dict)
    answer_times: dict[str, str] = field(default_factory=dict)
    question_index: int = 0
    session_uuid: str | None = None
    #: Set by a branch that wants the conversation forgotten rather than
    #: stored -- the caller declining consent. A flag rather than a delete in
    #: the branch itself, so that persistence happens in one place and a turn
    #: that raises after it cannot leave a half-written row.
    forget: bool = False


def _row(db: Session, session_id: str):
    from db_models import UssdSession

    return db.scalar(
        select(UssdSession).where(UssdSession.session_id == session_id)
    )


def _is_stale(row) -> bool:
    """Whether this row is old enough to be somebody's new conversation."""
    stamp = row.updated_at or row.created_at
    if stamp is None:
        return False
    if stamp.tzinfo is None:
        stamp = stamp.replace(tzinfo=timezone.utc)
    return datetime.now(timezone.utc) - stamp > SESSION_STALE_AFTER


def _load(row) -> _State:
    if row is None:
        return _State()
    return _State(
        step=row.step or "code",
        participant_code=row.participant_code,
        person_id=row.person_id,
        answers=json.loads(row.answers or "{}"),
        answer_times=json.loads(row.answer_times or "{}"),
        question_index=row.question_index or 0,
        session_uuid=row.client_session_uuid,
    )


def _save(db: Session, session_id: str, state: _State, text: str, screen: str) -> None:
    """Write the turn back, or drop the row if the caller walked away.

    **`answers` is emptied once the screening submits.** The authoritative copy
    is in `screening_answers`, committed before scoring (§10.3), and a second
    copy of a clinical answer sitting in a session table afterwards is a
    liability with no reader. `answer_times` is kept, because per-question
    timings are what make drop-off analysis possible and a timestamp is not
    clinical content.
    """
    from db_models import UssdSession

    row = _row(db, session_id)
    if state.forget:
        if row is not None:
            db.delete(row)
        return

    done = state.step == "done"
    if row is None:
        row = UssdSession(session_id=session_id)
        db.add(row)

    row.step = state.step
    row.person_id = state.person_id
    row.participant_code = state.participant_code
    row.question_index = state.question_index
    row.answers = "{}" if done else json.dumps(state.answers)
    row.answer_times = json.dumps(state.answer_times)
    row.client_session_uuid = state.session_uuid
    row.last_text = text or ""
    row.last_response = screen
    row.updated_at = datetime.now(timezone.utc).replace(tzinfo=None)
    if done and row.completed_at is None:
        row.completed_at = row.updated_at


def reset(session_id: str | None = None, *, db: Session | None = None) -> None:
    """Drop one caller's state, or everybody's. For the simulator and tests.

    Opens its own session when it is not handed one, so a caller that has no
    database handle -- `scripts/demo_preflight.py` -- keeps working unchanged.
    """
    from db_models import UssdSession

    owned = db is None
    if owned:
        from database import get_fresh_session
        db = get_fresh_session()
    try:
        statement = db.query(UssdSession)
        if session_id is not None:
            statement = statement.filter(UssdSession.session_id == session_id)
        statement.delete(synchronize_session=False)
        db.commit()
    except Exception:                                         # noqa: BLE001
        # Never raises: this is housekeeping, and a simulator that cannot
        # clear a session must not take anything else down with it.
        logger.warning("USSD session reset failed", exc_info=True)
        db.rollback()
    finally:
        if owned:
            db.close()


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

    Returns the full screen including the CON/END prefix. **Never raises**: a
    caller gets a screen even when something is broken, because an exception
    reaches the gateway as a blank response and a worker as a dead service.

    Three things happen here and nowhere else -- loading the session, deciding
    whether this turn has already been answered, and writing the session back.
    The flow itself is in `_turn()` and does not know there is a table.
    """
    from database import get_fresh_session

    factory = db_factory or get_fresh_session
    db = None
    try:
        # **Inside the try, and that is the fix rather than a tidy-up.** It
        # used to be the line above it. An unreachable database raised out of
        # `handle()`, reached the router as a 500, and reached the worker as
        # Africa's Talking's own generic gateway error -- text nobody here
        # wrote, in English, with no indication of whether to dial again.
        # `content/EXCEPTIONS.md` entry 1 describes that exact failure.
        db = factory()

        row = _row(db, session_id)
        if row is not None and _is_stale(row):
            # Old enough to be a different conversation. Dropped rather than
            # resumed: a caller who dials again later should not land in the
            # middle of a screening they have forgotten starting.
            db.delete(row)
            db.commit()
            row = None

        # THE IDEMPOTENT REPLAY. `text` accumulates every keypress of the
        # session, so an identical value is the same turn re-POSTed after a
        # timeout -- not a caller pressing the same key twice, which would
        # have a longer accumulated string. Replaying the stored screen
        # without advancing `step` is what stops a retry consuming an answer
        # twice, and on the final turn it is what stops a second screening
        # being submitted. (`screening_v2` would refuse the duplicate on
        # `client_session_uuid` anyway -- this makes the retry free rather
        # than merely safe.)
        if row is not None and row.last_response and row.last_text == (text or ""):
            logger.info(
                "USSD v2 replaying the stored screen for a retried turn "
                "(session %s, step %s)", session_id, row.step,
            )
            return row.last_response

        state = _load(row)
        screen = _turn(db, session_id, phone_number, text, state)
        _save(db, session_id, state, text, screen)
        db.commit()
        return screen
    except Exception:                                         # noqa: BLE001
        # One caller's broken session must not leave the gateway with nothing.
        logger.exception("USSD v2 turn failed for session %s", session_id)
        if db is not None:
            try:
                db.rollback()
                reset(session_id, db=db)
            except Exception:                                 # noqa: BLE001
                # The database is the thing that is broken. Say so once and
                # still answer the caller.
                logger.warning("USSD v2 could not clear the failed session")
        return UNAVAILABLE
    finally:
        if db is not None:
            db.close()


def _turn(
    db: Session, session_id: str, phone_number: str, text: str, state: _State
) -> str:
    """The conversation itself. Mutates `state`; knows nothing about storage."""
    from services import consent, identity, instrument_store

    instrument = instrument_store.read_active(db, INSTRUMENT_CODE)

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
        # Committed here rather than only at the end of the turn, as the
        # original did: a person who has been resolved stays resolved even if
        # the rest of this turn fails. Rule 7, fail toward recording.
        db.commit()
        return _ask_consent(db, state)

    if state.step == "consent":
        if latest.strip() == "2":
            state.forget = True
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
        # Per-question timing, which is what makes drop-off analysis possible:
        # *which* question a caller abandons, and how long they spent on it.
        # A timestamp is not clinical content, so it outlives `answers`.
        state.answer_times[question["code"]] = (
            datetime.now(timezone.utc).isoformat(timespec="seconds")
        )
        state.question_index += 1
        return _ask_question(db, state, instrument)

    if state.step == "done":
        # A finished conversation, dialled into again. Start cleanly rather
        # than resuming: the previous screening is already submitted.
        fresh = _State()
        state.__dict__.update(fresh.__dict__)
        return _start(db, state)

    return UNAVAILABLE
