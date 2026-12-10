"""The screening simulator, served locally. Not part of the production API.

    python tools/demo/demo_server.py          # http://127.0.0.1:8090

Deliberately a separate process from `backend/main.py`. The demonstration
needs a page that renders the instrument and scores answers, and the obvious
way to get one is to add a route to the API -- which would then exist in
production, mounted, for the rest of the project's life. This is a 150-line
local server instead, bound to loopback, that no deployment starts.

**It runs the real rules engine.** `services.rules_engine.classify()`, the
same function `POST /api/v2/screenings` calls, over the instrument read from
the local database. There is no second scoring implementation to drift -- the
lesson from the three-way divergence that took until 9 December to close.

**It shows clinical labels, not patient wording.** The instrument carries
`label_message_code`, and the content store holds no approved text, so the
page shows the Clinical Lead's own `clinical_label` and option values with the
caption "Patient wording pending approval in English, Shona and Ndebele".
That is the honest thing to put in front of a ministry: the clinical logic is
approved and auditable, the words a worker will read are not written yet, and
the system refuses to invent them.

Previous answers come from the local database, so the deterioration
escalation shown is computed against that person's real seeded history rather
than being faked for the demonstration.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

HERE = pathlib.Path(__file__).resolve().parent
BACKEND = HERE.parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

PORT = 8090
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def _refuse_unless_local() -> str:
    url = os.environ.get("DATABASE_URL", "")
    if not url:
        raise SystemExit(
            "DATABASE_URL is not set. Start the environment first:\n"
            "  python backend/scripts/run_demo_local.py"
        )
    if not any(host in url for host in LOCAL_HOSTS):
        raise SystemExit(
            f"refusing: DATABASE_URL does not point at a local host.\n"
            f"  target: {url.split('@')[-1]}\n"
            "The simulator reads and displays screening records. It runs "
            "against a laptop, never against production."
        )
    return url.split("@")[-1]


def _instrument(db) -> dict:
    from services import instrument_store

    return instrument_store.read_active(db, "SILICA-ASM")


def _people(db) -> list[dict]:
    from sqlalchemy import select

    from db_models import Person, ScreeningSession

    out = []
    for person in db.scalars(
        select(Person).where(Person.participant_code.like("DEMO%")).order_by(Person.participant_code)
    ).all():
        sessions = db.scalars(
            select(ScreeningSession)
            .where(ScreeningSession.person_id == person.id)
            .order_by(ScreeningSession.started_at)
        ).all()
        out.append({
            "participant_code": person.participant_code,
            "sessions": len(sessions),
        })
    return out


def _previous_answers(db, participant_code: str) -> dict:
    """The person's most recent completed session's answers, for trajectory."""
    from sqlalchemy import select

    from db_models import Person, ScreeningAnswer, ScreeningSession

    person = db.scalar(select(Person).where(Person.participant_code == participant_code))
    if person is None:
        return {}
    session = db.scalar(
        select(ScreeningSession)
        .where(ScreeningSession.person_id == person.id)
        .order_by(ScreeningSession.started_at.desc())
        .limit(1)
    )
    if session is None:
        return {}
    rows = db.scalars(
        select(ScreeningAnswer).where(ScreeningAnswer.session_id == session.id)
    ).all()
    return {r.question_code: r.answer_value for r in rows}


def _score(payload: dict) -> dict:
    import database
    from services import rules_engine
    from services.rules_engine import Screening

    db = database.get_fresh_session()
    try:
        instrument = _instrument(db)
        previous = (
            _previous_answers(db, payload["participant_code"])
            if payload.get("participant_code")
            else {}
        )
        results = rules_engine.classify(
            instrument,
            Screening(
                answers=payload["answers"],
                channel=payload.get("channel", "app"),
                previous_answers=previous or None,
            ),
        )
    finally:
        db.close()

    LEVEL = {"GREEN": 1, "YELLOW": 2, "ORANGE": 3, "RED": 4}
    ACTION = {
        "GREEN": "Reinforce dust control and respirator use. Re-screen in 12 months.",
        "YELLOW": "Targeted education. Re-screen in 3 months.",
        "ORANGE": "Referral to a facility within 14 days, with a reminder cascade.",
        "RED": "Urgent referral within 48 hours, actively tracked.",
    }
    out = []
    for r in results:
        deterioration = r.deterioration
        out.append({
            "condition": r.condition,
            "tier": r.tier,
            "level": LEVEL[r.tier],
            "action": ACTION[r.tier],
            "scored_tier": r.scored_tier,
            "scored_level": LEVEL[r.scored_tier],
            "tier_rule": r.tier_rule_label,
            "override_fired": r.override_fired,
            "override_rule_codes": list(r.override_rule_codes or ()),
            "provenance": {
                "instrument_code": r.instrument_code,
                "instrument_version": r.instrument_version,
                "ruleset_version": f"{r.instrument_code}-v{r.instrument_version}",
                "method": r.method,
            },
            "deterioration": {
                "compared": bool(deterioration and deterioration.compared),
                "changed": bool(deterioration and deterioration.changed),
                "worsened_codes": list(deterioration.worsened_codes) if deterioration else [],
                "summary": deterioration.summary if deterioration else "",
            },
            "previous_answers": previous,
        })
    return {"results": out}


class Handler(BaseHTTPRequestHandler):
    def _send(self, code: int, body: bytes, content_type: str) -> None:
        self.send_response(code)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:                                 # noqa: N802
        if self.path in ("/", "/index.html", "/simulator.html"):
            self._send(200, (HERE / "simulator.html").read_bytes(), "text/html; charset=utf-8")
            return
        if self.path == "/api/instrument":
            import database

            db = database.get_fresh_session()
            try:
                body = json.dumps(_instrument(db)).encode()
            finally:
                db.close()
            self._send(200, body, "application/json")
            return
        if self.path == "/api/people":
            import database

            db = database.get_fresh_session()
            try:
                body = json.dumps(_people(db)).encode()
            finally:
                db.close()
            self._send(200, body, "application/json")
            return
        self._send(404, b"not found", "text/plain")

    def do_POST(self) -> None:                                # noqa: N802
        if self.path != "/api/score":
            self._send(404, b"not found", "text/plain")
            return
        length = int(self.headers.get("Content-Length", 0))
        payload = json.loads(self.rfile.read(length) or b"{}")
        try:
            body = json.dumps(_score(payload)).encode()
        except Exception as exc:                              # noqa: BLE001
            body = json.dumps({"error": f"{type(exc).__name__}: {exc}"}).encode()
            self._send(400, body, "application/json")
            return
        self._send(200, body, "application/json")

    def log_message(self, *args) -> None:                     # quieter console
        pass


def main() -> int:
    target = _refuse_unless_local()
    print(f"database  : {target}")
    print(f"simulator : http://127.0.0.1:{PORT}")
    print("            (local only, not mounted in the production API)")
    ThreadingHTTPServer(("127.0.0.1", PORT), Handler).serve_forever()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
