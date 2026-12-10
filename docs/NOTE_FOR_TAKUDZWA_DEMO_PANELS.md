# Dashboard panels against the v2 API — note for Takudzwa

**I have not touched `dashboard/` or `mobile/`.** This is what the four panels
need from the backend, with real responses from the local demonstration
database so you can build against actual shapes rather than guesses.

Written 10 December 2026. Everything below is live on `main`.

## Pointing the dashboard at a local API

`dashboard/app.js` has the base URL. For the demonstration it needs to read
`http://127.0.0.1:8000` instead of the Render host. Three options, your call:

1. **A query parameter**, which is what I would pick — `?api=http://127.0.0.1:8000`
   read once at startup and stored, so no file edit is needed at demo time and
   nothing is hardcoded.
2. **A `window.SILICAGUARD_API` global** set in a small `<script>` before
   `app.js`, and a `config.local.js` that is git-ignored.
3. A one-line edit before the demo and `git checkout dashboard/app.js` after.

The dashboard is served from `http://127.0.0.1:8080` by
`backend/scripts/run_demo_local.py`, so it is a different origin from the API
on `:8000`. **CORS**: if the browser blocks it, tell me and I will add
`127.0.0.1:8080` to the allowed origins on the backend — that is my side, not
yours.

## Authentication

Every v2 panel except the referral lookup needs `Authorization: Bearer <token>`.

```
POST /api/auth/login     {"email": "...", "password": "..."}
  -> {"access_token": "...", "role": "..."}
```

The two prototype accounts still work **only while the `users` table is
empty**; they self-disarm the moment a real user exists. For the demo the
local database has no users, so they work. Password comes from
`CIMAS_PASSWORD` in `backend/.env`.

---

## Panel 1 — headline tiles, against the 73 percent baseline

```
GET /api/v2/dashboard/{today|week|month}        Bearer
```

Local response (`week`), trimmed:

```json
{
  "period": "week",
  "from_date": "2026-12-03 14:25:51",
  "to_date": "2026-12-10 14:25:51",
  "sessions": 21,
  "people": 18,
  "conditions": [
    {"condition_code": "silicosis",
     "tiers": {"GREEN": 4, "YELLOW": 4, "ORANGE": 6, "RED": 7},
     "results": 21}
  ],
  "referrals_raised": 13,
  "referrals_attended": 3,
  "referrals_closed": 0,
  "referrals_open_now": 10
}
```

Tiles to show, and the one that matters:

| Tile | From |
|---|---|
| Screened | `sessions` |
| Workers | `people` |
| Level 3 + Level 4 | `conditions[].tiers.ORANGE + .RED` |
| Referrals raised | `referrals_raised` |
| **Referral completion** | `referrals_attended / referrals_raised` |

**Draw the 73 percent line on the completion tile.** It is the Kunda Nqob'iTB
published baseline and the number the pilot is judged against — the only
figure on the dashboard that should have a comparator drawn on it. It is in
`docs/FIGURES.md` as approved; **do not put any other number on screen that is
not in that file.**

Note `referrals_open_now` is a *current* count, not a period count — the other
three are scoped by their own timestamps inside the period. Label it
differently or it reads as inconsistent arithmetic.

---

## Panel 2 — the referral funnel

Same endpoint. Four states, and all four are in the local data:

```
raised 13  →  reminded 4  →  attended 3  →  overdue 3
```

`overdue` is not a status: it is `status in (open, pre_alerted, reminded)` with
`deadline < now`. The dashboard has to compute it, because a referral does not
become "overdue" by a transition — it becomes overdue by a clock. If you want
it as a field instead, say so and I will add it rather than have two
definitions drift.

---

## Panel 3 — per-person level history, with deterioration marked

```
GET /api/v2/persons/{participant_code}/sessions        Bearer
```

Use `DEMOM004` — three screenings, one deteriorating. Trimmed:

```json
{
  "participant_code": "DEMOM004",
  "sessions": [
    {"session_id": 7,  "started_at": "2026-10-01 09:00:00", "channel": "APP",
     "results": [{"condition_code": "silicosis", "tier": "YELLOW",
                  "scored_tier": "YELLOW", "deterioration_changed": false,
                  "instrument_code": "SILICA-ASM", "instrument_version": 2,
                  "method": "deterministic_rules", "override_fired": false}]},
    {"session_id": 12, "started_at": "2026-11-05 09:00:00", "...": "..."},
    {"session_id": 18, "started_at": "2026-12-03 09:00:00",
     "results": [{"condition_code": "silicosis", "tier": "ORANGE",
                  "scored_tier": "YELLOW", "deterioration_changed": true,
                  "...": "..."}]}
  ]
}
```

**The two fields that make this panel worth building**: `scored_tier` is the
level the rule gave, `tier` is the level after trajectory and overrides. When
they differ and `deterioration_changed` is true, that is a worker getting
worse — mark it visibly on the timeline, because it is the clinical argument
for repeat screening and the thing a ministry has never been able to see for
this population.

`override_fired` differing with equal tiers means a red flag confirmed a level
rather than raising it. Worth a quieter marker.

---

## Panel 4 — the aggregate summary

There is **no v2 narrative endpoint**; the v1 one is on `GET /api/dashboard/today`.
For the demonstration, read the pre-generated file:

```
tools/demo/cached_summary.json
```

```json
{
  "source": "deterministic fallback",
  "aggregate_inputs_only": true,
  "inputs": {"total_screened": 21, "high_risk_count": 13,
             "referral_completion_rate": 0.2308,
             "tier_distribution": {"GREEN": 4, "YELLOW": 4, "ORANGE": 6, "RED": 7},
             "site_breakdown": [{"mine_site": "...", "count": 8}]},
  "text": "21 workers screened this period, 13 at ORANGE/RED risk ..."
}
```

Render `text`, and render `source` beside it. If it says "deterministic
fallback", **show that** — a dashboard that hides which of two generators
produced a sentence is a dashboard nobody can audit. Showing the inputs on
hover would be better still: it is the visible proof that only counts go to
the model.

---

## Two things to know before you wire anything

**The instrument is live but has no words.** `GET /api/v2/instrument/active`
returns `SILICA-ASM` with ten questions, but every question carries a
`label_message_code`, not text, and `GET /api/v2/content` returns
`count: 0` — no patient-facing string is approved in any language. The demo
simulator shows `clinical_label` with the caption "Patient wording pending
approval in English, Shona and Ndebele". Do the same anywhere you render a
question, and **never fall back to the code as a label** — `PERSISTENT_COUGH`
on screen in front of a worker is worse than an empty state.

**`mobile/V2_GAPS.md` row 3's blocker is gone.** Your note of 14 November said
`GET /api/v2/instrument/active` returned 404 with no instrument loaded. It now
returns `SILICA-ASM v1.1` locally and `v1` in production. The consent-text
blocker (row 2) and the content blocker (row 13) are **still open** — both wait
on item 1.6b.
