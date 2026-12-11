"""Demonstration data for the local laptop demo. Local only, idempotent, tagged.

    python scripts/seed_demo_local.py            # seed
    python scripts/seed_demo_local.py --wipe     # start again from empty

Ten weeks of screening across three Kwekwe sites, through the **real v2
pipeline** -- `services/screening_v2.screen()` -- so every result carries the
provenance a result row is supposed to carry: instrument code and version,
ruleset version, method, scored tier, whether an override fired, and the
trajectory against the same person's previous session. Nothing is hand-built
to look right.

**It refuses to run against anything but a local host.** `_demo_guard` checks
`DATABASE_URL` independently of `run_demo_local.py`, which also only ever
builds a loopback URL. Two locks on the same door.

Two rows exist only here, only in this database, and only because this script
put them there. Both are deliberately ugly so nobody mistakes them for the
real thing:

  **A consent text reading "DEMONSTRATION ONLY, NOT APPROVED".** The v2
  pipeline gates on recorded consent and `consent.record()` refuses a text
  that is not approved -- correctly, because nobody is asked to agree to
  unreviewed wording. Rather than weaken that gate for a demonstration, the
  demonstration supplies its own consent text whose wording says what it is.
  The gate is satisfied honestly rather than bypassed: every seeded screening
  really does have a consent record naming the exact words shown.

  **SILICA-ASM v1.1, loaded as approved.** In the repository that version is
  `status: draft` awaiting the Clinical Lead's approval on a pull request, and
  it stays that way; production still runs v1. But the demonstration shows
  v1.1's graded questions and its deterioration, so this database has it
  active. `scripts/approve_instrument.py` is the real path, and this is not a
  shortcut around it -- it is a sandbox on a laptop, printed in the output and
  stated in `docs/DEMO_RUNBOOK.md` so nobody claims otherwise in the room.

Every person is tagged `DEMO-` in the participant code and every site name
ends "(demo)", so one query separates demonstration rows from anything else.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
import uuid
from datetime import datetime, timedelta

import yaml

sys.path.insert(0, str(pathlib.Path(__file__).resolve().parent.parent))

from scripts import _demo_content                           # noqa: E402
from scripts._demo_guard import refuse_unless_local        # noqa: E402

REPO = pathlib.Path(__file__).resolve().parent.parent.parent
#: v1.1 moved from `clinical/proposed/` to `clinical/instruments/` when it was
#: approved on 11 December 2026. Pointing at the old path left this script --
#: the local fallback's own seeder -- unable to start, which is the worst
#: moment to discover a path.
V1_1 = REPO / "clinical" / "instruments" / "SILICA-ASM-v1.1.yaml"

# `CORE` rather than `DEMO-CORE`, because that is the code the API contract
# and the app both look up (`GET /api/v2/consents/texts/CORE`). What marks it
# as a fixture is `approved_by`, which every demonstration row carries and
# which tests/test_demo_content_is_local_only.py refuses to find anywhere but
# localhost -- a name the machine checks, rather than a code a human has to
# notice.
CONSENT_CODE = "CORE"
CONSENT_MESSAGE_CODE = _demo_content.CONSENT_CODE
CONSENT_WORDING = _demo_content.FIXTURE_MARKER

SITES = [
    "Globe & Phoenix workings (demo)",
    "Gaika Mine area (demo)",
    "Indarama workings (demo)",
]

NOW = datetime(2026, 12, 10, 9, 0)

#: Answer sets, in v1.1's codes. Keyed so the runbook can name them.
BASE = {
    "EXPOSURE_DURATION": "1_to_5y", "COUGH": "none", "SPUTUM": "none",
    "BREATHLESSNESS": "none", "CHEST_PAIN": "none", "CONSTITUTIONAL": "no",
    "HAEMOPTYSIS": "never", "PPE_USE": "always", "PAST_LUNG_HISTORY": "none",
    "FATIGUE": "none",
}


def answers(**overrides) -> dict:
    out = dict(BASE)
    out.update(overrides)
    return out


#: (participant suffix, name, site index, [(weeks_ago, answers)])
PEOPLE = [
    # ── the three the runbook walks through ──────────────────────────────
    ("M001", "Tendai Moyo", 0, [
        (1, answers(EXPOSURE_DURATION="under_1y", PPE_USE="always")),
    ]),
    ("M002", "Farai Ncube", 0, [
        (1, answers(EXPOSURE_DURATION="1_to_5y", COUGH="3w_or_more", PPE_USE="sometimes")),
    ]),
    # ONE visit only, deliberately. The runbook's third miner is screened
    # LIVE in the room as his second visit: breathless when hurrying nine
    # weeks ago, on the flat today. If the second visit were seeded there
    # would be nothing left to deteriorate from and the escalation could not
    # be demonstrated.
    ("M003", "Tapiwa Chirwa", 1, [
        (9, answers(EXPOSURE_DURATION="6_to_10y", BREATHLESSNESS="hurrying_or_uphill",
                    PPE_USE="sometimes")),
    ]),
    # ── repeat screenings, one more deteriorating ───────────────────────
    ("M004", "Nyasha Dube", 1, [
        (10, answers(EXPOSURE_DURATION="over_10y", PPE_USE="never")),
        (5, answers(EXPOSURE_DURATION="over_10y", PPE_USE="never", COUGH="under_3w")),
        (1, answers(EXPOSURE_DURATION="over_10y", PPE_USE="never", COUGH="3w_or_more",
                    SPUTUM="discoloured")),
    ]),
    ("M005", "Simba Marondera", 2, [
        (8, answers(COUGH="under_3w")),
        (2, answers(COUGH="none")),                 # improved: must NOT escalate
    ]),
    # ── level spread ────────────────────────────────────────────────────
    ("M006", "Kuda Zhou", 0, [(7, answers(HAEMOPTYSIS="now"))]),
    ("M007", "Blessing Sibanda", 1, [(6, answers(CONSTITUTIONAL="yes"))]),
    ("M008", "Tinashe Banda", 2, [(6, answers(PAST_LUNG_HISTORY="tb_current"))]),
    ("M009", "Rudo Mhlanga", 2, [(5, answers(CHEST_PAIN="severe"))]),
    ("M010", "Panashe Gumbo", 0, [(4, answers(SPUTUM="discoloured"))]),
    ("M011", "Takudzwa Phiri", 1, [(4, answers(BREATHLESSNESS="flat_own_pace"))]),
    ("M012", "Munashe Tembo", 2, [(3, answers(FATIGUE="mild"))]),
    ("M013", "Anesu Mutasa", 0, [(3, answers(EXPOSURE_DURATION="under_1y", PPE_USE="always"))]),
    ("M014", "Tatenda Shumba", 1, [(2, answers(COUGH="under_3w"))]),
    ("M015", "Ngoni Mapfumo", 2, [(2, answers(PAST_LUNG_HISTORY="tb_treated"))]),
    ("M016", "Chenai Dziva", 0, [(10, answers(EXPOSURE_DURATION="under_1y", PPE_USE="always"))]),
    ("M017", "Tonderai Mujuru", 1, [(9, answers(FATIGUE="marked"))]),
    ("M018", "Vimbai Chola", 2, [(8, answers(BREATHLESSNESS="rest_or_dressing"))]),

    # A twin of Miner 3, for `scripts/demo_preflight.py` to screen instead of
    # Miner 3 himself. Same single visit nine weeks ago, breathless only when
    # hurrying -- so the preflight can verify the deterioration escalation
    # end to end over USSD without performing Miner 3's second visit, which
    # is the one the demonstration performs in the room.
    #
    # The preflight consumed Miner 3's trajectory before this existed: it ran
    # him through USSD, which created his second session, and the simulator
    # check that followed then had nothing left to deteriorate from. A check
    # that consumes what it is checking is the third time that pattern has
    # appeared in this script -- the referral, the outbox and now this.
    ("M019", "Preflight Twin", 1, [
        (9, answers(EXPOSURE_DURATION="6_to_10y", BREATHLESSNESS="hurrying_or_uphill",
                    PPE_USE="sometimes")),
    ]),
]

#: Referral end states to distribute over the referrals that get created.
#: "issued" is left as created; the others are advanced to show every state
#: the dashboard funnel has to render.
REFERRAL_STATES = ["issued", "reminded", "attended", "overdue"]


def _ensure_instrument(db) -> dict:
    from services import instrument_store

    doc = yaml.safe_load(V1_1.read_text(encoding="utf-8"))
    doc = dict(doc)
    doc["status"] = "approved"
    # Authorised by the team lead on 10 December 2026 for the LOCAL
    # demonstration database only. The method is recorded in the same field as
    # the name, because an approver's name without the route it arrived by is
    # the thing that misleads a reader six months later: "Gabriel Musemani"
    # alone would read as his own entry on a pull request, and this was a
    # telephone call relayed by a third person.
    #
    # The repository copy stays `status: draft`. Gabriel adds his own approval
    # on PR #66, which is the record that counts.
    doc["approved_by"] = (
        "Gabriel Musemani, Clinical Lead — verbal confirmation to "
        "Panashe M. Chandiwana, team lead, 10 December 2026. "
        "LOCAL DEMONSTRATION DATABASE ONLY; the repository copy remains "
        "status: draft pending his own approval on PR #66."
    )
    doc["approved_at"] = NOW.date().isoformat()
    try:
        instrument_store.load(db, doc)
        db.commit()
        print(f"instrument : SILICA-ASM v{doc['version']} (v1.1) loaded, local only")
    except Exception as exc:                                  # noqa: BLE001
        db.rollback()
        if "immutable" not in str(exc).lower():
            raise
        # Already loaded, and `load()` refuses to touch an approved version --
        # correctly, because a result row references the version that produced
        # it. The approval TEXT is the one thing that may legitimately need
        # correcting here: it records who approved and by what route, and this
        # script is where that is authorised for the local database.
        #
        # A direct column update rather than delete-and-reload, deliberately:
        # reloading would drop and recreate the questions, options, scores and
        # rules that every seeded result already points at.
        from db_models import Instrument

        row = db.query(Instrument).filter_by(
            code=doc["code"], version=doc["version"]
        ).one_or_none()
        if row is not None and row.approved_by != doc["approved_by"]:
            row.approved_by = doc["approved_by"]
            row.approved_at = _as_datetime(doc["approved_at"])
            db.commit()
            print(f"instrument : SILICA-ASM v{doc['version']} (v1.1) present; "
                  "approval record updated")
        else:
            print(f"instrument : SILICA-ASM v{doc['version']} (v1.1) already present")
    return doc


def _as_datetime(value):
    from datetime import datetime

    if isinstance(value, str):
        return datetime.fromisoformat(value)
    return value


def _ensure_content(db) -> int:
    """The English demonstration wording, inserted directly.

    Not through `content_store.load()` and not in a migration: the loader is
    the reviewed path and wants a real approver, and a migration would carry
    fixture content into every environment including production. See
    `scripts/_demo_content.py` for why each row says what it says.
    """
    added = _demo_content.insert(db, NOW)
    total = len(_demo_content.all_records())
    print(f"content    : {total} messages ({added} new), en + sn/nd marked "
          f"'{_demo_content.NOT_AUTHORED_PREFIX.strip()}'")
    return added


def _ensure_consent_text(db) -> int:
    from db_models import ConsentText

    existing = db.query(ConsentText).filter_by(code=CONSENT_CODE, version=1).one_or_none()
    if existing:
        return existing.id
    row = ConsentText(
        code=CONSENT_CODE,
        version=1,
        message_code=CONSENT_MESSAGE_CODE,
        status="approved",
        approved_by=CONSENT_WORDING,
        approved_at=NOW,
    )
    db.add(row)
    db.commit()
    print(f"consent    : {CONSENT_CODE} v1 — {CONSENT_WORDING}")
    return row.id


def _ensure_sites(db) -> list[int]:
    from db_models import Site

    ids = []
    for name in SITES:
        row = db.query(Site).filter_by(name=name).one_or_none()
        if row is None:
            row = Site(name=name, district="Kwekwe")
            db.add(row)
            db.commit()
        ids.append(row.id)
    print(f"sites      : {len(ids)} in Kwekwe district")
    return ids


def _ensure_person(db, suffix: str, name: str):
    from db_models import Person

    code = f"DEMO{suffix}"
    row = db.query(Person).filter_by(participant_code=code).one_or_none()
    if row is None:
        row = Person(participant_code=code)
        db.add(row)
        db.commit()
    return row


def _grant_consent(db, person_id: int, text_id: int) -> None:
    from db_models import ConsentRecord
    from services import consent

    if db.query(ConsentRecord).filter_by(person_id=person_id).count():
        return
    consent.record_many(
        db,
        person_id,
        {
            "screening_and_referral": True,
            "longitudinal_record": True,
            "contact_by_message": True,
            "education_broadcast": False,
            "research_and_statistics": True,
        },
        consent_text_id=text_id,
        channel="APP",
        recorded_by="seed_demo_local",
    )
    db.commit()


def _advance_referral(db, referral, state: str) -> None:
    from db_models import Referral  # noqa: F401

    if state == "issued":
        return
    if state == "reminded":
        referral.status = "reminded"
        referral.reminder_stage = 1
    elif state == "attended":
        referral.status = "attended"
        referral.attended_at = referral.created_at + timedelta(days=3)
    elif state == "overdue":
        referral.status = "open"
        referral.deadline = NOW - timedelta(days=4)
    db.commit()


def seed(db) -> dict:
    from db_models import Referral, ScreeningResult, ScreeningSession
    from services import screening_v2

    instrument = _ensure_instrument(db)
    _ensure_content(db)
    text_id = _ensure_consent_text(db)
    site_ids = _ensure_sites(db)

    counts = {"people": 0, "sessions": 0, "results": 0, "referrals": 0, "deteriorated": 0}
    referral_cursor = 0

    for suffix, name, site_index, visits in PEOPLE:
        person = _ensure_person(db, suffix, name)
        _grant_consent(db, person.id, text_id)
        counts["people"] += 1

        for weeks_ago, answer_set in visits:
            when = NOW - timedelta(weeks=weeks_ago)
            session_uuid = f"demo-{suffix}-{weeks_ago}"
            if db.query(ScreeningSession).filter_by(
                client_session_uuid=session_uuid
            ).count():
                continue

            outcome = screening_v2.screen(
                db,
                screening_v2.ScreeningRequest(
                    person_id=person.id,
                    client_session_uuid=session_uuid,
                    answers=answer_set,
                    channel="APP",
                    screened_by="vhw.demo",
                    site_id=site_ids[site_index],
                    started_at=when,
                ),
            )
            counts["sessions"] += 1

            session = db.get(ScreeningSession, outcome.session_id)
            session.started_at = when
            session.completed_at = when + timedelta(minutes=11)
            db.commit()

            for result in db.query(ScreeningResult).filter_by(
                session_id=outcome.session_id
            ).all():
                counts["results"] += 1
                if result.deterioration_changed:
                    counts["deteriorated"] += 1

            for referral in db.query(Referral).filter(
                Referral.result_id.in_(
                    db.query(ScreeningResult.id).filter_by(session_id=outcome.session_id)
                )
            ).all():
                referral.created_at = when
                state = REFERRAL_STATES[referral_cursor % len(REFERRAL_STATES)]
                referral_cursor += 1
                _advance_referral(db, referral, state)
                counts["referrals"] += 1

    return counts


def wipe(db) -> None:
    """Clear everything the demonstration created. Local only.

    **Wholesale rather than by prefix**, and that is a correction. The first
    version deleted only `DEMO`-prefixed people, which left two kinds of
    orphan behind and failed on a foreign key both times: `contacts` rows the
    USSD flow attaches to a caller, and consent records belonging to the
    provisional people `identity.resolve()` creates for a caller with no card
    -- who are not DEMO-prefixed, because the resolver names them.

    Chasing that with a longer prefix list would have been the wrong fix. This
    database exists only to hold demonstration data: `--wipe` should mean
    "start from empty", and the guard that makes it safe is
    `refuse_unless_local`, not a naming convention.

    Deleted child-first, because the v2 tables have real foreign keys -- which
    is the point of them, and the reason this had to be got right rather than
    forced.
    """
    from db_models import (ConsentRecord, ConsentText, Contact,
                           PersonMatchQueue, Message, MessageText,
                           NotificationAttempt, NotificationOutbox, Person,
                           PersonMerge, Referral, ScreeningAnswer,
                           ScreeningResult, ScreeningSession, Site)

    for model in (
        NotificationAttempt, NotificationOutbox,
        Referral, ScreeningResult, ScreeningAnswer,
        ConsentRecord, ScreeningSession,
        Contact, PersonMerge, PersonMatchQueue,
        Person, ConsentText, Site,
    ):
        try:
            db.query(model).delete(synchronize_session=False)
        except Exception:                                     # noqa: BLE001
            db.rollback()
            print(f"  (skipped {model.__tablename__}: table not present)")
    db.commit()

    # Fixture content last, identified by its marker rather than by a code
    # prefix, so a renamed code cannot leave an orphan behind.
    fixture_ids = [
        m.id for m in db.query(Message)
        .filter(Message.approved_by == _demo_content.FIXTURE_MARKER).all()
    ] or [-1]
    db.query(MessageText).filter(MessageText.message_id.in_(fixture_ids)).delete(synchronize_session=False)
    db.query(Message).filter(Message.id.in_(fixture_ids)).delete(synchronize_session=False)
    db.commit()
    print("wiped every demonstration row")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--wipe", action="store_true")
    args = parser.parse_args(argv)

    target = refuse_unless_local("seed_demo_local.py", sys.argv[1:])
    print(f"target     : {target}")

    import database

    db = database.get_fresh_session()
    try:
        if args.wipe:
            wipe(db)
        counts = seed(db)
    finally:
        db.close()

    print()
    for key, value in counts.items():
        print(f"  {key:<14} {value}")
    print()
    print("  Every person is DEMO-prefixed and every site ends '(demo)'.")
    print("  SILICA-ASM v1.1 is active HERE ONLY; the repository copy is a")
    print("  draft awaiting the Clinical Lead, and production runs v1.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
