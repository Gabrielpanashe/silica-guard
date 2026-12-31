import logging
import os
from contextlib import asynccontextmanager
from pathlib import Path

from dotenv import load_dotenv

load_dotenv()
logging.basicConfig(level=logging.INFO)

from apscheduler.schedulers.background import BackgroundScheduler
from fastapi import FastAPI
from fastapi.middleware.cors import CORSMiddleware
from fastapi.middleware.gzip import GZipMiddleware
from fastapi.responses import FileResponse

from database import database_reachable, init_db, log_schema_drift, missing_schema
from routers import (
    admin,
    auth,
    consents,
    content,
    dashboard_v2,
    dashboard,
    education,
    facilities,
    instruments,
    mines,
    outreach,
    outreach_v2,
    persons,
    referral_lookup,
    screening,
    screenings_v2,
    ussd,
    workers,
)
from services.db_keepalive import run_scheduled_keepalive
from services.outreach import run_scheduled_outreach
from services.referral_cascade import run_scheduled_cascade
from services.referral_cascade_v2 import run_scheduled as run_scheduled_cascade_v2

logger = logging.getLogger("silicaguard.main")

scheduler: BackgroundScheduler | None = None

#: Schema gaps found at boot, so `/api/health` can report them without
#: inspecting thirty-five tables on every call — this endpoint is also what
#: wakes a sleeping free-tier instance, and a slow health check is a worse
#: problem than a stale one. Drift only changes when a migration runs, which
#: needs a restart or a deliberate action; `?recheck=1` forces a fresh look.
schema_gaps: dict[str, list[str]] = {}


@asynccontextmanager
async def lifespan(app: FastAPI):
    global scheduler
    # A database that is down must not take the whole API down with it.
    # 11 September 2026: the free-tier Supabase project auto-paused after 7
    # idle days (Render had slept, so services/db_keepalive.py stopped
    # pinging it), init_db() raised here, startup never completed, and
    # Render marked the deploy `update_failed` — so there was no instance
    # serving anything at all, not even /api/health, and nothing to tell
    # anyone from outside whether the API or the database was the problem.
    # Boot degraded instead: /api/health still answers (reporting the
    # database as down) and DB-backed routes return a clean 503 from
    # database.get_db(). The service then recovers on its own the moment
    # the database comes back — no redeploy needed.
    db_ready = False
    try:
        init_db()
        db_ready = True
    except Exception:
        logger.exception(
            "init_db() failed — starting in degraded mode. /api/health will "
            "report database=down and DB-backed routes will return 503 until "
            "the database is reachable again."
        )

    # Render's free tier has no persistent disk — the SQLite file resets on
    # every redeploy and likely every sleep/wake cycle. Rather than silently
    # deploy with an empty, unseeded DB, re-run the same reproducible demo
    # dataset used locally (backend/scripts/seed_demo_data.py) on every boot
    # when this is explicitly turned on. Off by default — this wipes and
    # reseeds every table the script owns, so it must never run against a
    # real deployment carrying real screenings. Confirmed decision (6 August
    # 2026): accept ephemeral storage for the 11 August demo rather than pay
    # for a persistent disk or migrate to Postgres this close to feature
    # freeze — see CLAUDE.md's sprint status for the full reasoning.
    # Schema drift, reported loudly at boot. init_db()'s create_all() creates
    # a missing TABLE and can never add a missing COLUMN to one that already
    # exists, and production does not run `alembic upgrade head` on deploy —
    # so on 2 November 2026 the Phase One merge gave production the new tables
    # and none of the new columns on `referrals` and `screening_answers`,
    # which took down the hospital referral lookup and the dashboard's day
    # numbers with 500s and no signal. One line here, and a field on
    # /api/health, so it is visible from outside without log access.
    global schema_gaps
    if db_ready:
        schema_gaps = log_schema_drift()

    if os.getenv("AUTO_SEED_ON_BOOT", "false").lower() == "true":
        if not db_ready:
            logger.warning("AUTO_SEED_ON_BOOT=true but the database is unreachable — skipping seed")
        else:
            from scripts.seed_demo_data import seed

            seed()
            logger.info("AUTO_SEED_ON_BOOT=true — reseeded demo data on startup")

    # Smart Referral Router reminder/escalation cascade — an in-process
    # background job, not an external cron (Render free tier gives us no
    # cron and this needs no new infrastructure to demo). Disabled under
    # pytest via SCHEDULER_ENABLED=false (set in tests/conftest.py before
    # `import main`), so no test ever starts a background thread. Only runs
    # while this process is awake — Render's free tier sleeps after
    # inactivity, so warm the server before a demo, same as /api/health.
    if os.getenv("SCHEDULER_ENABLED", "true").lower() != "false":
        interval = int(os.getenv("SCHEDULER_INTERVAL_MINUTES", "10"))
        scheduler = BackgroundScheduler()
        scheduler.add_job(run_scheduled_cascade, "interval", minutes=interval, id="referral_cascade")
        # Referrals keyed to a result are chased by their own job. Two jobs
        # rather than one function handling both shapes, because the two
        # compute their timing from different places: v1 from hardcoded
        # windows, v2 from the referral window the instrument states.
        scheduler.add_job(
            run_scheduled_cascade_v2, "interval", minutes=interval,
            id="referral_cascade_v2",
        )
        # Outreach Planner's 3-day/1-day announcement + report-ready cadence —
        # a second job on the SAME scheduler instance/interval, not a second
        # scheduler (see services/outreach.py).
        scheduler.add_job(run_scheduled_outreach, "interval", minutes=interval, id="outreach_announcements")
        # Supabase keep-alive (Step B, 15 August 2026) — see
        # services/db_keepalive.py. A third job on the same scheduler; only
        # matters in production (a free Supabase project pauses after 7 days
        # idle) but harmless to also run locally against SQLite.
        scheduler.add_job(run_scheduled_keepalive, "interval", minutes=interval, id="db_keepalive")
        # The notification outbox. A separate job on the same scheduler, at a
        # tighter interval than the cascade: a referral alert that failed
        # because a mine site had no signal should be retried in minutes, not
        # at the next cascade tick. Safe to run twice and safe to restart --
        # the lease in services/notification_outbox.py is what makes that
        # true, not the scheduler being single-threaded.
        from services.notification_outbox import run_scheduled as run_outbox

        scheduler.add_job(
            run_outbox, "interval",
            seconds=int(os.getenv("OUTBOX_INTERVAL_SECONDS", "60")),
            id="notification_outbox",
        )
        scheduler.start()
        logger.info("Referral cascade + outreach + keep-alive schedulers started (every %s min)", interval)

    yield

    if scheduler is not None:
        scheduler.shutdown(wait=False)
        scheduler = None


app = FastAPI(title="SilicaGuard API", lifespan=lifespan)

# Compress anything over 500 bytes. The two routes a handset must fetch before
# it can screen -- the instrument document and the content catalogue -- are the
# largest the API serves and are almost entirely repeated JSON keys, which is
# the best case for gzip. On a gold-panning area's connection that is the
# difference between a fetch completing and a fetch timing out.
#
# `compresslevel=6` rather than the library default of 9. Nine costs noticeably
# more CPU for a few per cent of size, and this runs on a free-tier instance
# with a fraction of a core that also has to wake from sleep inside the
# request. Six is the usual knee of that curve.
#
# Added ABOVE the CORS block on purpose: `add_middleware` puts the most
# recently added layer outermost, so writing it here leaves CORS outermost and
# keeps gzip from wrapping a CORS rejection.
app.add_middleware(GZipMiddleware, minimum_size=500, compresslevel=6)

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_methods=["*"],
    allow_headers=["*"],
)

app.include_router(screening.router)
app.include_router(auth.router)
app.include_router(dashboard.router)
app.include_router(ussd.router)
app.include_router(workers.router)
app.include_router(outreach.router)
app.include_router(mines.router)
app.include_router(facilities.router)
app.include_router(referral_lookup.router)
app.include_router(education.router)
# First /api/v2 route (§8.4) — the content store, read-only. See
# routers/content.py for why it is unauthenticated and has no write side.
app.include_router(content.router)
# Identity resolution (§8.2) — resolve is unauthenticated for the VHW
# application; everything returning or changing a direct identifier needs a
# token. routers/persons.py documents both, and the gap each leaves.
app.include_router(persons.router)
# Consent (§8.5, §14.2) — recording is unauthenticated for the VHW
# application's consent screen; withdrawal needs a token until the USSD
# opt-out exists. routers/consents.py explains both.
app.include_router(consents.router)
# The v2 screening pipeline (§10.3) and the referral close that makes the
# pilot produce a labelled dataset (§10.4). Deterministic from its first
# commit — no model sits between a set of answers and a tier.
app.include_router(screenings_v2.router)
# Users, roles and the audit trail (§16.3, §16.6). Creating the first user
# is what retires the two prototype environment-variable accounts.
app.include_router(admin.router)
# The v2 read surface the clients need (§5 of the plan): the active
# instrument for a device to interpret offline, a worker's history, and the
# day counted per condition and tier rather than per tier alone.
app.include_router(instruments.router)
app.include_router(dashboard_v2.router)
# Outreach visits with what each produced, completing §5's v2 surface. Read
# only: planning and announcements stay on the v1 routes until the adapter,
# because duplicating a write path is how two of them start disagreeing.
app.include_router(outreach_v2.router)


@app.get("/api/health")
def health(recheck: bool = False):
    # `status` stays "ok" whenever the process is serving — that is what this
    # endpoint has always meant and what warms Render's sleeping free tier
    # before a demo. `database` is additive (11 September 2026): it separates
    # "the API is down" from "the API is up but the database is unreachable",
    # which from outside looked identical during the Supabase pause.
    reachable = database_reachable()
    body = {"status": "ok", "database": "up" if reachable else "down"}
    # Additive, 2 November 2026. `schema` separates "the database is up" from
    # "the database is up and matches the code", which were indistinguishable
    # from outside during the Phase One deploy: every route touching a missing
    # column returned 500 while /api/health reported everything fine.
    #
    # Served from the boot-time check rather than recomputed, because this
    # endpoint also wakes a sleeping free-tier instance and inspecting
    # thirty-five tables on every call would make it slow for no benefit —
    # drift only changes when a migration runs. `?recheck=1` forces a fresh
    # look, which is what you want after running one.
    if reachable:
        global schema_gaps
        gaps = missing_schema() if recheck else schema_gaps
        if recheck:
            schema_gaps = gaps
        body["schema"] = "ok" if not gaps else "drifted"
        if gaps:
            body["schema_missing"] = {
                table: columns for table, columns in sorted(gaps.items())
            }

    # The referral-lookup limiter, 30 December 2026. Reported unconditionally
    # and on every call, because it needs no database and costs one dict copy
    # -- and because the thing most worth seeing here is
    # `limiter_failures > 0`, which means the limiter is **failing open** and
    # therefore not limiting. That is a silent condition by design (a hospital
    # must not be locked out by a limiter bug), so it has to be visible
    # somewhere, and a log nobody reads is not somewhere.
    #
    # `mode` says whether it is refusing anything at all. Counts only: never
    # an address, never a code, never anything about a person.
    from services import rate_limit

    body["lookup_limiter"] = rate_limit.snapshot()
    # The login limiter, 30 December 2026. Two modes rather than one: the
    # account budget is keyed by an HMAC of the email and enforces, while the
    # address budget is keyed by the caller address and observes until
    # `tools/xff_probe/` confirms the proxy hop count. Reported separately so
    # the live state is readable without reading configuration, and so
    # `limiter_failures > 0` -- which on this surface means logins are being
    # **refused**, not allowed -- is visible from outside.
    from services import login_rate_limit

    body["login_limiter"] = login_rate_limit.snapshot()
    # Whether the identity keys are present. Additive for the same reason:
    # login now needs `IDENTITY_HMAC_KEY` to key its account budget, so a
    # server missing it refuses every sign-in, and that must be visible
    # before a demonstration rather than at the sign-in box.
    from services import crypto

    body["identity_keys"] = "ok" if crypto.keys_configured() else "missing"
    # Additive, 16 November 2026. The v1 adapter (items 1.9 and 1.11) is
    # built and dormant, and what it is waiting for is not visible from
    # outside -- the same class of problem as `schema`, which was added
    # because "the database is up" and "the database matches the code" were
    # indistinguishable. Reported on `?recheck=1` only: it reads the
    # instrument and the content store, which is more work than an endpoint
    # that wakes a sleeping instance should do on every call.
    if reachable and recheck:
        try:
            from database import get_fresh_session
            from services import v1_compat

            session = get_fresh_session()
            try:
                ready = v1_compat.readiness(session)
                body["v1_adapter"] = "active" if ready.active else "dormant"
                if ready.blockers:
                    body["v1_adapter_waiting_on"] = list(ready.blockers)
            finally:
                session.close()
        except Exception:  # noqa: BLE001 - never fail the health check
            logger.exception("Could not compute the v1 adapter's readiness")

        # Which instrument a screening would actually be scored against, and
        # who approved it. Reported because "the service is up" and "the
        # service is screening against the version you think it is" were
        # indistinguishable from outside — the same gap the `schema` field was
        # added to close. Before a demonstration it is the one line worth
        # checking, and `approved_by` travels with it so the route an approval
        # arrived by is visible rather than implied.
        try:
            from database import get_fresh_session
            from services import instrument_store

            session = get_fresh_session()
            try:
                active = instrument_store.read_active(session, "SILICA-ASM")
                body["active_instrument"] = {
                    "code": active["code"],
                    "version": active["version"],
                    "questions": len(active.get("questions") or []),
                    "approved_by": active.get("approved_by"),
                    "approved_at": (
                        str(active["approved_at"]) if active.get("approved_at") else None
                    ),
                }
            finally:
                session.close()
        except Exception as exc:  # noqa: BLE001 - never fail the health check
            # An absent instrument is a real state, not an error: production
            # ran for months with none, and `GET /api/v2/instrument/active`
            # answered 404 by design.
            body["active_instrument"] = {"error": f"{type(exc).__name__}: {exc}"}
    return body


# USSD web simulator (14 August 2026, master doc v6.0 Section 16.1) — a
# self-contained static page (backend/static/ussd_simulator.html, no build
# step, no new dependency) that POSTs the exact same fields a real Africa's
# Talking webhook would to the existing /api/ussd route above. Served
# directly rather than mounted via StaticFiles for one file — see
# SKILL.md's "run the USSD web simulator" note.
_STATIC_DIR = Path(__file__).resolve().parent / "static"


@app.get("/ussd-simulator")
def ussd_simulator_page():
    return FileResponse(_STATIC_DIR / "ussd_simulator.html")
