import json
from datetime import datetime, timezone

from fastapi import APIRouter, Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.orm import Session

from database import format_datetime, get_db
from db_models import Referral
from models import ReferralConfirmAttendanceOut, ReferralLookupOut
from services import audit
from services import rate_limit
from services.rate_limit import enforce as _enforce_limit, lookup_limiter

router = APIRouter(prefix="/api", tags=["referral_lookup"])

# Master doc v6.0 Section 1.1/16.6 (14 August 2026) — the referral-code
# pivot. Both routes are unauthenticated: hospital staff have no dashboard
# login, same deliberate precedent as POST /api/screen and
# GET /api/workers/{phone} (see routers/auth.py's get_current_user
# docstring). Takudzwa builds the hospital-facing entry page in
# dashboard/ against this pair — the shape is documented in
# docs/API_CONTRACT.md.


# **Every lookup is recorded, hit or miss** (16.3; docs/SECURITY.md's threat
# table, where "all lookups logged" is a listed control and "no lookup log"
# was the state). This is the most exposed identified-data surface in the
# system: no login, and a six-character code space. Rate limiting and lockout
# are Phase Two, so until they exist the log is the only thing that makes
# enumeration *visible* -- a miss is recorded with `allowed=False`, which is
# what `GET /api/v2/audit/refusals` reads, so a walk through the code space
# shows up as a run of refusals rather than as nothing at all.
#
# Detection before prevention is the right order when prevention is deferred,
# and it is not free: an unauthenticated caller can grow this table one row
# per attempt. The row is small and `object_id` is capped at 64 characters,
# and the rate limit is what bounds it -- written down here so the trade-off
# is deliberate rather than discovered.


def _get_referral_by_code(db: Session, code: str, action: str, key: str) -> Referral:
    referral = db.scalar(select(Referral).where(Referral.referral_code == code))
    if referral is None:
        # Enumeration is made of misses, so this is the budget that matters.
        # A hospital clerk typing a code off an SMS hits almost none; somebody
        # walking the code space hits almost nothing else.
        locked = lookup_limiter._safe(lookup_limiter.record_miss, key)

        # On its own session and never raising: a 404 has no transaction to
        # join, and failing to log a miss must not turn a clean 404 into a
        # 500.
        audit.record_refusal(
            audit.FACILITY_LOOKUP, action, object_type="referral", object_id=code,
            details={
                "reason": "unknown referral code",
                **({"lockout_started": True} if locked.lockout_started else {}),
            },
        )
        # Fires on a MISS, not on a refusal, and never changes the response:
        # a distributed walk -- many callers, few misses each -- trips no
        # per-caller budget, and this is the only signal that sees it.
        rate_limit.note_global_alarm(locked, action)

        if locked.lockout_started and rate_limit.MODE == "enforce":
            raise HTTPException(
                status_code=429,
                # No budget detail: a caller probing the code space is not
                # told how fast they may probe.
                detail="Too many attempts. Please wait and try again.",
                headers={"Retry-After": str(locked.retry_after or 900)},
            )
        raise HTTPException(status_code=404, detail="Unknown referral code")

    # A caller who mistypes and then succeeds holds real codes, which is the
    # thing the miss budget is trying to tell apart.
    lookup_limiter._safe(lookup_limiter.record_hit, key)
    return referral


def _reasons_for_display(raw: str | None) -> list[str]:
    """Render `referrals.contributing_reasons` into lines a clerk can read.

    **The column does not hold what its name suggests**, which is why the
    first version of this fix returned 500 on real data while passing its own
    unit test. `services/referrals_v2.py` writes a **provenance dictionary** —
    tier, scored tier, condition, whether an override fired and which, whether
    the person deteriorated, and the instrument version — not a list of
    human-readable reasons:

        {"condition": "silicosis", "deterioration_changed": false,
         "instrument": "SILICA-ASM v2", "override_fired": false,
         "override_rule_codes": [], "scored_tier": "ORANGE", "tier": "ORANGE"}

    `ReferralLookupOut.contributing_factors` is a `list[str]`, so handing
    Pydantic that dict is a validation error. The test fixture had invented a
    list, so the test asserted an assumption rather than the schema — the
    live preflight is what found it.

    Rendered rather than dumped, because the audience is a hospital clerk
    deciding what to look for, not an engineer reading provenance. The raw
    dictionary stays in the database for the audit trail, and the provenance
    view (`GET /api/v2/referrals/{code}`) serves it in full to an
    authenticated caller.

    Both shapes are accepted: a list passes through, for any row written
    before this and for v1 rows.
    """
    if not raw:
        return []
    try:
        parsed = json.loads(raw)
    except (TypeError, ValueError):
        return []

    if isinstance(parsed, list):
        return [str(item) for item in parsed]
    if not isinstance(parsed, dict):
        return []

    lines: list[str] = []
    codes = parsed.get("override_rule_codes") or []
    if parsed.get("override_fired") and codes:
        lines.append("Red-flag answer recorded: " + ", ".join(str(c) for c in codes))
    elif parsed.get("override_fired"):
        lines.append("Red-flag answer recorded")
    if parsed.get("deterioration_changed"):
        lines.append("Worse than this worker's previous screening")
    scored, tier = parsed.get("scored_tier"), parsed.get("tier")
    if scored and tier and scored != tier:
        lines.append(f"Raised from {scored} to {tier} before referral")
    if parsed.get("condition"):
        lines.append(f"Screened for: {parsed['condition']}")
    if parsed.get("instrument"):
        lines.append(f"Instrument: {parsed['instrument']}")
    return lines


def _lookup_v2(db: Session, referral: Referral) -> ReferralLookupOut:
    """A referral keyed to a `screening_results` row rather than to a v1
    screening.

    **This route returned 500 for every one of these until 10 December 2026.**
    It read `referral.screening.tier` and `referral.miner.name`, and on a v2
    referral both of those relationships are null -- `screening_id` and
    `miner_id` are empty and `result_id`/`person_id` carry the keys instead.
    So the first attribute raised `AttributeError` and FastAPI turned it into
    an Internal Server Error.

    That is the same structural mismatch that silently killed the referral
    cascade (`services/referral_cascade_v2.py`), found the same way: by
    running a v2 referral through a v1 code path. Here it was worse than a
    silent skip. **This is the hospital-facing page** -- the one a clerk opens
    to confirm a worker attended, which is the single step that makes referral
    completion measurable rather than assumed, and referral completion is the
    metric the whole system is judged on. A 500 here means the loop cannot be
    closed at all.

    Two deliberate differences from the v1 response, neither of them a
    limitation of the data:

      **No name.** v1 returns `miner.name` from a plaintext column. A
      `Person`'s name is encrypted and §8.2 separates identity from clinical
      content; this endpoint is **unauthenticated** by design, because
      hospital staff have no login. Returning a decrypted name here would
      make a six-character code space a name-harvesting endpoint. The
      participant code is what the worker carries on his card, and it is what
      the clerk needs to match him.

      **No advice line.** It would have to come from the content store, and no
      patient-facing string is approved yet (item 1.6b). Absent rather than
      invented.
    """
    from db_models import Person, ScreeningResult, ScreeningSession

    result = db.get(ScreeningResult, referral.result_id)
    session = db.get(ScreeningSession, result.session_id) if result else None
    person = db.get(Person, referral.person_id) if referral.person_id else None

    site = None
    if session is not None:
        site = session.site_text
        if site is None and session.site_id is not None:
            from db_models import Site

            site_row = db.get(Site, session.site_id)
            site = site_row.name if site_row else None

    reasons = _reasons_for_display(referral.contributing_reasons)

    return ReferralLookupOut(
        referral_code=referral.referral_code,
        tier=result.tier if result else "UNKNOWN",
        status=referral.status,
        deadline=format_datetime(referral.deadline),
        # Not a name. See the docstring.
        miner_name=(person.participant_code if person else "participant code unavailable"),
        mine_site=site,
        facility_name=referral.facility.name if referral.facility else referral.hospital,
        advice_line=None,
        contributing_factors=reasons,
        attended_at=format_datetime(referral.attended_at),
    )


@router.get("/referrals/lookup/{code}", response_model=ReferralLookupOut)
def lookup_referral(code: str, request: Request, db: Session = Depends(get_db)):
    key = _enforce_limit(request, "referral.read")
    referral = _get_referral_by_code(db, code, "referral.read", key)

    if referral.result_id is not None:
        out = _lookup_v2(db, referral)
    else:
        screening = referral.screening
        miner = referral.miner
        contributing_factors = (
            json.loads(screening.ai_contributing_factors)
            if screening and screening.ai_contributing_factors else []
        )
        out = ReferralLookupOut(
            referral_code=referral.referral_code,
            tier=screening.tier if screening else "UNKNOWN",
            status=referral.status,
            deadline=format_datetime(referral.deadline),
            miner_name=miner.name if miner else "unknown",
            mine_site=miner.mine_site if miner else None,
            facility_name=referral.facility.name if referral.facility else referral.hospital,
            advice_line=screening.advice_line if screening else None,
            contributing_factors=contributing_factors,
            attended_at=format_datetime(referral.attended_at),
        )
    # Written after the response is built, so a row exists only for a read
    # that actually returned a record.
    #
    # `tier` is taken from the response rather than from `screening.tier`,
    # which is what it read until 10 December: on a v2 referral there is no
    # screening, so that raised `UnboundLocalError` here even after the
    # response itself was fixed. Reading the field off `out` means this line
    # cannot care which shape produced it.
    #
    # `person_id` stays empty for a v1 referral, which is keyed to a `miners`
    # row while that column means a `persons` id — item 1.11 maps them.
    audit.record(
        db, audit.FACILITY_LOOKUP, "referral.read",
        object_type="referral", object_id=referral.referral_code,
        details={"tier": out.tier, "status": referral.status},
        person_id=referral.person_id,
    )
    db.commit()
    return out


@router.post("/referrals/lookup/{code}/confirm-attendance", response_model=ReferralConfirmAttendanceOut)
def confirm_attendance(code: str, request: Request, db: Session = Depends(get_db)):
    key = _enforce_limit(request, "referral.attend")
    referral = _get_referral_by_code(db, code, "referral.attend", key)
    if referral.status in ("attended", "closed"):
        # Recorded as a refusal: a repeat confirmation is how a mistyped code
        # that happens to exist shows up, and this is the one write on this
        # surface that could be used to make a referral look completed.
        audit.record_refusal(
            audit.FACILITY_LOOKUP, "referral.attend", object_type="referral",
            object_id=referral.referral_code,
            details={"reason": f"already {referral.status}"},
        )
        raise HTTPException(
            status_code=409, detail=f"Referral already marked {referral.status}"
        )
    referral.status = "attended"
    referral.attended_at = datetime.now(timezone.utc).replace(tzinfo=None)
    # In the same transaction as the write it records: this is the fact the
    # headline metric is computed from, so the row and its log entry stand or
    # fall together.
    audit.record(
        db, audit.FACILITY_LOOKUP, "referral.attend",
        object_type="referral", object_id=referral.referral_code,
    )
    db.commit()
    db.refresh(referral)
    return ReferralConfirmAttendanceOut(
        referral_code=referral.referral_code,
        status=referral.status,
        attended_at=format_datetime(referral.attended_at),
    )
