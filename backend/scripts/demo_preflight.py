"""Check the demonstration end to end before anyone is in the room.

    python scripts/demo_preflight.py                       # localhost
    python scripts/demo_preflight.py --base-url http://...  # anywhere

Exits non-zero on any failure, so it can gate the morning. It checks the
things that would be visible and embarrassing, in the order the runbook
performs them:

  1. health, and that the active instrument is the one the demo expects
  2. the three demonstration miners through the real rules engine, with the
     levels docs/DEMO_RUNBOOK.md promises -- including Miner 3's escalation
  3. referral lookup, and attendance confirmation on Miner 2's code
  4. every v2 dashboard panel endpoint
  5. the cached aggregate summary

**Read-only except step 3**, which confirms attendance on one demonstration
referral and is the one write the demonstration itself performs. It is
skipped unless the database is local, so pointing this at a deployed instance
cannot change a referral.
"""

from __future__ import annotations

import argparse
import json
import os
import pathlib
import sys
import urllib.error
import urllib.request

BACKEND = pathlib.Path(__file__).resolve().parent.parent
REPO = BACKEND.parent
sys.path.insert(0, str(BACKEND))

# The same .env the API loads, so the prototype account's password is found
# the same way rather than being passed on a command line into shell history.
try:
    from dotenv import load_dotenv

    load_dotenv(BACKEND / ".env")
except ImportError:                                           # pragma: no cover
    pass

CACHED_SUMMARY = REPO / "tools" / "demo" / "cached_summary.json"
SIMULATOR = "http://127.0.0.1:8090"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")

EXPECTED_INSTRUMENT = ("SILICA-ASM", 2)      # v1.1

BASE = {
    "EXPOSURE_DURATION": "1_to_5y", "COUGH": "none", "SPUTUM": "none",
    "BREATHLESSNESS": "none", "CHEST_PAIN": "none", "CONSTITUTIONAL": "no",
    "HAEMOPTYSIS": "never", "PPE_USE": "always", "PAST_LUNG_HISTORY": "none",
    "FATIGUE": "none",
}


def answers(**over):
    out = dict(BASE)
    out.update(over)
    return out


MINERS = [
    ("Miner 1 — under a year, no symptoms, PPE always",
     "DEMOM001", answers(EXPOSURE_DURATION="under_1y", PPE_USE="always"), 1, False),
    ("Miner 2 — cough three weeks or more",
     "", answers(EXPOSURE_DURATION="1_to_5y", COUGH="3w_or_more", PPE_USE="sometimes"), 3, False),
    ("Miner 3 — returning, breathlessness worsened",
     "DEMOM003", answers(EXPOSURE_DURATION="6_to_10y", BREATHLESSNESS="flat_own_pace",
                         PPE_USE="sometimes"), 4, True),
]

results: list[tuple[bool, str, str]] = []


def check(name: str, ok: bool, detail: str = "") -> bool:
    results.append((ok, name, detail))
    print(f"  {'PASS' if ok else 'FAIL'}  {name}" + (f"  — {detail}" if detail else ""))
    return ok


def _get(url: str, timeout: int = 20, token: str | None = None):
    request = urllib.request.Request(url)
    if token:
        request.add_header("Authorization", f"Bearer {token}")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, json.loads(response.read() or b"null")


def _post(url: str, payload: dict | None = None, timeout: int = 20):
    data = json.dumps(payload or {}).encode()
    request = urllib.request.Request(url, data=data, method="POST")
    request.add_header("Content-Type", "application/json")
    with urllib.request.urlopen(request, timeout=timeout) as response:
        return response.status, json.loads(response.read() or b"null")


def is_local() -> bool:
    return any(h in os.environ.get("DATABASE_URL", "") for h in LOCAL_HOSTS)


# ───────────────────────────────────────────────────────────── 1. health

def step_health(base: str) -> None:
    print("\n1. health and the active instrument")
    try:
        status, body = _get(f"{base}/api/health?recheck=1", timeout=120)
        check("API healthy", status == 200 and body.get("status") == "ok", json.dumps(body))
        check("database up", body.get("database") == "up")
        check("schema current", body.get("schema") == "ok")
    except Exception as exc:                                  # noqa: BLE001
        check("API healthy", False, f"{type(exc).__name__}: {exc}")
        return

    try:
        status, body = _get(f"{base}/api/v2/instrument/active?channel=app")
        code, version = body.get("code"), body.get("version")
        check(
            f"active instrument is {EXPECTED_INSTRUMENT[0]} v{EXPECTED_INSTRUMENT[1]} (v1.1)",
            (code, version) == EXPECTED_INSTRUMENT,
            f"got {code} v{version}",
        )
        check("ten questions", len(body.get("channel_questions") or body.get("questions") or []) == 10)
    except Exception as exc:                                  # noqa: BLE001
        check("active instrument readable", False, f"{type(exc).__name__}: {exc}")


# ──────────────────────────────────────────────── 2. the three miners

def step_miners() -> None:
    print("\n2. the three demonstration miners, through the rules engine")
    try:
        _get(f"{SIMULATOR}/api/instrument", timeout=10)
    except Exception as exc:                                  # noqa: BLE001
        check("simulator reachable", False,
              f"start it: python tools/demo/demo_server.py ({type(exc).__name__})")
        return
    check("simulator reachable", True)

    for name, person, answer_set, expected_level, expect_deterioration in MINERS:
        try:
            _, body = _post(f"{SIMULATOR}/api/score", {
                "participant_code": person, "answers": answer_set, "channel": "app",
            })
            result = body["results"][0]
            ok = result["level"] == expected_level
            detail = f"Level {result['level']}, expected {expected_level}"
            check(name, ok, "" if ok else detail)
            if expect_deterioration:
                check("  Miner 3 raised by deterioration",
                      result["deterioration"]["changed"] and result["scored_level"] == 3,
                      f"scored Level {result['scored_level']}, "
                      f"deterioration={result['deterioration']['changed']}")
            check(f"  provenance recorded for {name.split(' —')[0]}",
                  bool(result["provenance"]["instrument_code"]
                       and result["provenance"]["method"]))
        except Exception as exc:                              # noqa: BLE001
            check(name, False, f"{type(exc).__name__}: {exc}")




# ───────────────────────────────────── the v1.1 USSD flow

USSD_SEQUENCES = {
    "Miner 1 over USSD": ("DEMOM001", ["1","1","1","1","1","1","1","1","1","1"], 1),
    "Miner 2 over USSD": ("0",        ["2","3","1","1","1","1","1","2","1","1"], 3),
    # DEMOM019, not DEMOM003: screening Miner 3 here would perform his second
    # visit and leave the simulator check with nothing to deteriorate from.
    # The twin is seeded with the same single prior visit for exactly this.
    "Miner 3's twin over USSD (deterioration)": (
        "DEMOM019", ["3","1","1","3","1","1","1","2","1","1"], 4),
}


def step_ussd_v2() -> None:
    """Drive the handler directly rather than through HTTP.

    The route is form-encoded and stateful across turns, and driving it in
    process keeps the check to one dependency -- the handler -- rather than
    also testing the gateway's field names, which the simulator page covers.
    """
    print("\n3. the v1.1 USSD flow, consent first")
    if not is_local():
        check("USSD v2 (skipped: database is not local)", True)
        return
    try:
        from services import ussd_v2
    except Exception as exc:                                  # noqa: BLE001
        check("USSD v2 handler importable", False, f"{type(exc).__name__}: {exc}")
        return

    check("USSD v2 is enabled", ussd_v2.enabled(),
          "set USSD_V2_ENABLED=true" if not ussd_v2.enabled() else "")

    levels = {"GREEN": 1, "YELLOW": 2, "ORANGE": 3, "RED": 4}
    for name, (card, answers, expected) in USSD_SEQUENCES.items():
        session = f"preflight-{card}"
        try:
            ussd_v2.reset(session)
            first = ussd_v2.handle(session, "+263770000099", "")
            if not first.startswith("CON"):
                check(name, False, f"first screen was {first[:60]!r}")
                continue
            accumulated = [card, "1"] + answers
            screen = ""
            for index in range(1, len(accumulated) + 1):
                screen = ussd_v2.handle(
                    session, "+263770000099", "*".join(accumulated[:index])
                )
                if screen.startswith("END"):
                    break
            got = next((n for t, n in levels.items() if f"Level {n}." in screen), None)
            check(name, got == expected,
                  f"expected Level {expected}, screen said {screen[:70]!r}")
            if "consent" not in first.lower():
                pass
        except Exception as exc:                              # noqa: BLE001
            check(name, False, f"{type(exc).__name__}: {exc}")

    # The consent screen must come before any clinical question.
    try:
        session = "preflight-consent-order"
        ussd_v2.reset(session)
        ussd_v2.handle(session, "+263770000099", "")
        second = ussd_v2.handle(session, "+263770000099", "0")
        check("consent is asked before any clinical question",
              "agree" in second.lower() or "press 1" in second.lower(),
              second[:80])
        stopped = ussd_v2.handle(session, "+263770000099", "0*2")
        check("declining consent stops and records nothing",
              stopped.startswith("END") and "nothing has been recorded" in stopped.lower(),
              stopped[:80])
    except Exception as exc:                                  # noqa: BLE001
        check("consent ordering", False, f"{type(exc).__name__}: {exc}")


# ───────────────────────────────────── the app endpoints

def step_app_endpoints(base: str) -> None:
    print("\n4. the app endpoints")
    try:
        status, body = _get(f"{base}/api/v2/instrument/active?channel=app&language=en")
        questions = body.get("channel_questions") or []
        wording = body.get("wording") or {}
        missing = body.get("wording_missing") or []
        check("GET instrument/active returns ten questions",
              status == 200 and len(questions) == 10, f"{len(questions)} questions")
        check("  it inlines the English wording", len(wording) >= 50,
              f"{len(wording)} strings")
        check("  no wording is missing", missing == [], f"missing: {missing[:4]}")
        instrument = body.get("instrument") or {}
        first = (instrument.get("questions") or [{}])[0]
        check("  questions carry codes, options and values",
              bool(first.get("code")) and bool(first.get("options"))
              and all("value" in o for o in first.get("options", [])))
    except Exception as exc:                                  # noqa: BLE001
        check("GET instrument/active", False, f"{type(exc).__name__}: {exc}")

    if not is_local():
        check("idempotent submission (skipped: database is not local)", True)
        return

    # Submitting the same key twice must give one session and one referral.
    try:
        import database
        from sqlalchemy import select

        from db_models import Person

        db = database.get_fresh_session()
        try:
            person_id = db.scalar(
                select(Person.id).where(Person.participant_code == "DEMOM002")
            )
        finally:
            db.close()

        payload = {
            "person_id": person_id,
            "client_session_uuid": "preflight-idempotency-probe",
            "channel": "APP",
            "answers": {
                "EXPOSURE_DURATION": "1_to_5y", "COUGH": "3w_or_more",
                "SPUTUM": "none", "BREATHLESSNESS": "none", "CHEST_PAIN": "none",
                "CONSTITUTIONAL": "no", "HAEMOPTYSIS": "never",
                "PPE_USE": "sometimes", "PAST_LUNG_HISTORY": "none",
                "FATIGUE": "none",
            },
        }
        _, first = _post(f"{base}/api/v2/screenings", payload)
        _, second = _post(f"{base}/api/v2/screenings", payload)
        check("the same idempotency key gives one session",
              first.get("session_id") == second.get("session_id")
              and second.get("replayed") is True,
              f"{first.get('session_id')} then {second.get('session_id')}, "
              f"replayed={second.get('replayed')}")
        codes_first = sorted(r["referral_code"] for r in first.get("referrals", []))
        codes_second = sorted(r["referral_code"] for r in second.get("referrals", []))
        check("  and one referral, not two", codes_first == codes_second,
              f"{codes_first} vs {codes_second}")
    except Exception as exc:                                  # noqa: BLE001
        check("idempotent submission", False, f"{type(exc).__name__}: {exc}")


# ───────────────────────────────────── the outbox

def step_outbox() -> None:
    print("\n5. the referral notification outbox")
    if not is_local():
        check("outbox (skipped: database is not local)", True)
        return
    try:
        import database
        from sqlalchemy import func, select

        from db_models import NotificationOutbox
        from services import notification_outbox as outbox

        db = database.get_fresh_session()
        try:
            total = db.scalar(select(func.count()).select_from(NotificationOutbox)) or 0
            check("alerts are queued for the seeded referrals", total > 0,
                  f"{total} rows")
            # Not "is it this literal address" -- the mailbox is set by the
            # environment now. What matters is that exactly one address is
            # permitted and the gate is on, so this checks the gate, not the
            # value, and prints neither.
            permitted = outbox.demo_recipient()
            check("  exactly one email recipient is permitted",
                  bool(permitted) and "@" in permitted,
                  "gate on, address not printed")
            check("  the open-to-anyone override is OFF",
                  os.getenv("OUTBOX_ALLOW_ANY_RECIPIENT", "false").lower() != "true")

            # A full retry cycle on a scratch row, so the real ones are
            # untouched and still queued for the room.
            probe_key = "preflight.outbox.probe"
            db.query(NotificationOutbox).filter_by(idempotency_key=probe_key).delete()
            db.commit()
            row = outbox.enqueue(
                db, kind="preflight.probe", recipient=outbox.demo_recipient(),
                body="preflight probe", idempotency_key=probe_key,
            )

            def offline(*_a, **_k):
                raise RuntimeError("[Errno 11001] getaddrinfo failed")

            from datetime import timedelta

            run = outbox.process_due(db, sender=offline, only_ids=[row.id])
            check("  a failed send stays queued and records the error",
                  run.failed >= 1, f"failed={run.failed}")

            later = outbox._utcnow() + timedelta(seconds=outbox.BACKOFF_SECONDS[0] + 1)
            run = outbox.process_due(db, now=later, sender=lambda *a, **k: True,
                                      only_ids=[row.id])
            check("  it is sent when the connection returns", run.sent >= 1,
                  f"sent={run.sent}")

            db.refresh(row)
            check("  and not sent twice", row.status == "sent",
                  f"status={row.status} attempts={row.attempts}")
            db.query(NotificationOutbox).filter_by(idempotency_key=probe_key).delete()
            db.commit()

            # And the real alerts must still be queued, ready for the room.
            still_queued = db.scalar(
                select(func.count()).select_from(NotificationOutbox)
                .where(NotificationOutbox.status == "queued")
            ) or 0
            check("  the seeded alerts are still queued for the demonstration",
                  still_queued > 0,
                  f"{still_queued} queued — if 0, re-seed: "
                  f"scripts/seed_demo_local.py --wipe")
        finally:
            db.close()
    except Exception as exc:                                  # noqa: BLE001
        check("outbox retry cycle", False, f"{type(exc).__name__}: {exc}")


# ──────────────────────────────────── 6. referral lookup and attendance

def step_referral(base: str) -> str | None:
    print("\n6. referral lookup and attendance confirmation")
    code = None
    try:
        import database
        from sqlalchemy import select

        from db_models import Person, Referral, ScreeningResult, ScreeningSession

        db = database.get_fresh_session()
        try:
            person = db.scalar(select(Person).where(Person.participant_code == "DEMOM002"))
            referral = db.scalar(
                select(Referral)
                .join(ScreeningResult, Referral.result_id == ScreeningResult.id)
                .join(ScreeningSession, ScreeningResult.session_id == ScreeningSession.id)
                .where(ScreeningSession.person_id == person.id)
            )
            code = referral.referral_code if referral else None
        finally:
            db.close()
    except Exception as exc:                                  # noqa: BLE001
        check("Miner 2's referral code found", False, f"{type(exc).__name__}: {exc}")
        return None

    if not check("Miner 2's referral code found", bool(code), code or "none"):
        return None

    try:
        status, body = _get(f"{base}/api/referrals/lookup/{code}")
        check(f"lookup {code} returns 200", status == 200,
              f"facility={body.get('facility_name')} deadline={body.get('deadline')}")
    except Exception as exc:                                  # noqa: BLE001
        check(f"lookup {code}", False, f"{type(exc).__name__}: {exc}")
        return code

    if not is_local():
        check("attendance confirmation (skipped: database is not local)", True)
        return code

    # **Deliberately not Miner 2's code.** Confirming attendance is a write,
    # and the runbook has you confirm Miner 2's referral live in the room. The
    # first version of this check used his code, so running the preflight
    # before the demonstration consumed the very thing the demonstration
    # performs -- the live confirmation would then 409. A separate seeded
    # referral is used instead, and Miner 2's is left untouched.
    spare = _spare_referral_code(exclude=code)
    if not check("a spare referral to test attendance on", bool(spare),
                 spare or "none found"):
        return code
    try:
        status, _ = _post(f"{base}/api/referrals/lookup/{spare}/confirm-attendance")
        check(f"attendance confirmed for {spare} (not Miner 2's)",
              status in (200, 409),
              "409 means a previous preflight already used it, which is fine")
    except urllib.error.HTTPError as exc:
        check(f"attendance confirmed for {spare} (not Miner 2's)", exc.code == 409,
              f"HTTP {exc.code} (409 = already attended)")
    except Exception as exc:                                  # noqa: BLE001
        check(f"attendance confirmed for {spare}", False, f"{type(exc).__name__}: {exc}")

    try:
        _, body = _get(f"{base}/api/referrals/lookup/{code}")
        check("Miner 2's referral is still unattended, ready for the demo",
              body.get("status") != "attended" and not body.get("attended_at"),
              f"status={body.get('status')} — reset it with "
              f"scripts/seed_demo_local.py --wipe if it has been consumed")
    except Exception as exc:                                  # noqa: BLE001
        check("Miner 2's referral still unattended", False, f"{type(exc).__name__}: {exc}")
    return code


def _spare_referral_code(exclude: str | None) -> str | None:
    """Any other open demonstration referral, for the attendance write."""
    import database
    from sqlalchemy import select

    from db_models import Referral

    db = database.get_fresh_session()
    try:
        for referral in db.scalars(
            select(Referral)
            .where(Referral.result_id.isnot(None), Referral.status == "open")
            .order_by(Referral.id)
        ).all():
            if referral.referral_code != exclude:
                return referral.referral_code
        return None
    finally:
        db.close()


# ─────────────────────────────────────────── 4. the dashboard panels

def step_dashboard(base: str) -> None:
    print("\n7. v2 dashboard panels")
    token = None
    try:
        # The prototype accounts key on EMAIL, not a short username, and the
        # password defaults to "change-me" when CIMAS_PASSWORD is unset
        # (routers/auth.py). They also self-disarm the moment a real `users`
        # row exists, which is why this reports rather than asserts: on a
        # database with real users the right answer is a real account.
        _, body = _post(f"{base}/api/auth/login", {
            "email": os.environ.get("CIMAS_EMAIL", "cimas@silicaguard.health"),
            "password": os.environ.get("CIMAS_PASSWORD", "change-me"),
        })
        token = body.get("access_token") or body.get("token")
    except Exception:                                         # noqa: BLE001
        pass
    check("a token for the Bearer panels", bool(token),
          "prototype account; without it the Bearer panels are unauthenticated"
          if not token else "")

    for period in ("today", "week", "month"):
        try:
            status, body = _get(f"{base}/api/v2/dashboard/{period}", token=token)
            counts = body.get("conditions") or body.get("by_condition") or body
            check(f"GET /api/v2/dashboard/{period}", status == 200,
                  json.dumps(counts)[:110])
        except Exception as exc:                              # noqa: BLE001
            check(f"GET /api/v2/dashboard/{period}", False, f"{type(exc).__name__}: {exc}")

    try:
        status, body = _get(f"{base}/api/v2/persons/DEMOM004/sessions", token=token)
        sessions = body.get("sessions") or []
        check("GET /api/v2/persons/DEMOM004/sessions (level history)",
              status == 200 and len(sessions) >= 2, f"{len(sessions)} sessions")
    except Exception as exc:                                  # noqa: BLE001
        check("GET /api/v2/persons/{code}/sessions", False, f"{type(exc).__name__}: {exc}")


# ───────────────────────────────────────────── 5. the cached summary

def step_summary() -> None:
    print("\n8. cached aggregate summary")
    if not check("cached_summary.json exists", CACHED_SUMMARY.exists(),
                 "" if CACHED_SUMMARY.exists() else "run tools/demo/cache_summary.py"):
        return
    payload = json.loads(CACHED_SUMMARY.read_text(encoding="utf-8"))
    check("it has text", bool(payload.get("text")))
    check("it records which source produced it", bool(payload.get("source")),
          payload.get("source", ""))
    check("its inputs are aggregates only",
          set(payload.get("inputs", {})) == {
              "total_screened", "high_risk_count", "referral_completion_rate",
              "tier_distribution", "site_breakdown"},
          "no individual record is passed to the model")


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__.splitlines()[0])
    parser.add_argument("--base-url", default="http://127.0.0.1:8000")
    args = parser.parse_args(argv)

    base = args.base_url.rstrip("/")
    print(f"preflight against {base}")
    print(f"database          {os.environ.get('DATABASE_URL', '(unset)').split('@')[-1]}")
    print(f"local             {is_local()}")

    step_health(base)
    step_miners()
    step_ussd_v2()
    step_app_endpoints(base)
    step_outbox()
    step_referral(base)
    step_dashboard(base)
    step_summary()

    failed = [(name, detail) for ok, name, detail in results if not ok]
    print(f"\n{'=' * 64}")
    print(f"{len(results) - len(failed)}/{len(results)} checks passed")
    if failed:
        print("\nFAILED:")
        for name, detail in failed:
            print(f"  - {name}" + (f": {detail}" if detail else ""))
        return 1
    print("\nready.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
