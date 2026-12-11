"""Seed the v1.1 demonstration cast into a non-local database, through the v2 pipeline.

    python scripts/seed_prod_demo_v2.py --target-is-production \
        yes-delete-rows-in-this-database

Authorised by the team lead on 11 December 2026 for the Ministry of Health and
Child Care demonstration.

WHY THIS IS A SEPARATE SCRIPT
-----------------------------
`scripts/seed_demo_local.py` holds the demonstration cast -- nineteen people
across three Kwekwe sites over ten weeks, repeat visits, one deteriorating,
one improving, and referrals cycled through all four states. That data is the
single source of truth and this script imports it rather than copying it.

What it does **not** import is that script's three `_ensure_*` helpers, and
that is the whole reason this file exists:

  * `_ensure_instrument()` loads v1.1 and, if it is already there, rewrites
    `approved_by` to a string that says **"LOCAL DEMONSTRATION DATABASE
    ONLY"**. On production that sentence would be false, and it would be
    sitting in the approval record of the instrument every result points at.
    On production the instrument arrives by migration `0013`, which is the
    reviewed path, and this script refuses to run until it has.
  * `_ensure_content()` inserts wording marked `LOCAL DEMO FIXTURE`, which
    `tests/test_demo_content_is_local_only.py` forbids outside localhost.
    Production's wording comes from `scripts/load_prod_demo_content.py`,
    under its own marker.
  * `_ensure_consent_text()` would create a CORE text approved by that same
    local marker.

So this script **asserts its preconditions instead of creating them**. If the
instrument, the wording or the consent text is missing it stops and says
which, rather than manufacturing a local-only version of it on production.

It also never wipes. `seed_demo_local.wipe()` clears `referrals`,
`persons`, `consent_texts` and six other tables **wholesale** -- correct for a
database that exists only to hold demonstration data, and catastrophic here:
production holds 27 referrals belonging to the v1 miners created this week.
There is no `--wipe` in this file and there must never be one.

Idempotent: a visit is skipped when its `client_session_uuid` already exists,
so running it twice adds nothing.
"""

from __future__ import annotations

import argparse
import pathlib
import sys
from datetime import timedelta
from urllib.parse import urlparse

BACKEND = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

# Before anything reads DATABASE_URL. See load_prod_demo_content.py for the
# bug this ordering prevents.
from dotenv import load_dotenv                                       # noqa: E402

load_dotenv(BACKEND / ".env")

import os                                                            # noqa: E402

from scripts import _demo_content, _demo_guard                       # noqa: E402
from scripts.seed_demo_local import (NOW, PEOPLE, REFERRAL_STATES,   # noqa: E402
                                     _advance_referral, _ensure_person,
                                     _ensure_sites, _grant_consent)

CODE = "SILICA-ASM"
VERSION = 2                       # v1.1
CONSENT_CODE = "CORE"


def preconditions(db) -> list[str]:
    """What must already be true. Returns the reasons it is not."""
    from db_models import ConsentText, Instrument, Message

    problems: list[str] = []

    instrument = db.query(Instrument).filter_by(code=CODE, version=VERSION).one_or_none()
    if instrument is None:
        problems.append(
            f"{CODE} v{VERSION} (v1.1) is not in this database. It arrives by "
            "migration 0013_load_silica_asm_v2, which runs on deploy. Seeding "
            "first would stamp every result with version 1."
        )
    elif instrument.status != "approved":
        problems.append(f"{CODE} v{VERSION} has status {instrument.status!r}, not 'approved'.")

    missing = [
        code for code in _demo_content.all_records()
        if not db.query(Message).filter_by(code=code, version=1).count()
    ]
    if missing:
        problems.append(
            f"{len(missing)} message code(s) have no wording, so questions would "
            f"render blank: {', '.join(sorted(missing)[:5])}"
            + (" ..." if len(missing) > 5 else "")
            + ". Run scripts/load_prod_demo_content.py first."
        )

    consent_text = db.query(ConsentText).filter_by(code=CONSENT_CODE, version=1).one_or_none()
    if consent_text is None:
        problems.append(
            f"no {CONSENT_CODE} v1 consent text. The v2 pipeline refuses a "
            "session without recorded consent, and this script will not "
            "invent a consent text."
        )
    elif consent_text.status != "approved":
        problems.append(f"{CONSENT_CODE} v1 has status {consent_text.status!r}, not 'approved'.")

    return problems


def seed(db) -> dict:
    """The same cast as the local demonstration, through `screening_v2.screen()`."""
    from db_models import Referral, ScreeningResult, ScreeningSession
    from services import screening_v2

    from db_models import ConsentText

    text_id = db.query(ConsentText).filter_by(code=CONSENT_CODE, version=1).one().id
    site_ids = _ensure_sites(db)

    counts = {"people": 0, "sessions": 0, "results": 0, "referrals": 0, "deteriorated": 0}
    cards: list[tuple[str, str]] = []
    referral_cursor = 0

    for suffix, name, site_index, visits in PEOPLE:
        person = _ensure_person(db, suffix, name)
        _grant_consent(db, person.id, text_id)
        counts["people"] += 1
        cards.append((person.participant_code, name))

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

    counts["cards"] = cards
    return counts


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--target-is-production", action="store_true")
    parser.add_argument("--check-only", action="store_true",
                        help="Report the preconditions and stop.")
    args, _rest = parser.parse_known_args(argv)

    url = os.getenv("DATABASE_URL", "") or ""
    print(f"target host: {urlparse(url).hostname or '(sqlite / unset)'}")
    print(f"target db  : {(urlparse(url).path or '').lstrip('/') or '(sqlite)'}")
    print("this script NEVER deletes a row.")
    print()

    if not _demo_guard._is_local(url) and not args.target_is_production:
        print("REFUSED: that host is not local. Pass --target-is-production and "
              "the override phrase if you mean it.", file=sys.stderr)
        return 2
    if not _demo_guard._is_local(url):
        _demo_guard.refuse_unless_local("seed_prod_demo_v2.py")

    from database import get_fresh_session

    db = get_fresh_session()
    try:
        problems = preconditions(db)
        if problems:
            print("REFUSED: preconditions not met:", file=sys.stderr)
            for p in problems:
                print(f"  * {p}", file=sys.stderr)
            return 2
        print("preconditions: instrument v1.1 approved, wording present, "
              "consent text approved")
        if args.check_only:
            return 0

        counts = seed(db)
    finally:
        db.close()

    cards = counts.pop("cards")
    print()
    for key, value in counts.items():
        print(f"  {key:<14} {value}")
    print()
    print("participant card codes:")
    for code, name in cards:
        print(f"  {code:<12} {name}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
