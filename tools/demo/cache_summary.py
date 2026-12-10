"""Pre-generate tomorrow's aggregate narrative and cache it. No live model call.

    python tools/demo/cache_summary.py

Writes tools/demo/cached_summary.json, which the runbook reads from. Two
reasons it is cached rather than generated in the room:

  * A live model call in front of a ministry is a dependency on somebody
    else's uptime, and the fallback -- while correct -- would be visibly a
    fallback.
  * It makes the aggregate-only claim checkable. The inputs are written into
    the cache file beside the text, so anyone can see that what went to the
    model was five numbers and a site breakdown, and that no individual
    record was involved.

`services.population_intelligence.generate_weekly_narrative` already takes
only aggregates -- total screened, high-risk count, referral completion rate,
tier distribution, site breakdown -- and falls back to a deterministic
sentence when the model is unavailable. This script records which of the two
produced the cached text.
"""

from __future__ import annotations

import json
import os
import pathlib
import sys
from datetime import datetime

HERE = pathlib.Path(__file__).resolve().parent
BACKEND = HERE.parent.parent / "backend"
sys.path.insert(0, str(BACKEND))

OUT = HERE / "cached_summary.json"
LOCAL_HOSTS = ("localhost", "127.0.0.1", "::1")


def main() -> int:
    url = os.environ.get("DATABASE_URL", "")
    if not any(h in url for h in LOCAL_HOSTS):
        raise SystemExit(
            "refusing: DATABASE_URL is not local. Start the demo environment "
            "first (backend/scripts/run_demo_local.py)."
        )

    import database
    from sqlalchemy import func, select

    from db_models import Referral, ScreeningResult, ScreeningSession, Site
    from services import population_intelligence

    db = database.get_fresh_session()
    try:
        tiers = dict(
            db.execute(
                select(ScreeningResult.tier, func.count()).group_by(ScreeningResult.tier)
            ).all()
        )
        total = sum(tiers.values())
        high_risk = tiers.get("ORANGE", 0) + tiers.get("RED", 0)

        raised = db.scalar(
            select(func.count()).select_from(Referral).where(Referral.result_id.isnot(None))
        ) or 0
        attended = db.scalar(
            select(func.count()).select_from(Referral)
            .where(Referral.result_id.isnot(None), Referral.status == "attended")
        ) or 0
        completion = (attended / raised) if raised else 0.0

        # Keys are `mine_site` and `count` because that is the shape
        # _fallback_narrative reads; a different shape here raised KeyError
        # inside the fallback, which is the one path that must never fail.
        sites = [
            {"mine_site": name or "unknown", "count": count}
            for name, count in db.execute(
                select(Site.name, func.count(ScreeningSession.id))
                .join(ScreeningSession, ScreeningSession.site_id == Site.id)
                .group_by(Site.name)
            ).all()
        ]
    finally:
        db.close()

    inputs = {
        "total_screened": total,
        "high_risk_count": high_risk,
        "referral_completion_rate": round(completion, 4),
        "tier_distribution": tiers,
        "site_breakdown": sites,
    }

    source = "model"
    try:
        text = population_intelligence.generate_weekly_narrative(**inputs)
        if "fallback" in text.lower() or not os.environ.get("GEMINI_API_KEY"):
            source = "deterministic fallback"
    except Exception as exc:                                  # noqa: BLE001
        source = f"deterministic fallback ({type(exc).__name__})"
        text = population_intelligence._fallback_narrative(
            inputs["total_screened"], inputs["high_risk_count"],
            inputs["referral_completion_rate"], inputs["site_breakdown"],
        )

    payload = {
        "generated_at": datetime.now().isoformat(timespec="seconds"),
        "source": source,
        "aggregate_inputs_only": True,
        "inputs": inputs,
        "text": text,
        "note": (
            "Cached for the demonstration so no live model call happens in the "
            "room. The inputs above are the complete set of values passed in: "
            "counts and rates, no individual record."
        ),
    }
    OUT.write_text(json.dumps(payload, indent=2), encoding="utf-8")

    print(f"source : {source}")
    print(f"written: {OUT}")
    print()
    print("inputs :", json.dumps(inputs, indent=2))
    print()
    print("text   :")
    print(text)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
