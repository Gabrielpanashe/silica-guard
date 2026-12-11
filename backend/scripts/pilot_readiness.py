"""Refuse to call a database pilot-ready while demonstration content is in it.

    python scripts/pilot_readiness.py            # exit 0 = ready, 1 = not ready

Run it against whatever `DATABASE_URL` names. It is a read-only check and
changes nothing.

WHY THIS EXISTS
---------------
On 11 December 2026 demonstration wording was deliberately written into
production for the Ministry of Health and Child Care demonstration: English
drafted by an engineer and recorded as Clinical-Lead-approved on the team
lead's authority, with the Shona and Ndebele fields holding the English
labelled as awaiting translation. That was a defensible call for one
demonstration and it is indefensible for a pilot, because
`content_store.render()` serves a row marked `approved` to a real worker and
cannot tell demonstration wording from reviewed wording.

`tests/test_demo_content_is_local_only.py` already said the LOCAL fixture may
live only on localhost. That rule could not help here: production content is
not the local fixture, and the suite cannot reach production anyway. So this
check is the control that covers the case the other one could not, and it is
deliberately the stricter of the two -- it fails on ANY demonstration marker,
in ANY database, including production.

It is a gate, not a report. `CLAUDE.md`'s pre-pilot checklist
(`docs/SECURITY.md`) should not be signed while this exits non-zero.

WHAT MAKES IT GO GREEN
----------------------
Deleting the demonstration rows and loading reviewed three-language wording
authored by the Clinical Lead. Nothing else. Editing this file to pass is the
one change that would make it worthless -- if it ever needs an exception,
the exception belongs in the pull request that removes the content.
"""

from __future__ import annotations

import pathlib
import sys
from urllib.parse import urlparse

BACKEND = pathlib.Path(__file__).resolve().parent.parent
sys.path.insert(0, str(BACKEND))

from dotenv import load_dotenv                                       # noqa: E402

load_dotenv(BACKEND / ".env")

import os                                                            # noqa: E402

#: Every marker that means "this row is demonstration content". Substring
#: match on `approved_by`, exact match on `area`. Additive by design: a new
#: demonstration loader adds its marker here in the same pull request.
APPROVER_MARKERS = (
    "LOCAL DEMO FIXTURE",
    "DEMONSTRATION CONTENT",
    "DEMONSTRATION ONLY",
)

AREA_MARKERS = (
    "demo",
    "demonstration-2026-12-11",
)

#: Text that must never appear in a string a worker could be shown.
TEXT_MARKERS = (
    "DEMONSTRATION ONLY",
    "DEMO, TRANSLATION PENDING",
    "TRANSLATION PENDING",
)


def findings() -> list[str]:
    """Everything that disqualifies this database from holding real screenings."""
    from sqlalchemy import or_, select

    from database import get_fresh_session
    from db_models import ConsentText, Message, MessageText

    out: list[str] = []
    db = get_fresh_session()
    try:
        approver_clauses = [Message.approved_by.contains(m) for m in APPROVER_MARKERS]
        area_clauses = [Message.area == m for m in AREA_MARKERS]
        messages = db.scalars(
            select(Message).where(or_(*approver_clauses, *area_clauses))
        ).all()
        if messages:
            out.append(
                f"{len(messages)} message(s) are demonstration content and marked "
                f"`approved`, so content_store.render() would serve them to a "
                f"worker. Codes: {', '.join(sorted(m.code for m in messages)[:6])}"
                + (" ..." if len(messages) > 6 else "")
            )

        text_clauses = [MessageText.text_value.contains(m) for m in TEXT_MARKERS]
        texts = db.scalars(select(MessageText).where(or_(*text_clauses))).all()
        if texts:
            langs = sorted({t.language for t in texts})
            out.append(
                f"{len(texts)} message_text row(s) carry a demonstration or "
                f"untranslated marker in their wording (languages: "
                f"{', '.join(langs)}). No worker may be shown these."
            )

        consent_clauses = [ConsentText.approved_by.contains(m) for m in APPROVER_MARKERS]
        consents = db.scalars(select(ConsentText).where(or_(*consent_clauses))).all()
        if consents:
            out.append(
                f"{len(consents)} consent text(s) are demonstration content. "
                f"Consent cannot be taken against wording nobody reviewed: "
                f"{', '.join(f'{c.code} v{c.version}' for c in consents)}"
            )
    finally:
        db.close()
    return out


def main() -> int:
    url = os.getenv("DATABASE_URL", "") or ""
    host = urlparse(url).hostname or "(sqlite / unset)"
    print(f"pilot readiness check")
    print(f"target host: {host}")
    print()

    problems = findings()
    if not problems:
        print("READY: no demonstration content found.")
        print("(This check covers content only. The full pre-pilot checklist "
              "is in docs/SECURITY.md.)")
        return 0

    print("NOT READY. Demonstration content is present:")
    for p in problems:
        print(f"  * {p}")
    print()
    print("No real screening may be taken against this database until these "
          "rows are replaced with reviewed three-language wording authored by "
          "the Clinical Lead.")
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
