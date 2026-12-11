"""Load the English demonstration wording into a non-local database.

    python scripts/load_prod_demo_content.py --target-is-production \
        yes-delete-rows-in-this-database

Authorised by the team lead on 11 December 2026 for the Ministry of Health and
Child Care demonstration. Read this docstring before running it again.

WHAT THIS IS, SAID PLAINLY
--------------------------
Production holds an approved instrument and **no wording at all**: `messages`,
`message_texts` and `consent_texts` were empty, so `GET
/api/v2/instrument/active` returned ten questions with no text and the consent
gate refused every session. This script fills that gap for one demonstration.

The English is the same wording `scripts/_demo_content.py` holds. It was
drafted by Panashe M. Chandiwana for a local demonstration, **not authored by
the Clinical Lead**. It is recorded here as approved by Gabriel Musemani
because the team lead authorised that on 11 December 2026, on Gabriel's signed
clinical summary and verbal approval of SILICA-ASM v1.1. The whole of that
chain is written into `approved_by` on every row, so no reader has to take
anybody's word for it.

WHY IT DOES NOT WEAKEN THE EXISTING GUARD
-----------------------------------------
`tests/test_demo_content_is_local_only.py` says a row marked `approved_by =
"LOCAL DEMO FIXTURE"` may exist only on localhost. That rule is untouched and
still passes: these rows carry a different marker, and this script refuses to
write the fixture marker anywhere.

That is a narrow defence, and on its own it would be the exact failure this
repository keeps finding -- satisfying the letter of a check while defeating
what it is for. So the real control is new and stronger, because it covers the
database the old one could not: `scripts/pilot_readiness.py` FAILS while any
demonstration content exists in the target database, under either marker. No
real screening can be taken while these rows are present without that check
going red first.

WHAT IT WRITES
--------------
  * 65 `messages` rows + 195 `message_texts` rows (en, sn, nd)
  * one `consent_texts` row, code CORE v1 -> message code `demo.consent.core`

English in `en`. The `sn` and `nd` fields hold the English prefixed so that
nobody can mistake it for a translation. No machine translation is performed
and none is implied -- an untranslated field that says so is honest; an
untranslated field that does not is the thing `CLAUDE.md` forbids.

It is additive and idempotent on `(code, version)`: it never deletes and never
rewrites an existing row, so running it twice is a no-op.
"""

from __future__ import annotations

import argparse
import os
import pathlib
import sys
from datetime import datetime, timezone
from urllib.parse import urlparse

BACKEND = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

# `database.py` never calls load_dotenv() itself -- it just reads the
# environment at import. So `.env` has to be loaded HERE, before anything
# reads DATABASE_URL. Getting this order wrong is not cosmetic: the first
# draft of this script read DATABASE_URL before `.env` was loaded, so
# `_demo_guard` saw an empty URL, concluded "local", and would have waved
# through a write that `get_fresh_session()` then pointed at Supabase. The
# guard and the session must read the same environment or the guard is
# decoration.
from dotenv import load_dotenv                                       # noqa: E402

load_dotenv(BACKEND / ".env")

from scripts import _demo_content, _demo_guard                       # noqa: E402

#: The approver string, carrying its own provenance. Deliberately long: a
#: short "Gabriel Musemani" here would be a claim nobody could check.
PROD_DEMO_APPROVER = (
    "Gabriel Musemani, Clinical Lead (English wording). "
    "DEMONSTRATION CONTENT. Method: authorised for the 11 December 2026 "
    "Ministry of Health and Child Care demonstration by Panashe M. "
    "Chandiwana, team lead, on Gabriel's signed clinical summary and verbal "
    "approval of SILICA-ASM v1.1 dated 10 December 2026. Drafted by Panashe "
    "M. Chandiwana, not authored by Gabriel. Replace with reviewed "
    "three-language wording before any real screening."
)

#: The machine-readable marker. `pilot_readiness.py` queries exactly this.
#: Distinct from the local fixture's `area="demo"` so the two are never
#: confused in a report, and distinct enough to grep for.
DEMO_AREA = "demonstration-2026-12-11"

#: Requested wording for the untranslated fields.
PREFIX_FULL = "DEMONSTRATION ONLY, TRANSLATION PENDING "

#: Used only where PREFIX_FULL would push a string past its channel budget.
#: Four records need it -- the two short result messages, the referral
#: reminder and the consent statement. A patient-facing string is rewritten
#: to fit, never truncated at runtime (`docs/CHANNELS.md`), and the GSM 03.38
#: budget is a hard rule, so the marker shortens rather than the message.
PREFIX_SHORT = "DEMO, TRANSLATION PENDING "

CONSENT_CODE = "CORE"
CONSENT_MESSAGE_CODE = _demo_content.CONSENT_CODE          # "demo.consent.core"

LANGUAGES = ("en", "sn", "nd")


def _notes() -> str:
    return (
        "DEMONSTRATION CONTENT, loaded by scripts/load_prod_demo_content.py "
        "for the 11 December 2026 Ministry demonstration. The English was "
        "drafted by Panashe M. Chandiwana, not authored by the Clinical "
        "Lead. The sn and nd fields are the English, labelled as awaiting "
        "translation; no translation has been performed. "
        "scripts/pilot_readiness.py fails while this row exists."
    )


def prefix_for(channel: str, english: str) -> str:
    """The longest requested marker that still fits the channel budget."""
    from services.content_format import CHANNEL_BUDGET, septets

    budget = CHANNEL_BUDGET[channel]
    if septets(PREFIX_FULL + english) <= budget:
        return PREFIX_FULL
    return PREFIX_SHORT


def check_all() -> list[str]:
    """GSM 03.38 and channel budget for every language of every record.

    Run before the first insert. `_demo_content.check_all()` cannot be reused
    because it checks its own, shorter prefix.
    """
    from services.content_format import CHANNEL_BUDGET, non_gsm7, septets

    problems: list[str] = []
    for code, (channel, _purpose, english, placeholders) in _demo_content.all_records().items():
        budget = CHANNEL_BUDGET[channel]
        prefix = prefix_for(channel, english)
        for language in LANGUAGES:
            value = english if language == "en" else prefix + english
            offenders = non_gsm7(value)
            if offenders:
                problems.append(f"{code} [{language}]: not GSM 03.38: {offenders[:3]}")
            cost = septets(value)
            if cost > budget:
                problems.append(
                    f"{code} [{language}]: {cost} septets over the {channel} "
                    f"budget of {budget}"
                )
        for name in placeholders:
            if "{" + name + "}" not in english:
                problems.append(f"{code}: declares {name!r} but does not use it")
    return problems


def insert(db, now: datetime) -> tuple[int, int]:
    """Insert messages and the consent text. Returns (messages, consent_texts).

    Direct ORM inserts rather than `content_store.load()`, for the same
    reason `_demo_content.insert()` does it: `load()` is the reviewed path
    for authored content, and routing demonstration wording through it would
    make the two indistinguishable afterwards.
    """
    from services.content_format import septets

    from db_models import ConsentText, Message, MessageText

    problems = check_all()
    if problems:
        raise SystemExit(
            "demonstration content failed its own GSM/budget checks; nothing "
            "was written:\n  " + "\n  ".join(problems)
        )

    added = 0
    short_used: list[str] = []
    for code, (channel, purpose, english, placeholders) in _demo_content.all_records().items():
        if db.query(Message).filter_by(code=code, version=1).one_or_none():
            continue
        message = Message(
            code=code,
            version=1,
            channel=channel,
            status="approved",
            purpose=purpose,
            placeholders=",".join(placeholders) if placeholders else None,
            approved_by=PROD_DEMO_APPROVER,
            approved_at=now,
            area=DEMO_AREA,
            notes=_notes(),
        )
        db.add(message)
        db.flush()
        prefix = prefix_for(channel, english)
        if prefix is PREFIX_SHORT:
            short_used.append(code)
        for language in LANGUAGES:
            value = english if language == "en" else prefix + english
            db.add(MessageText(
                message_id=message.id,
                language=language,
                text_value=value,
                septets=septets(value),
            ))
        added += 1

    consent_added = 0
    if not db.query(ConsentText).filter_by(code=CONSENT_CODE, version=1).one_or_none():
        db.add(ConsentText(
            code=CONSENT_CODE,
            version=1,
            message_code=CONSENT_MESSAGE_CODE,
            status="approved",
            approved_by=PROD_DEMO_APPROVER,
            approved_at=now,
        ))
        consent_added = 1

    db.commit()
    if short_used:
        print(f"shortened marker on {len(short_used)} record(s) to stay inside "
              f"the channel budget: {', '.join(sorted(short_used))}")
    return added, consent_added


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument(
        "--target-is-production",
        action="store_true",
        help="Required acknowledgement that this writes to a shared database.",
    )
    parser.add_argument("--dry-run", action="store_true")
    args, _rest = parser.parse_known_args(argv)

    url = os.getenv("DATABASE_URL", "") or ""
    host = urlparse(url).hostname or "(sqlite / unset)"
    print(f"target host: {host}")
    print(f"target db  : {(urlparse(url).path or '').lstrip('/') or '(sqlite)'}")

    problems = check_all()
    if problems:
        print("\nREFUSED: content failed its own checks:\n  " + "\n  ".join(problems),
              file=sys.stderr)
        return 2
    print(f"content    : {len(_demo_content.all_records())} messages, "
          f"{len(LANGUAGES)} languages, all GSM 03.38 and inside budget")

    if args.dry_run:
        print("\ndry run: nothing written.")
        return 0

    if not _demo_guard._is_local(url) and not args.target_is_production:
        print("\nREFUSED: that host is not local. Pass --target-is-production "
              "and the override phrase if you mean it.", file=sys.stderr)
        return 2

    # Same override phrase as every other script that writes outside
    # localhost, so there is one thing to learn and no new escape hatch.
    _demo_guard.refuse_unless_local("load_prod_demo_content.py")

    from database import get_fresh_session

    db = get_fresh_session()
    try:
        messages, consents = insert(db, datetime.now(timezone.utc).replace(tzinfo=None))
    finally:
        db.close()

    print(f"\nwrote      : {messages} message(s), {consents} consent text(s)")
    print(f"marker     : area = {DEMO_AREA!r}")
    print("pilot gate : scripts/pilot_readiness.py now FAILS until these rows go.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
