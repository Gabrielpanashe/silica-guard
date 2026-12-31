# SilicaGuard API Contract

> **Two contracts live here.** Everything from Health to Dashboard below is **v1**: the prototype API as it runs today. The **v2 section** near the end holds the Phase One routes as they land, one at a time, under `/api/v2/`. The v1 routes keep serving the current mobile application and dashboard until those clients move, then become thin adapters over v2 storage and are deleted (`docs/IMPLEMENTATION_PLAN.md` §5). No v1 route survives to the pilot.

> **The v1 contract.** The Phase One rebuild (`ARCHITECTURE.md` — per-condition result rows, person/contact identity, instrument versions, consent) changes the shape of most routes below. Until a route's v2 replacement lands, the v1 shape here is accurate for the deployed backend and is what both frontends build against.

This is the source of truth for the backend's HTTP interface. Build the mobile app and dashboard against this document, not against reading the Python.

Every route is marked:
- **LIVE** — implemented today, in the shape described.
- **LIVE (shape will change)** — implemented today, but in an older pre-v4.0 shape; the target v4.0 shape is also shown.
- **TARGET (not yet built)** — specified by the v4.0 reference document, not implemented yet. Shape shown is the plan, not a guarantee — it may shift slightly during implementation. Check back or ask before building a hard dependency on field names here.

Base URL: local dev is `http://127.0.0.1:8000`. **Deployed: `https://silicaguard-backend.onrender.com`** (Render free tier — sleeps after inactivity, warm it with `/api/health` a few minutes before any demo). **As of 16 August, Postgres via Supabase (master doc v6.0 Section 16.2, Step B) — storage is persistent**, and `AUTO_SEED_ON_BOOT` is `false` in production, so state (screenings, referral-code confirmations) now survives restarts/sleep-wake and across the 25–27 August rehearsals. A scheduled keep-alive job (`services/db_keepalive.py`) pings the database periodically so the free Supabase project's 7-day auto-pause window is never hit before the 28 August showcase. Re-seed manually (`scripts/seed_demo_data.py`) when you actually want a known-good reset — it now wipes and reseeds Postgres, not a local file.

Interactive docs: **`GET /docs`** (Swagger UI) is enabled by default — nothing in `main.py` disables it. Use it to explore and try requests against a running local server without needing to ask the backend owner anything.

All responses use `snake_case` JSON keys. All timestamps are UTC, ISO 8601. Errors follow FastAPI's default shape: `{"detail": "<message>"}` with an appropriate HTTP status code, unless noted otherwise.

---

## Health

### `GET /api/health` — LIVE

No auth. Liveness check — also useful for warming the free-tier Render server before a demo.

**Response 200**
```json
{ "status": "ok" }
```

---

**`schema`, additive as of 2 November 2026.** `database: up` means the database answered `SELECT 1`; it says nothing about whether the schema matches the code. Those are different failures with different fixes, and during the Phase One deploy they were indistinguishable from outside: every route touching a missing column returned 500 while this endpoint reported everything fine.

```json
{"status": "ok", "database": "up", "schema": "drifted",
 "schema_missing": {"referrals": ["result_id", "outcome"],
                    "screening_answers": ["session_id"]}}
```

`schema` is `ok` or `drifted`, and `schema_missing` appears only when drifted. Both are absent when `database` is `down`, because there is nothing to compare against.

Served from a check run **at boot**, not recomputed per request: this endpoint is also what wakes a sleeping free-tier instance, and inspecting thirty-five tables on every call would make it slow for no benefit — drift only changes when a migration runs. **`GET /api/health?recheck=1`** forces a fresh look, which is what you want immediately after running one.

## Auth

### `POST /api/auth/login` — LIVE (roles will change)

No auth required to call this.

**Request**
```json
{ "email": "hospital@silicaguard.health", "password": "change-me" }
```

**Response 200**
```json
{ "access_token": "eyJhbGciOi...", "role": "hospital" }
```

**Errors**: `401` invalid credentials. `503` when the server cannot evaluate the attempt.

**Rate limited and locked out since 30 December 2026.** Two budgets — one keyed by a keyed HMAC of the normalised email, one by the caller address — with a time-based lockout. The response shape does **not** change:

- **A locked-out caller gets the same `401` and the same `{"detail": "Invalid credentials"}`** as a wrong password and as an unknown account, with **no `Retry-After` header and no budget information of any kind.** Deliberately unlike the lookup's `429`: a distinct answer would confirm the account exists and that the guessing was noticed. **A client cannot detect a lockout and must not try to infer one** — see `docs/NOTE_FOR_TAKUDZWA_LOGIN_LOCKOUT.md`.
- **`503`** means the limiter could not answer, or `IDENTITY_HMAC_KEY` is not set on the server. It fails **closed**: `{"detail": "Sign-in is temporarily unavailable on this server. No attempt has been recorded against this account."}`. `GET /api/health` reports `identity_keys` and `login_limiter`.
- **The account budget enforces; the address budget ships in `observe`** until `tools/xff_probe/` confirms the proxy hop count. Configurable: `LOGIN_ACCOUNT_RATE_LIMIT_MODE`, `LOGIN_ADDRESS_RATE_LIMIT_MODE`, `LOGIN_ACCOUNT_MAX_FAILURES`, `LOGIN_ADDRESS_MAX_FAILURES`, `LOGIN_FAILURE_WINDOW`, `LOGIN_LOCKOUT_SECONDS`, `LOGIN_RATE_LIMIT_ENABLED=false`. State is in memory, so limits are **per instance**.
- **A cross-account alarm, added 31 December 2026, which changes nothing a
  client sees.** Failed sign-ins are counted across every account and address;
  above `LOGIN_GLOBAL_FAILURE_THRESHOLD` (default 50 in
  `LOGIN_GLOBAL_FAILURE_WINDOW`, default 600s) one warning and one
  `auth.login_failure_alarm` audit row are written per window. **It cannot
  refuse, lock out or delay anybody** — a global threshold that blocked would
  let an attacker shut the whole team out of the dashboard with unaimed
  traffic. `LOGIN_GLOBAL_ALARM_ENABLED=false` turns it off, separately from
  `LOGIN_RATE_LIMIT_ENABLED` so that disabling the limiter during an incident
  does not also blind the alarm.
- **`GET /api/health` → `login_limiter` gained two fields and renamed one**, on
  the same date and before this surface had shipped anywhere: `global_alarm`
  (`"on"`/`"off"` — not a mode, because the alarm cannot refuse and `observe`
  and `enforce` would name identical behaviour) and `global_alarms` (a count).
  The count was called `global_miss_alarms` in the unmerged first version;
  there is no such thing as a miss on this route, and the lookup's own
  `lookup_limiter.global_miss_alarms` is unchanged.

Currently issues one of two demo roles: `hospital`, `cimas`, backed by env-var credentials (no `users` table yet). A `practitioner`/`clinical` role rename was floated in an earlier version but explicitly declined as not needed post-pivot (see `CLAUDE.md`) — don't build UI assuming those role names will arrive. The master doc's "four role views" dashboard concept (Section 16.3: MoHCC, NSSA, Cimas, Hospital) is a dashboard-side filtering question, not necessarily a backend role-rename — undecided, raise with the team before building against it.

### `GET /api/auth/me` — LIVE (dev helper, not part of the target contract)

Requires `Authorization: Bearer <token>`. Returns the decoded token claims. Useful for confirming a token works; not something the mobile app or dashboard should depend on long-term.

**Response 200**
```json
{ "email": "hospital@silicaguard.health", "role": "hospital" }
```

**Errors**: `401` missing/invalid/expired token.

---

## Workers

### `POST /api/workers` — LIVE

Replaces the old `POST /api/miners` (removed 5 August 2026 — that route now 404s).

**Request**
```json
{ "name": "Tendai Moyo", "phone": "+263771234567", "site": "Sherwood Mine" }
```

**Response 200**
```json
{ "id": 14, "name": "Tendai Moyo", "phone": "+263771234567", "site": "Sherwood Mine" }
```

**Errors**: `409` if `phone` is already registered (phone is the persistent worker identity).

**Still TARGET, not in this shape yet**: `job_role`, `employer_id` (the latter is moot post-pivot — no formal-sector features in phase one, see `README.md` "Scope decisions that are locked" — and won't be added; the v2 schema's nullable programme reference replaces the concept). No `workers` schema column exists for `job_role` yet either; don't build UI against it until it lands.

### `GET /api/workers/{phone}` — LIVE

Look up a worker by phone number, returning their full screening history — this is what turns a visit into a re-screen. **Unauthenticated**, same deliberate precedent as `POST /api/screen` (VHWs in the field / USSD hold no dashboard login) — flagged explicitly since this route returns clinical history (tier, advice_line) by phone number alone, a bigger exposure than the write-only route it sits next to.

**Response 200**
```json
{
  "id": 14,
  "name": "Tendai Moyo",
  "phone": "+263771234567",
  "site": "Sherwood Mine",
  "screenings": [
    { "id": 101, "tier": "YELLOW", "created_at": "2026-08-02 09:15:00", "advice_line": "Wear your N95 mask every time you drill or crush, not just sometimes." },
    { "id": 88, "tier": "GREEN", "created_at": "2025-11-10 08:00:00", "advice_line": "Keep doing what you're doing — always wear your N95 mask and ask for wet drilling whenever it's available." }
  ]
}
```
`screenings` is ordered most-recent-first. Empty array for a worker with no screenings yet, not an error.

**Errors**: `404` if no worker with that phone exists.

---

## Mines

### `GET /api/mines` — LIVE (7 August 2026)

Powers the VHW's outreach-site dropdown on the mobile app (previously a hardcoded free-text default). **Unauthenticated**, same field-worker precedent as `POST /api/workers`.

**Response 200**
```json
[
  { "id": 1, "name": "Globe & Phoenix Mine", "district": "Kwekwe", "province": "Midlands" },
  { "id": 6, "name": "Mimosa Mine", "district": "Zvishavane", "province": "Midlands" }
]
```
Ordered by `district`, then `name`. Seeded with 11 Midlands mines (`backend/scripts/seed_demo_data.py`) — illustrative names for the demo, not verified real-world data.

**Deliberately not a foreign key target**: `miners.mine_site` and `outreach_visits.site` both stay free `TEXT`, not `mines.id` — this table is a curated suggestion list for the dropdown, not a hard schema constraint. A full migration tying the two together was judged too risky this close to feature freeze.

### `POST /api/mines` — LIVE (7 August 2026)

For the case where a VHW's site genuinely isn't in the list yet. Unauthenticated.

**Request**
```json
{ "name": "New Mine", "district": "Gweru", "province": "Midlands" }
```
`province` defaults to `"Midlands"` if omitted.

**Response 201**: same shape as a `GET /api/mines` item.

**Errors**: `409` if `name` is already registered.

---

## Facilities

### `GET /api/facilities` — LIVE (12 August 2026)

Powers the mobile Outreach Planner's "nearest hospital" preview when scheduling a visit. **Unauthenticated**, same precedent as `GET /api/mines`. Read-only view of the same rows `backend/services/facility_matching.py` already uses internally for referral routing.

**Response 200**
```json
[
  { "id": 1, "name": "Kwekwe District Hospital", "level": "district_hospital", "address": "Corner Robert Mugabe / Sixth Ave, Kwekwe", "phone": "055-24000", "latitude": -18.9281, "longitude": 29.8149 },
  { "id": 2, "name": "Sherwood Clinic", "level": "clinic", "address": "Sherwood Mine, Kwekwe", "phone": "055-24101", "latitude": null, "longitude": null }
]
```
Ordered by `level`, then `name`.

---

## Screening

### `POST /api/screen` — LIVE (four-tier)

**Request**
```json
{
  "miner_id": 14,
  "answers": [
    { "question_code": "YEARS_UNDERGROUND", "answer_value": "over_10", "answer_score": 5 }
  ],
  "channel": "APP",
  "screened_by": "VHW Grace Chikwanha",
  "offline_fallback_used": false,
  "outreach_visit_id": null
}
```

`outreach_visit_id` (new, optional) links this screening to an Outreach Planner visit (see the Outreach section) for live `screened_count` tracking and the post-visit report. If omitted and `channel` is `"APP"`, the backend infers it by matching the worker's `mine_site` against a scheduled visit at the same site whose `scheduled_date` is today or yesterday (tolerates offline sync lag) — see `backend/services/outreach.py`'s `match_active_visit`. USSD self-screens never auto-link. An explicit id that doesn't exist is silently ignored (the screening still succeeds) rather than rejected — never fail a screening over a bad reference.

**Response 200**
```json
{
  "tier": "YELLOW",
  "confidence": 0.82,
  "explanation_english": "Significant drilling exposure with no symptoms yet...",
  "explanation_shona": "Une njodzi yakati wandei nokuda kwemakore ako ekushanda pasi pevhu.",
  "contributing_factors": ["10+ years underground", "inconsistent PPE use"],
  "advice_line": "Wear your N95 mask every time you drill or crush, not just sometimes.",
  "previous_screening_id": 88,
  "provisional": false,
  "deterioration": {
    "compared_to_screening_id": 88,
    "changed": true,
    "summary": "Deterioration since last screening: BREATHLESSNESS worsened compared to the previous screening."
  },
  "referral_code": null,
  "facility_name": null,
  "deadline": null
}
```

**`referral_code`/`facility_name`/`deadline` (new 16 August 2026, real bug fix)**: populated only when this screening's tier is `ORANGE`/`RED` (a referral was created), `null` otherwise. Previously **absent from this response entirely** despite the referral-code feature (master doc v6.0 Section 1.1) being live since 15 August — the only consumer with no auth token (the VHW mobile app) had no way to get the real code at screening time, and was rendering its own client-side-fabricated one instead, which could never actually be looked up at `GET /api/referrals/lookup/{code}`. `referral_code` here is guaranteed to be the same value that route returns for it — build any "show the referral card" UI against these three fields now, not a locally-generated ID. `deadline` uses the same string format as everywhere else in this doc (`"YYYY-MM-DD HH:MM:SS"`, via `database.format_datetime`).

**Errors**: `404` unknown `miner_id`; `422` empty `answers`; `502` AI risk engine unavailable (screening + answers are still persisted for retry/audit — only the tier fields stay null).

`tier` is one of `GREEN`, `YELLOW`, `ORANGE`, `RED` (Phase A schema migration, previously 3-tier `LOW`/`WATCH`/`REFER_NOW`). `previous_screening_id` links to this worker's most recent prior screening if one exists. `provisional` mirrors `offline_fallback_used` from the request.

`advice_line` is now always populated (non-negotiable rule: every result must carry one) — a fixed, clinician-**pending** sentence selected from the miner's single weakest answer (`backend/services/advice_engine.py`). **The copy is draft, not yet Clinical-Lead-signed-off** — do not treat the exact wording as final.

`explanation_shona` (**LIVE as of 7 August 2026**, previously TARGET-only) is now always populated too, using the same mechanism and the same weakest-answer selection as `advice_line` (`backend/services/explanation_shona.py`) — a fixed, template-bound Shona sentence, not an AI-generated translation. **Also draft, not yet Clinical-Lead-signed-off.**

`deterioration` is now always present (`backend/services/deterioration.py`): `compared_to_screening_id` is `null` with `changed: false` and an explicit "no previous screening" summary when this is the worker's first screening; otherwise `changed` is `true` if any tracked symptom/exposure answer (`COUGH_DURATION`, `BREATHLESSNESS`, `CHEST_PAIN`, `WEIGHT_LOSS`, `PPE_USE`, `WET_DRILLING`) scored higher than on the previous screening. Any deterioration escalates `tier` one level versus what the AI alone would have returned — this can move a screening into `ORANGE`/`RED` referral territory even when this screening's own answers wouldn't have triggered a referral.

**Hard safety overrides** (`backend/services/safety_overrides.py`) are now enforced in Python, after the AI call, before this response is built — a `severe` value on `BREATHLESSNESS` or `CHEST_PAIN`, a `current` value on `TB_HISTORY`, or a `yes` value on `PRIOR_LUNG_DIAGNOSIS` always forces `tier: "RED"` regardless of what the AI model returned. Applied after deterioration escalation, so nothing can downgrade a safety-triggered RED.

**Result SMS, every tier (7 August 2026)**: `ORANGE`/`RED` results go through `services/referrals.create_referral_and_notify` (referral + facility match + hospital pre-alert + miner SMS, via `send_miner_result`). `GREEN`/`YELLOW` results now also send the miner a result SMS (`services/notifications.send_screening_result_sms`) — previously they sent nothing at all, silently contradicting CLAUDE.md's "everyone receives their result... by SMS." The SMS text for a given tier is the same fixed message the USSD self-screen path uses (`backend/services/tier_messages.py`, shared by both channels as of this change — previously the AI-driven path used one generic ORANGE-flavored message for both ORANGE and RED referrals; RED now gets RED-specific wording).

### `POST /api/ussd` — LIVE

Africa's Talking's USSD webhook. Form-encoded, not JSON — this is Africa's Talking's contract, not ours.

**Request** (form fields)
```
sessionId=ATUid_abc123
phoneNumber=+263771234567
serviceCode=*384*1#
text=1*3*2
```

`text` accumulates every input the caller has entered so far in the session, joined by `*`. The handler reads only the last segment.

**Response 200** (`text/plain`)
```
CON Une kuhema (cough) inoenderera kupfuura mavhiki matatu here?
1. Kwete
2. Hongu, zvishoma
3. Hongu, zvakanyanya
```
`CON` means the session continues and expects another reply; `END` means the session is over. Must respond within 10 seconds and complete within 180 seconds — no AI call happens inside this handler, by design (non-negotiable rule).

---

## Referrals

### `GET /api/miners` — LIVE (10 August 2026)

Requires `Authorization: Bearer <token>`. The dashboard's Miners directory — every registered miner, most recently active first. Distinct from `GET /api/workers/{phone}` (unauthenticated, single-miner lookup for the VHW re-screen flow) — this is the full roster for a logged-in coordinator.

**Response 200**
```json
[
  { "id": 14, "name": "Tendai Moyo", "phone": "+263771234567", "site": "Sherwood Mine", "latest_tier": "ORANGE", "screening_count": 2, "last_screened_at": "2026-08-09 10:33:51", "created_at": "2026-07-01 08:00:00" }
]
```
`latest_tier`/`last_screened_at` are `null` for a miner with no screenings yet (registered but not yet screened). `latest_tier` is the miner's **most recent** screening's tier, not their first or their worst.

### `GET /api/screenings` — LIVE (10 August 2026)

Requires `Authorization: Bearer <token>`. The dashboard's All Screenings activity log — every screening across every miner and channel (`APP`/`USSD`), most recent first. Optional `?limit=` (default 200) caps the response.

**Response 200**
```json
[
  { "id": 41, "miner_id": 14, "miner_name": "Tendai Moyo", "phone": "+263771234567", "site": "Sherwood Mine", "tier": "RED", "channel": "APP", "advice_line": "A cough that has lasted this long needs to be checked by a clinician as soon as possible.", "created_at": "2026-08-09 10:33:51" }
]
```

### `GET /api/referrals` — LIVE (Smart Referral Router: facility matching + reminder/escalation cascade)

Requires `Authorization: Bearer <token>`.

**Response 200**
```json
[
  {
    "id": 7,
    "miner_name": "Tendai Moyo",
    "mine_site": "Sherwood Mine",
    "tier": "RED",
    "status": "pre_alerted",
    "deadline": "2026-08-04 09:15:00",
    "pre_alert_sent": true,
    "facility_id": 1,
    "facility_name": "Kwekwe District Hospital",
    "referral_code": "SG-4K7Q",
    "reminder_stage": 0,
    "attended_at": null,
    "closed_at": null,
    "created_at": "2026-08-02 09:15:00"
  }
]
```

**Errors**: `401` missing/invalid token.

`deadline` is set on creation from the fixed urgency windows (RED = created_at + 48h, ORANGE = created_at + 14 days) — the tier-3 window is one of the items awaiting explicit clinical confirmation in `docs/CLINICAL.md`.

`facility_id`/`facility_name` (new) are matched by `backend/services/facility_matching.py`: RED always matches a `district_hospital`-level facility, regardless of `mine_site` — the 48h window is too tight to risk a lower-acuity facility. ORANGE tries to match a `clinic`-level facility whose name plausibly serves the worker's site, falling back to the hospital if none matches. `facility_id` is `null` (and `facility_name` falls back to the literal `"Kwekwe District Hospital"`) only if no hospital-level facility is seeded at all.

`reminder_stage` (new) and the `reminded`/`escalated` statuses are now live, driven by an in-process scheduler (`backend/services/referral_cascade.py`, fired via APScheduler in `main.py`) — **not** synchronously on any request: RED gets one reminder at ~24h and escalates at 48h if still unattended; ORANGE reminds at day 3 and day 7 and escalates at day 14. This only runs while the server process is awake — see the free-tier notes in `docs/STACK.md`.

**What a v2 referral puts in three of these fields (16 December 2026, #75).** A referral created by the v2 pipeline is keyed to `result_id` and `person_id` and has no `miner_id` or `screening_id`. Until #75, `_referral_to_out` dereferenced `referral.miner` unconditionally, so **one v2 row made this whole route answer 500** — and because a 500 carries no CORS headers, the dashboard reported a CORS error instead. Fourteen such rows reached production with the 11 December demonstration seed.

The field shapes are unchanged; what a v2 row puts in them is not:

| field | v1 referral | v2 referral |
|---|---|---|
| `miner_name` | the miner's name | the person's **`participant_code`** (e.g. `"DEMOM003"`), or `"Unknown"` if no person can be read |
| `mine_site` | `miners.mine_site` | the session's `site_text`, else the registered site name, else `null` |
| `tier` | `screenings.tier` | the result's tier, else `"UNKNOWN"` |

**A decrypted name is deliberately not returned here.** The name exists on `persons.name_encrypted`, but this route is guarded by `routers.auth.get_current_user` — a flat Bearer check with no scope — rather than by the role model in `services/authz.py`. Returning a name behind it would recreate the defect recorded for 3 November, where any valid token could read a decrypted name. `GET /api/referrals/lookup/{code}` already answers a v2 referral with the participant code. A consumer that needs the name must use the scoped `/api/v2` surface.

`"UNKNOWN"` is not one of the four tiers and is never produced by the clinical engine — it means the referral's result row could not be read. A client should show it as unresolved rather than mapping it to a colour; a wrong tier on a referral queue is worse than a visibly missing one. `dashboard/app.js` has no `tier-pill UNKNOWN` rule, so it already renders as an unstyled pill.

**Fixed 30 December 2026.** `GET /api/dashboard/today` used to **inner-join** `Miner` and `Screening`, so it silently dropped every v2 referral from `refer_now` rather than counting it — it answered 200 throughout, which is why the sibling 500 looked like an isolated problem. It now outer-joins and reads the tier from whichever side produced it. See that route's own section below for what a v2 row puts in `miner_name` and `phone`.

### `PATCH /api/referrals/{referral_id}` — LIVE (new status lifecycle)

Requires `Authorization: Bearer <token>`.

**Request**
```json
{ "status": "closed" }
```
Valid statuses: `open`, `pre_alerted`, `reminded`, `attended`, `closed`, `escalated`. Setting `status` to `attended` stamps `attended_at`; setting it to `closed` stamps `closed_at`. A referral moves to `pre_alerted` automatically when the hospital pre-alert SMS succeeds. `reminded`/`escalated` are now also reachable automatically by the reminder/escalation cascade (see above) — this endpoint can still set them manually too (e.g. a coordinator escalating early).

**Response 200**
```json
{ "id": 7, "miner_name": "Tendai Moyo", "mine_site": "Sherwood Mine", "tier": "RED", "status": "closed", "deadline": "2026-08-04 09:15:00", "pre_alert_sent": true, "facility_id": 1, "facility_name": "Kwekwe District Hospital", "referral_code": "SG-4K7Q", "reminder_stage": 0, "attended_at": null, "closed_at": "2026-08-02 10:00:00", "created_at": "2026-08-02 09:15:00" }
```
`referral_code` (new 15 August 2026, see below) appears here too, and on `GET /api/referrals`, not just the lookup routes and SMS text.

**Errors**: `401` missing/invalid token; `404` unknown referral; `422` invalid status value.

### The v1 adapter — built and dormant, 16 November 2026

`docs/IMPLEMENTATION_PLAN.md` items 1.9 and 1.11. `POST /api/screen` will stop calling a language model and run the §10.3 deterministic pipeline instead, answering in **this same response shape** so no client changes on the day. It is built and switched off; while it is off, every v1 route behaves exactly as documented above.

**Why it is one switch rather than a rollout.** §7 step 3: the route changes classifier at the same moment as every other caller, so there is never a window in which two clients get two classifiers — which is two instruments in the field at once, not a cautious release. There is deliberately **no environment variable**: a flag that turns a clinical classifier on and off per deployment is a flag that gets set differently in two places.

**Three conditions gate the switch**, all read from the database, and `GET /api/health?recheck=1` reports them:

| Condition | Owner |
|---|---|
| An approved instrument is loaded | Clinical Lead, §12.5 |
| Each of the ten v1 question codes maps to one of its questions | Backend — one edit, once the codes exist |
| Approved result text exists for all four tiers in English **and Shona** | Clinical Lead, item 1.6b |

The third is not a formality: `explanation_shona` is a required, non-null string in this shape, so a worker is given a Shona explanation today. §8.4 forbids translating one at runtime, and `render()` falls back to English and says so — which the readiness check treats as missing text, because English in the Shona field is a silent language failure.

**Two requirements belong to the mobile application, and are refused rather than waited for:**

- **`participant_code` is now an optional field on `POST /api/screen`** (additive; it breaks no client today) and becomes **required** the moment the adapter is active. `identity.resolve()` is deterministic only on a participant code or a hashed national identity number; a name-and-number bundle queues a probable match and never applies it (§8.2), so without the code the route would create a new person on every screening and attach the result to somebody other than whoever consented. Items 1.13 and 1.14.
- **Consent** must be recorded for that person. The pipeline hard-gates on it (§14.2). Item 1.8.

Because both are refusals and not fallbacks, **the application has to ship them before the mapping is filled in.** That ordering is the one piece of release coordination this design makes explicit, and it is why the Week 10 roadmap line is not a backend-only item.

**One thing the switch fixes quietly.** The request sends `answer_score` per answer, so today the handset decides the clinical weight of an answer and an old build can carry an old weighting into a new tier. The adapter discards it and scores from the instrument (§8.3).

---

### `GET /api/referrals/lookup/{code}` — LIVE

Master doc v6.0 Section 1.1/16.6 (14 August 2026, built 15 August). No auth: hospital staff have no login, same deliberate precedent as `POST /api/screen` and `GET /api/workers/{phone}`. `{code}` is the short human-readable code generated at referral creation (`SG-4K7Q` style — `SG-` + 4 chars from an alphabet excluding `0/O/1/I`), sent to the miner by SMS (`services.notifications.send_miner_result`) and included in the facility pre-alert (`send_hospital_prealert`).

**Response 200**
```json
{
  "referral_code": "SG-4K7Q",
  "tier": "RED",
  "status": "pre_alerted",
  "deadline": "2026-08-17 09:15:00",
  "miner_name": "Tendai Moyo",
  "mine_site": "Sherwood Mine",
  "facility_name": "Kwekwe District Hospital",
  "advice_line": "...",
  "contributing_factors": ["..."],
  "attended_at": null
}
```
**Errors**: `404` unknown code.

Takudzwa builds the hospital-facing entry page in `dashboard/` against this contract.

### `POST /api/referrals/lookup/{code}/confirm-attendance` — LIVE

Companion to the route above. No auth, same reasoning. Sets `status='attended'`, `attended_at=now`. This is what makes referral completion rate (the project's headline KPI, master doc Section 7.5) measurable end to end instead of self-reported. Rejects a referral already `attended` or `closed` rather than silently re-stamping `attended_at`.

**Response 200**
```json
{ "referral_code": "SG-4K7Q", "status": "attended", "attended_at": "2026-08-16 11:02:00" }
```
**Errors**: `404` unknown code; `409` already attended/closed.

### `POST /api/referrals/notify-email` — LIVE (12 August 2026, undocumented until 16 August)

Fires the hospital referral-alert email (`services/email_notifications.py`, Resend) for a worker's most recent referral. Unauthenticated, mobile-facing — called by `ReferralScreen.js` when the VHW taps "Generate Referral Card," so the demo has a live, on-demand email trigger tied to that exact moment. **This is a deliberate re-send**, not the only time the email fires: the same email already fires automatically inside `POST /api/screen` at referral-creation time (`services/referrals.create_referral_and_notify`) — a hospital shouldn't wait on a miner tapping a button in the app to be pre-alerted.

**Request**
```json
{ "phone": "+263771234567" }
```

**Response 200**
```json
{ "sent": true, "tier": "RED", "facility_name": "Kwekwe District Hospital" }
```
`sent` reflects the actual Resend API call result (`false` on failure, e.g. `RESEND_API_KEY` unset — never raises).

**Errors**: `404` unknown phone, or the worker has no referral on record.

### Every referral-code lookup is audited — LIVE 2 November 2026

Applies to all four unauthenticated referral-code routes: `GET /api/referrals/lookup/{code}`, `POST /api/referrals/lookup/{code}/confirm-attendance`, and the v2 pair `GET /api/v2/referrals/{code}` and `POST /api/v2/referrals/{code}/close`.

**`429 Too Many Requests` (new 30 December 2026).** All four unauthenticated referral-code routes are rate limited and **share one budget** — a caller is one caller whichever surface they walk.

```
HTTP/1.1 429 Too Many Requests
Retry-After: 847

{"detail": "Too many attempts. Please wait and try again."}
```

`Retry-After` is always present, in seconds. The `detail` string **deliberately carries no budget information** — not the limit, not the attempts remaining, not which budget was hit. A caller probing the code space is not told how fast they may probe, so there is nothing here to parse.

Two budgets per caller, and the second is the one that bites:

- an **attempt ceiling** over a rolling window, deliberately generous — a facility with several clerks sits behind one address;
- a much tighter budget for **misses** (requests for a code that does not exist), because enumeration is made of misses while a clerk typing a code off an SMS hits almost none. Exceeding it triggers a **lockout**, and the `429` persists until it expires.

**A successful lookup clears the miss count.** A clerk who mistypes twice and then succeeds has demonstrated they hold real codes. A clerk working normally should never see a `429`.

> **`429` says nothing about the code.** It may be perfectly valid. A client that presents it as "unknown code" will have clerks retyping correct codes. Treat it as "wait", honour `Retry-After`, and do not auto-retry. See `docs/NOTE_FOR_TAKUDZWA_LOOKUP_429.md`.

**On production this currently refuses nothing.** `LOOKUP_RATE_LIMIT_MODE` defaults to **`observe`**: every budget is counted, logged and audited, and no request is blocked. It stays there until `tools/xff_probe/` confirms the proxy hop count — if an unexpected layer sits in front of Render, every caller would key to that layer's address and enforcement would lock out the world on the first run of misses. `GET /api/health` reports `lookup_limiter.mode` and `lookup_limiter.enforcing` so the live state is visible without reading configuration.

Configurable by environment variable: `LOOKUP_RATE_LIMIT_MODE`, `LOOKUP_MAX_ATTEMPTS`, `LOOKUP_MAX_MISSES`, `LOOKUP_LOCKOUT_SECONDS`, `LOOKUP_GLOBAL_MISS_THRESHOLD`, and `LOOKUP_RATE_LIMIT_ENABLED=false` to switch it off entirely. The state is in memory, so limits are **per instance** and a restart clears them.

They have no login by design — hospital staff have no dashboard account — and the v1 lookup returns a name and a mine site against a six-character code, which makes this the most exposed identified-data surface in the system. §16.3 requires every clinical read and write to be recorded, and these four were the only ones escaping it.

A hit writes an `allowed=True` row. An unknown code, a repeat attendance confirmation and a rejected outcome each write `allowed=False`, so a walk through the code space appears as a run of refusals in `GET /api/v2/audit/refusals` rather than as nothing at all. The actor is recorded as `facility_lookup_unauthenticated` rather than left empty, because a NULL actor must mean one thing; that role holds no capability and `require()` can never produce it.

**No response shape changes.** Two behaviours do: a read that cannot be recorded returns an error rather than being served quietly, because an unauthenticated read of an identified record that leaves no trace is what §16.3 forbids; and a log failure on the *miss* path still returns a clean `404`, so the log's state cannot be probed by watching status codes.

Rate limiting and lockout are Phase Two (`docs/SECURITY.md`). This is detection without prevention, deliberately — and until they exist an unauthenticated caller can grow the audit table one row per attempt, which the rate limit is what bounds.

---

## Outreach

### `POST /api/outreach` — LIVE

**Unauthenticated as of 12 August 2026** — was `Authorization: Bearer <token>`-gated (a coordinator/dashboard action, not a field action) until the mobile Outreach Planner needed to schedule a visit directly from a VHW's phone, which has no login. Explicit scope decision to demonstrate the functionality now rather than build mobile auth first — flagged in `CLAUDE.md`'s sprint status, not a silent change. `GET /api/outreach` below is unaffected and still requires auth (the dashboard's coordinator view). Schedules a visit; the 3-day/1-day-before bulk SMS announcement to every worker registered at that site is triggered later by the same in-process scheduler as the referral cascade (`backend/services/outreach.py`, `run_scheduled_outreach`), not synchronously on this call.

**Request**
```json
{ "site": "Sherwood Mine", "scheduled_date": "2026-08-15", "expected_headcount": 40, "health_workers": ["Grace Chikwanha"] }
```

**Response 201**
```json
{
  "id": 3,
  "site": "Sherwood Mine",
  "scheduled_date": "2026-08-15",
  "expected_headcount": 40,
  "screened_count": 0,
  "report_generated": false,
  "tier_distribution": null,
  "referral_list": null
}
```

**Errors**: `401` missing/invalid token.

### `GET /api/outreach` — LIVE

Requires `Authorization: Bearer <token>`. Lists all scheduled/past outreach visits, most-recently-scheduled first.

**Response 200**
```json
[
  {
    "id": 3,
    "site": "Sherwood Mine",
    "scheduled_date": "2026-07-28",
    "expected_headcount": 5,
    "screened_count": 2,
    "report_generated": true,
    "tier_distribution": { "GREEN": 1, "YELLOW": 0, "ORANGE": 1, "RED": 0 },
    "referral_list": [
      { "miner_name": "Kudakwashe Marecha", "tier": "ORANGE", "status": "attended" }
    ]
  }
]
```

**Errors**: `401` missing/invalid token.

`screened_count` increments live as screenings link to the visit (see `POST /api/screen`'s `outreach_visit_id`). `report_generated`, `tier_distribution` and `referral_list` are all `null`/`false` until the visit's `scheduled_date` has passed — at that point the scheduler flips `report_generated` to `true` and `tier_distribution`/`referral_list` are computed live from every screening linked to the visit (not stored as a static snapshot, so they can't go stale). **Known simplification**: "report ready" is approximated as "the scheduled date has passed" — there's no genuine signal anywhere in the schema for "the mobile app has actually finished syncing this visit's offline screenings," so a report can show as ready even if a VHW's phone hasn't synced yet.

---

## Notifications (audit trail — no route yet)

Every SMS sent by the backend (screening result, hospital pre-alert, referral reminder/escalation, outreach announcement — `backend/services/notifications.py`) now logs a row to a `notifications` table (`worker_id`, `channel`, `template`, `payload`, `sent_at`, `delivery_status`: `sent`/`failed`/`skipped`), instead of only a server log line. `worker_id` always identifies the miner whose clinical event triggered the send, even for the two templates that physically go to the hospital nurse (`hospital_prealert`, `referral_escalation`). **No endpoint reads this table yet** — it's audit-only infrastructure for now, intentionally, not an oversight.

---

## Dashboard

### `GET /api/dashboard/today` — LIVE (7 August 2026)

**`refer_now` counts v2 referrals (30 December 2026, real bug fix).** The list was built with an inner join from `referrals` to `miners` and `screenings`. A v2 referral has neither — it is keyed to `result_id` and `person_id` — so every one was discarded **before the count was taken**. Measured on production: `refer_now.count` reported 16 where 22 was correct, six RED still-open v2 referrals missing, under-reporting by 27% since 11 December.

**The response shape is unchanged.** What a v2 row puts in three fields is not:

| field | v1 referral | v2 referral |
|---|---|---|
| `miner_name` | the miner's name | the person's **`participant_code`**, or `"(unidentified)"` |
| `phone` | the number | **`""`** — an empty string, never a decrypted number |
| `mine_site` | `miners.mine_site` | the session's registered site name, else its `site_text`, else `null` |

**There is no telephone number on a v2 row, and that is deliberate.** This route is unauthenticated — the VHW app has no login, which is why it exists in this form. A v2 person's name and number are encrypted on `persons` and `contacts`, and decrypting either here would hand identified data to anyone who can reach the URL. `phone` is a required field, so it is `""` rather than `null`: the shape holds and a client renders nothing rather than the text "null".

This is a real functional loss — a health worker cannot ring the miner back from this list for a v2 referral, and must act on the referral code instead. The remedy is the device credential and a scoped v2 worklist route (`docs/WORKPLAN_2027Q1.md`, A5 and A6), not decryption here.

`tier` is always `"RED"` on this list, as before. A v2 referral whose result row cannot be read has no knowable tier, so it is **excluded rather than guessed at** — `"UNKNOWN"` cannot appear here, though it can on `GET /api/referrals`.

`?site=` now also matches the session's registered site name and its free-text fallback; filtering on `miners.mine_site` alone would have put every v2 row back in the bin the outer join took it out of.

See `docs/NOTE_FOR_TAKUDZWA_REFER_NOW_V2.md`.

**Unauthenticated** — same deliberate precedent as `POST /api/screen` and `GET /api/workers/{phone}` (a VHW in the field has no dashboard login), and the same tradeoff as that route: returns miner names/phone numbers/tiers without a login, flagged for the same reason it's flagged there. Powers the mobile Home screen's live numbers (previously all hardcoded to 0 client-side): Screened Today, Refer Now, Watch, Today's Log.

Optional query param `?site=<name>` (case-insensitive exact match against `miners.mine_site`) scopes every section to one outreach site.

**Response 200**
```json
{
  "screened_today": 3,
  "todays_log": [
    { "screening_id": 41, "miner_name": "Tendai T", "phone": "+263776877873", "mine_site": "Globe & Phoenix Mine", "tier": "RED", "created_at": "2026-08-07 10:33:51" }
  ],
  "refer_now": {
    "count": 2,
    "items": [
      { "referral_id": 7, "miner_name": "Tendai T", "phone": "+263776877873", "mine_site": "Globe & Phoenix Mine", "tier": "RED", "status": "pre_alerted", "deadline": "2026-08-09 10:33:56", "referral_code": "SG-4K7Q", "facility_name": "Kwekwe District Hospital" }
    ]
  },
  "watch": {
    "count": 1,
    "items": [
      { "screening_id": 39, "miner_name": "Blessing Sithole", "phone": "+263771000003", "mine_site": "Globe & Phoenix Mine", "tier": "YELLOW", "created_at": "2026-07-18 11:48:55" }
    ]
  },
  "outreach_visits": [
    { "id": 2, "site": "Sherwood Mine", "scheduled_date": "2026-07-31", "expected_headcount": 5, "screened_count": 2, "report_generated": true, "tier_distribution": { "GREEN": 1, "YELLOW": 0, "ORANGE": 1, "RED": 0 }, "referral_list": [ { "miner_name": "Kudakwashe Marecha", "tier": "ORANGE", "status": "attended" } ] }
  ]
}
```

`screened_today` / `todays_log` = screenings whose `created_at` falls on the server's current UTC calendar date — Zimbabwe is UTC+2 (CAT), so a screening in the ~2 hours before UTC midnight can land on the "wrong" day. A known simplification, same class as `outreach_visits.report_generated`.

`refer_now` is a **live worklist, not scoped to today** — any referral with `status` in `open`/`pre_alerted`/`reminded`/`escalated`. It drops off once `status` becomes `attended` or `closed` — that's how "have they taken action" gets answered by re-polling this endpoint, using the contact details already in each item. Two ways to make that happen: `PATCH /api/referrals/{id}` (JWT-gated — the dashboard's coordinator flow), or, **new 21 August 2026**, `referral_code`/`facility_name` on each item (same real code as `POST /api/screen`'s response, not a fabricated one) let an unauthenticated caller — the VHW mobile app, which never logs in by design — instead call `POST /api/referrals/lookup/{code}/confirm-attendance` directly. Both routes converge on the same `status`/`attended_at` fields, so either path is equally valid; this one just doesn't need a token.

`watch` = miners whose **most recent** screening (not just any screening) is `YELLOW` — YELLOW never creates a referral, so this is sourced from `screenings`, not `referrals`. A miner whose YELLOW screening was later superseded by a re-screen of any tier drops off this list.

`outreach_visits` (**LIVE 10 August 2026**, same shape as `GET /api/outreach`'s items below) — powers the mobile app's Outreach Stats screen, which previously had no unauthenticated data source to show. Uses the exact same mapping (`services/outreach.visit_to_out`) as the authenticated coordinator route, so the two views can never disagree about a visit's report. `tier_distribution`/`referral_list` are `null` until `report_generated` is `true`.

### `GET /api/dashboard/week` — LIVE (Population Health Intelligence)

Requires `Authorization: Bearer <token>`.

**Response 200**
```json
{
  "total_screened": 142,
  "high_risk_count": 9,
  "referral_completion_rate": 0.67,
  "ai_narrative": "This week 142 miners were screened across three sites, with 9 at elevated risk...",   // illustrative example output, not a figure
  "tier_distribution": { "GREEN": 90, "YELLOW": 43, "ORANGE": 7, "RED": 2 },
  "site_breakdown": [
    { "mine_site": "Sherwood Mine", "count": 62 },
    { "mine_site": "Unknown", "count": 5 }
  ]
}
```

**Errors**: `401` missing/invalid token.

`high_risk_count` counts screenings with `tier IN ('ORANGE', 'RED')`. `tier_distribution` (new) is zero-filled for any tier with no screenings this period. `ai_narrative` is now a real Gemini call (`backend/services/population_intelligence.py`, `backend/prompts/population_narrative_prompt.txt`) generated fresh **on every request** (not cached/pre-computed by a scheduled job yet — a fast-follow candidate, not today's scope) — falls back to a deterministic templated sentence built from the same numbers if the AI call fails, so this endpoint never 500s because of it.

---

## v2 — Content store

> **The first `/api/v2` route.** v2 routes land one at a time under `/api/v2/` while the v1 routes above keep serving the current mobile application and dashboard (`docs/IMPLEMENTATION_PLAN.md` §5). A v2 route never changes shape once a client depends on it; a change is a new field or a new route.

### `GET /api/v2/content` — LIVE

Every approved patient-facing string in one language. A client caches this and renders from the cache, so the words a worker reads are the reviewed words whether or not the handset has coverage — **offline is the normal case** (§10.1).

**Conditional GET, additive as of 31 December 2026.** Both this route and `GET /api/v2/instrument/active` answer with an `ETag` and honour `If-None-Match`, and both are gzipped above 500 bytes. **Nothing about the `200` body changed** — a client that ignores the headers behaves exactly as before.

- **`ETag`** is a quoted, strong validator — a truncated SHA-256 of the response body under a canonical encoding (sorted keys, fixed separators), so the same content always produces the same tag whichever worker built it.
- **`If-None-Match`** with a current tag returns **`304 No Content-Body`**, with the `ETag` repeated and an empty body. `*` matches, a `W/`-prefixed tag matches, and a comma-separated list is compared member by member.
- **`Cache-Control: no-cache`**, which means *revalidate every time*, not *do not store*. A clinical instrument must never be served from a cache without asking — a superseded version is a wrong tier — but asking should be cheap, and a conditional request is what makes it cheap.
- **It saves bandwidth, not server work.** The handler runs and the database is read; only then is the body hashed. A `304` costs the same inside the server as a `200` and costs a handset almost nothing. That is the trade, stated rather than implied.
- **The tag is over the body, deliberately not over a version number.** Approved wording lives in its own versioned store (§8.4) and changes without the instrument version moving. A validator derived from `version` would let a handset hold superseded clinical text indefinitely with nothing to say so.
- **`generated_at` is excluded from the `ETag`** on the content route. It changes on every request and says nothing about the content; hashing it would mean no conditional request ever matched and the feature would be inert while appearing to work.

`docs/NOTE_FOR_TAKUDZWA_ETAG.md` has what the application should store and send.

**Query parameters**

| Name | Default | Meaning |
|---|---|---|
| `language` | `en` | `en`, `sn` or `nd`. Anything else is `400`, not a fallback — a silent fallback would be indistinguishable from a translation having happened. |
| `channel` | all | `sms`, `ussd`, `app` or `clinician`. The gateway and the handset need different subsets and neither needs the other's. |
| `since` | — | ISO-8601 timestamp. Returns only messages created after it. Approved versions are immutable and a change is a new row, so this is a sound watermark for an incremental refresh. |

**Response**

```json
{
  "language": "sn",
  "count": 2,
  "generated_at": "2026-11-01T14:52:11+00:00",
  "messages": [
    {
      "code": "result.green.sms",
      "version": 1,
      "channel": "sms",
      "language": "sn",
      "text": "…",
      "placeholders": ["name"]
    }
  ]
}
```

- `language` at the top echoes the request. **`language` on a row is the language actually served**, which may be `en` where that message has not been authored in the requested language yet. The gap is reported rather than filled: there is no machine translation anywhere in this system (§8.4), so a client can see that an authoring gap exists.
- `placeholders` is the substitution contract. The client substitutes offline and must supply exactly this set; a message rendered with a placeholder left unresolved reaches a worker as literal braces.
- `count: 0` with an empty `messages` is the **correct** response until the Clinical Lead approves content version one, not an error. Only `approved` messages are ever served, so draft and review text cannot reach a handset.

**Auth: none.** Same deliberate precedent as the screening path — the mobile application never logs in, and this response contains nothing about any person.

**There is no write route, and will not be one.** `POST`, `PUT`, `PATCH` and `DELETE` all return `405`. Content enters through a migration generated from `content/`, on a pull request the Clinical Lead approves (§11.4); an HTTP endpoint that could add a patient-facing string would be a way around that approval.

**Not served here:** the strings in `content/EXCEPTIONS.md`, which by definition cannot come from the store. There are three, each reviewed.

### Identity — `/api/v2/persons` — LIVE

Master Reference §8.2. The telephone number is **not** an identity key anywhere in this group of routes.

**`POST /api/v2/persons/resolve`** — no auth

Resolve what is known about a worker to a person. Always returns a person a screening can be written against: an uncertain match produces a new person plus a queue entry, never a blocked screening.

```json
{
  "participant_code": "8NBNFM",   // the card in his pocket, if he has it
  "national_id": "63-123456-A-00", // voluntary; stored as a keyed hash only
  "name": "Tendai Moyo",
  "phone": "0771234567",
  "age_band": "30-39",
  "sex": "male",
  "site_id": 3,
  "site_text": "Globe & Phoenix",
  "language": "sn",
  "channel": "APP"                 // APP or USSD; changes the anonymous case
}
```

At least one of `participant_code`, `national_id`, `name` or `phone` is required — a bundle of demographics identifies nobody and is a `400`.

```json
{
  "person_id": 41,
  "participant_code": "8NBNFM",
  "outcome": "created_pending_review",
  "provisional": false,
  "provisional_reason": null,
  "candidates": [
    {"person_id": 12, "participant_code": "K4R2TP", "score": 0.8,
     "reasons": ["name similar (0.96)", "shares a contact number", "same age band", "same sex"]}
  ],
  "queued_match_ids": [7]
}
```

`outcome` is one of:

| Value | Meaning |
|---|---|
| `matched_participant_code` | He presented his card. **Applied.** |
| `matched_national_id` | Deterministic match on the hashed identity number. **Applied.** |
| `created` | Nothing looked like him; a clean new record. |
| `created_pending_review` | A new record, with probable matches **queued for a human and not applied**. |
| `created_provisional` | §8.2 part four: a USSD caller with no usable participant code. |

**The response carries no name and no number.** The route is unauthenticated, on the same precedent as the screening path, so a candidate is identified by participant code and the reviewer opens each side with a token.

`503` means the server's identity keys are not configured. Nothing was saved; it is retryable, and the mobile offline queue should treat it that way rather than discarding the screening.

**`GET /api/v2/persons/{participant_code}`** — Bearer, `person.read`

The person behind a card, following any merge — so a card printed before a merge still works. Returns `name` and `phone` decrypted, plus `age_band`, `sex`, `language`, `provisional`, `provisional_reason`, `has_national_id` (whether one was given, never the number), `session_count` and `merged_into_person_id`.

Bearer-protected deliberately: public, this would let anyone walk a six-character code space and harvest names and telephone numbers. **The consequence is a real gap** — the VHW application has no login, so it cannot yet show "is this the right person?" at the next outreach. It needs a device credential (item 1.13), and that flow waits for it.

**Needs `person.read`, which four roles do not hold** (built 2 November 2026; before that any authenticated account reached it). A national stakeholder is refused "any identified record", a researcher "direct identifiers and the re-identification key", a programme sponsor individual results under §14.4, and a district coordinator identified records outside their district — so all four get a `403`. A village health worker, a facility user and both prototype accounts do hold it. **Every read writes an audit row** keyed to the `person_id`, and an unknown participant code writes an `allowed=False` one, because this code space is as walkable as a referral code's.

**`GET /api/v2/persons/matches/queue?limit=50`** — Bearer, `person.read`

Probable matches awaiting a human decision — §8.2's "never merged automatically", as a worklist. Each row carries both participant codes, the `score`, the `reasons`, the `status` and `created_at`. No name and no number: a reviewer opens each side by code.

**`POST /api/v2/persons/matches/{match_id}`** — Bearer, `person.merge`

```json
{"decision": "merge", "decided_by": "sister.moyo"}
```

`merge` applies it with the queued evidence attached, so the reason the reviewer was shown the pair becomes the reason recorded against the merge. `reject` is **recorded, not discarded**: "reviewed, and they are different people" has to survive, or the same pair is queued again at the next screening. A decided row cannot be decided twice.

**`POST /api/v2/persons/merges`** — Bearer, `person.merge`

```json
{"winner_person_id": 12, "loser_person_id": 41, "merged_by": "sister.moyo", "reason": "presented the same card"}
```

Contacts and sessions move to the winner; the winner inherits only what it was missing and **overwrites nothing**. The losing record is kept and flagged, never deleted. Merging a person into themselves, or chaining a merge onto an already-merged record, is a `400`.

**`DELETE /api/v2/persons/merges/{merge_id}?reversed_by=supervisor`** — Bearer, `person.merge`

Reverses a merge, keeping both the merge and the reversal in the audit. **Contacts and sessions are not moved back** — which rows belonged to which record before the merge is not recoverable from the surviving data, so the reversal restores the two identities and a health worker reassigns the encounters.

**A merge needs `person.merge`, which the administrator role alone holds** (built 2 November 2026). A merge joins two clinical histories, and a wrong one attributes a worker's deterioration to somebody else, so `ARCHITECTURE.md` calls it a clinical safety event belonging to one named role; until this landed any authenticated login could do it. The queued-match decision needs the same capability, because applying one is the same act whatever the route is called, and a rejection is the same decision in the other direction.

Each of the three writes an audit row — `person.merge`, `person.unmerge`, `person.match_decide` — on success and on refusal. **Two facts are recorded, not one**: the payload's `merged_by` names the clinician who *judged* two records to be one person, and the audit row names the *account* that submitted it. One answers "who decided this?", the other "who did it?". `GET /api/v2/audit/persons/{id}` is where both surface, and it returned an empty list before these rows existed.

### Consent — `/api/v2/consents` — LIVE

Master Reference §8.5, §14.2. **Absence is never consent**: every response names all six permissions, and one nobody recorded reads `false`. A client never has to decide what a missing key means.

**`GET /api/v2/consents/permissions`** — no auth

The six permissions and what each covers, so a consent screen renders from the server's definition rather than a copy in the client. A copy drifts, and a consent screen that drifts asks for agreement to something other than what is recorded.

```json
[{"code": "screening_and_referral", "scope": "Screening, tier assignment, referral…",
  "required_to_screen": true, "future_phase": false}]
```

| Permission | Notes |
|---|---|
| `screening_and_referral` | Required to proceed. Without it there is no service. |
| `longitudinal_record` | Separable — a worker may accept screening and decline retention. |
| `contact_by_message` | Required for referral follow-through. Distinct from education broadcast. |
| `education_broadcast` | Separate, with a working and permanent opt-out. |
| `research_and_statistics` | Refusable without losing the service. |
| `employer_disclosure` | **Future phase. Cannot be granted** — a grant is rejected `400`. A refusal may be recorded. |

**`GET /api/v2/consents/texts/{code}`** — no auth

The approved consent text version to show. Returns `consent_text_id`, `code`, `version`, `message_code`, `status`, `approved_by`, `approved_at` — **not the wording**. The words are a message code in the content store, so consent text goes through the same review, three languages and GSM-7 checks as every other patient-facing string (§8.4).

`404` until the Clinical Lead approves one, which is why consent capture does not work before then. That is correct sequencing, not a gap: nobody is asked to agree to unreviewed wording.

**`POST /api/v2/consents`** — no auth

```json
{
  "person_id": 41,
  "consent_text_id": 3,
  "channel": "APP",
  "recorded_by": "sister.moyo",
  "decisions": {
    "screening_and_referral": true,
    "longitudinal_record": false,
    "contact_by_message": true,
    "education_broadcast": false,
    "research_and_statistics": false
  }
}
```

`consent_text_id` is **required** and must name an *approved* text — §14.2 records the version displayed, and a row saying "agreed" with nothing attached is not evidence. `channel` is `APP`, `USSD` or `PAPER`.

**All-or-nothing.** A half-recorded consent screen is worse than a failed one, because afterwards the missing permissions are indistinguishable from refusals. A `400` leaves nothing written.

**`client_consent_uuid` and `decided_at` (new 30 December 2026, real bug fix).** Both optional, both only meaningful to a client that queues work offline.

```json
{
  "person_id": 41,
  "consent_text_id": 3,
  "client_consent_uuid": "6f1c…-the-phone-s-own-id",
  "decided_at": "2026-12-28T09:14:02",
  "decisions": { "screening_and_referral": true }
}
```

- **`client_consent_uuid`** makes a replay idempotent. Send the same one again and the same rows come back; no second row is written. `record_many` suffixes it per permission internally, so one screen is one identifier to the client and individually idempotent on the server.
- **`decided_at` is when the *worker* decided**, as against when the server records it. Online the two are the same and it may be omitted.

**Why this exists.** A consent queued before a withdrawal and replayed after it used to **silently restore the withdrawn permission**: `record()` appended unconditionally and `_standing()` took the newest non-withdrawn row, so the replay became the standing grant. The phone cannot know a withdrawal happened. Server time cannot settle it either, because the replay genuinely does arrive later — only `decided_at` can.

**New response code: `409`.** A grant decided before a later withdrawal is refused. The withdrawal stands, and the refusal is recorded in the audit log as `consent.replay_refused` — not dropped, because "what happened to this consent?" must have an answer (`docs/SECURITY.md` §14.3).

> **A `409` here means the entry should be dropped from the queue, not retried.** It is not a `400`: the request was well-formed and the world moved on.

**`is_replay` (added 30 December 2026, after review).** The device's own statement that a submission replays work it queued earlier.

**Why a timestamp was not enough, and why this field exists.** The first version compared `decided_at` against the withdrawal and honoured a grant stamped later. **A phone whose clock runs fast** stamps a decision queued *before* a withdrawal with a time *after* it — so that rule restored the withdrawn permission through a client clock instead of through server time, which is the defect it was written to prevent. A test now fails if it returns.

So **`decided_at` is recorded and never used to permit.** It can contribute to a refusal, never to an approval. A value more than `CONSENT_CLOCK_SKEW_SECONDS` ahead of the server's own time is written into the audit row so a wrong clock is discoverable.

**How the server decides, after a withdrawal:**

| what the client sends | treated as | result |
|---|---|---|
| **`is_replay: true`** | a replay | **`409`** — whatever `decided_at` says |
| `decided_at` at or before the withdrawal | demonstrably queued | **`409`** |
| `client_consent_uuid`, no `decided_at`, unmarked | a queueing client that did not say when | **`409`** |
| none of the above | a worker deciding now | **honoured** |

The last row matters as much as the first: a worker who withdraws and later changes their mind in person must be able to grant again, and an earlier version of this rule refused exactly that.

**A client that replays without setting `is_replay` will have the grant honoured.** The server cannot detect an unmarked replay — it is indistinguishable from a real decision. The flag is the mechanism.

**A refused replay flags the person.** `persons.needs_reconsent` is set with reason `replayed_grant_after_withdrawal`, and `GET /api/v2/persons/{code}` carries it. The withdrawal standing is correct; what the worker intended when they pressed the button is not knowable from a timestamp, so it becomes a question for a human.

A **refusal is recorded as deliberately as a grant**: "asked and declined" is the answer an ethics committee wants, and it stops the same question being asked at every visit.

Response (also returned by withdraw and by the per-person read):

```json
{
  "person_id": 41,
  "participant_code": "8NBNFM",
  "standing": {"screening_and_referral": true, "longitudinal_record": false, "...": false},
  "may_screen": true,
  "may_keep_longitudinal_record": false,
  "history": [
    {"record_id": 7, "permission": "screening_and_referral", "granted": true,
     "consent_text_code": "CORE", "consent_text_version": 1, "channel": "APP",
     "recorded_at": "2026-11-01T14:52:11", "recorded_by": "sister.moyo", "withdrawn_at": null}
  ]
}
```

`may_keep_longitudinal_record: false` is the one place the layering changes what a caller does: the session is recorded with **no `previous_session_id`** and no deterioration comparison. The screening still happens and the result is still real; it simply has no history attached.

Unauthenticated on the same precedent as the screening path — a consent screen is part of a screening, and the VHW application never logs in. Requiring a token for consent while screening itself is open would be incoherent.

**`POST /api/v2/consents/withdraw`** — Bearer, `consent.write`

```json
{"person_id": 41, "permission": "education_broadcast", "withdrawn_by": "supervisor"}
```

The original row is **kept and stamped**, never deleted: §14.3 requires the withdrawal mechanism to be demonstrable, and "granted, then withdrawn on this date" is a different story from "never granted". Withdrawing something never granted succeeds quietly — a worker opting out of what he never opted into should not get a failure.

**Bearer-protected, and that is a named gap.** A worker's own withdrawal should not need a token, but an open endpoint keyed on a person id would let anyone stop anyone's referral reminders — a harm to the person it pretends to serve. The worker-facing route is the USSD and SMS opt-out, which reaches the same service function server-side through the gateway, and it lands with item 1.9. Until then withdrawal is staff-operated and §14.2's "working and permanent opt out" is unfinished.

**`GET /api/v2/persons/{participant_code}/consents`** — Bearer, `consent.read`

Everything recorded for one person, by the code on their card. Follows a merge, so a decision recorded against a record that later lost a merge is still found — a worker's decision must not be lost because a clerk joined two records.

**Both need a capability, not merely a token** (built 3 November 2026; before that any authenticated account reached them). §16.3 gives `consent.read` and `consent.write` to the village health worker — the person who has to know whether the worker in front of them agreed to be screened — so every other role gets a `403`. Each writes an audit row, and **a withdrawal especially**: §14.3 requires the withdrawal mechanism to be *demonstrable*, and "granted, then withdrawn on this date" is a different story from "never granted".

### Screening — `POST /api/v2/screenings` — LIVE

Master Reference §10.3. **The deterministic cascade is the tier of record. No model sits between a set of answers and a tier on this route, by construction and by test.**

**No auth** — the village health worker's application never logs in, and a screening must work in a gold-panning area with no dashboard session. Same precedent as `POST /api/screen`.

```json
{
  "person_id": 41,
  "client_session_uuid": "8f3c1e2a-...",
  "answers": {"T1": "some", "T2": "mid", "T3": "no_"},
  "channel": "APP",
  "screened_by": "sister.moyo",
  "site_id": 3,
  "site_text": "Globe & Phoenix",
  "programme_id": null,
  "outreach_visit_id": 7,
  "instrument_code": "SILICA-ASM",
  "started_at": "2026-11-01T08:00:00Z",
  "offline": false
}
```

`client_session_uuid` is **required** (minimum 8 characters). It is generated on the device when the session starts and replayed on retry, and it is the only thing that makes a duplicate submission safe. A channel that cannot produce one will create duplicates — which the v1 path did, eighteen times for one miner during a model-flakiness window.

`answers` maps question code to the recorded value. **An explicit unknown or refused option belongs here too**: the engine derives `unknown` from the instrument rather than from absence (§12.2 item 10), because an unanswered red-flag question must never read as a negative.

`instrument_code` may be omitted only when the database holds exactly one instrument. An instrument is chosen deliberately, never guessed.

`channel` must be `"APP"` or `"USSD"` (case-insensitive); anything else is a **`400`, refused before the session row exists**. The channel decides which questions this screening was required to answer — §13.1 lets the Clinical Lead define a shorter USSD subset as data, because a long instrument plus consent does not fit a 180-second session — so an unrecognised channel has no defined subset and would be handed every unlimited question and none of the limited ones: a silently different instrument, scored without complaint. Nothing is lost by refusing, because nothing has been written yet and a client sends a constant. This is the one channel problem that cannot be made safe by recording it. **Added 2 November 2026**; previously an unknown value was scored.

**Channel equivalence is a law, not a convention.** For a fixed set of answers the result does not depend on the channel — asserted over every answer the instrument offers in `backend/tests/test_channel_equivalence.py`, through the engine and through this route, including provenance. The subset changes which questions are asked and nothing else.

**Response**

```json
{
  "session_id": 112,
  "person_id": 41,
  "participant_code": "8NBNFM",
  "primary_tier": "ORANGE",
  "results": [
    {"condition": "silicosis", "tier": "ORANGE", "score": 14,
     "method": "deterministic_rules",
     "instrument_code": "SILICA-ASM", "instrument_version": 1,
     "scored_tier": "YELLOW", "tier_rule_label": "…",
     "override_fired": false, "override_rule_codes": [],
     "deterioration_compared": true, "deterioration_changed": true,
     "deterioration_summary": "Worsened since the previous screening on: …"}
  ],
  "instrument_code": "SILICA-ASM",
  "instrument_version": 1,
  "replayed": false,
  "longitudinal_linked": true,
  "referrals": [
    {"referral_code": "SG-4K7Q", "condition": "silicosis", "tier": "ORANGE",
     "facility": "Kwekwe District Hospital", "deadline": "2026-11-15T14:52:11"}
  ],
  "messages": [{"code": "result.orange.sms", "available": false,
                "reason": "not in the content store yet"}],
  "not_sent_reason": "no message was sent: the v2 pipeline does not send yet …",
  "started_at": "2026-11-01T08:00:00",
  "completed_at": "2026-11-01T08:04:33"
}
```

**`results` is a list, not a tier.** This is the single most important shape change in the v2 API: a session produces one result per condition assessed, which is what makes adding tuberculosis rows rather than a migration of patient records. `primary_tier` is the highest across conditions — a worker at RED for one condition is at RED, whatever the others say.

`scored_tier` is the tier *before* deterioration escalation and overrides, so the cascade is auditable step by step rather than only at its end.

`longitudinal_linked: false` means the worker declined retention (§14.2), so no previous session was linked and no deterioration comparison was possible. **The screening still happened and the result is still real** — it simply has no history attached.

**Every submission is audited** (built 3 November 2026; before that this route, the most important clinical write in the system, recorded nothing while `screening.submit` sat declared in the audit's action set). The row names the session, the person, the channel, the tier reached, the conditions assessed, the referrals raised and the instrument version — never an answer, a name or a number. The actor is `device_unauthenticated`, because the handset has no login and a NULL actor must mean one thing; it gains a real account at item 1.13's device credential. A **replay writes no row**, matching the clinical behaviour: a flaky network must not turn one screening into a run of entries that look like several. An **incomplete session writes an `allowed=False` row naming the missing questions**, which the dashboard's `incomplete_sessions` count cannot tell you.

**A failed audit write does not fail this request**, and this is the only route where that is true. By the time the row is written the screening is committed, and §10.3's "a completed screening is never discarded" settles it: the worker gets his tier and the failure is logged at ERROR. Everywhere else — every read of an identified record — a failed audit write refuses the request, because nothing is lost by refusing and an unaudited read is what §16.3 forbids.

`replayed: true` means this submission matched an existing `client_session_uuid`. **Nothing was written.** The response is the stored result of the first session, read from the rows rather than re-classified — because the instrument may have been superseded between the submission and the retry, and a worker must be told what he was told.

`messages` says what *would* be sent and whether the reviewed words exist. **There is no fallback sentence**: §8.4 means a worker reads reviewed words or nothing, and a placeholder shipped "for now" is how unreviewed text reaches people. `not_sent_reason` is non-null until item 1.6b (the words) and the `drop_v1` migration (which rebuilds `notifications` so a row can name a person rather than a v1 miner).

**Status codes, and what a mobile offline queue should do with each**

| Code | Meaning | Retry? |
|---|---|---|
| `200` | Screened, or replayed. | Done. |
| `400` | Request wrong, or **screening incomplete**. The body carries `{"message", "session_id", "missing", "answers_saved": true}`. | No — the answers are saved; complete *that* session rather than resubmitting. |
| `403` | Consent for screening has not been recorded. | No — go back to the worker. |
| `422` | Schema violation (missing key, empty answers). | No. |
| `503` | Server misconfigured: identity keys absent. **Nothing was saved.** | Yes. |

`400` on an incomplete screening is the one a queue must not misread. §13.1: a partially answered instrument must never produce a tier — and rule 7: the answers given are kept regardless.

### `GET /api/v2/referrals/{referral_code}` — LIVE, no auth

What a facility sees when staff key in the code. Unauthenticated for the same reason the v1 lookup page is — facility staff have no account — and with the same recorded weakness: no rate limiting and no lockout on a code-keyed public endpoint (§15.4, item 1.13).

Returns `referral_code`, `condition_code`, `person_id`, `result_id`, `facility`, `deadline`, `status`, `attended_at`, the outcome fields, and **`contributing_reasons`** — the tier, the scored tier, the condition, whether an override fired and which rules, and the instrument version. A facility reading this knows what to look for rather than receiving a bare instruction to investigate.

### `POST /api/v2/referrals/{referral_code}/close` — LIVE, no auth

```json
{"outcome": "attended_imaging_abnormal", "recorded_by": "nurse", "notes": "Upper zones."}
```

§10.4: **closing a referral captures the radiological or clinical outcome and returns it to the person's record, not merely that they attended.** Without it the pilot produces an operational result and no labelled dataset. With it, every completed referral is a training example nobody else in the country holds — which is why the vocabulary is closed and not free text. Free text is easier for the person filling it in and produces nothing a model can learn from.

`GET /api/v2/referrals/outcomes/vocabulary` serves the five values, so the facility page renders from the server's definition rather than a copy that can drift out of step with what the database accepts:

`attended_imaging_normal` · `attended_imaging_abnormal` · `attended_no_imaging` · `not_attended` · `other`

An outcome beginning `attended` sets `attended_at` if the confirm step was skipped — the two were independently recordable in v1 and could disagree.




### Roles, users and the audit trail — LIVE

Master Reference §16.3, §16.6.

**`GET /api/v2/roles`** — no auth

Every role, its capabilities, its scope field, and §16.3's own **"cannot see"** column. Unauthenticated because it describes the model rather than any data: a reviewer or an ethics committee reading what a role is refused should not need an account.

```json
[{"code": "national_stakeholder", "label": "National stakeholder",
  "capabilities": ["aggregate.read"], "scope_field": null,
  "cannot": "Any identified record.", "prototype": false}]
```

Seven roles have logins. §16.3's table has eight rows; the eighth is **the person screened**, who has no account — a worker reaches their own record through USSD and the card in their pocket, so their access is bounded by the participant code rather than by a role. `prototype: true` marks `hospital` and `cimas`, which exist only for the transition and are refused to any new user.

**`POST /api/v2/users`** — Bearer, `admin.manage`

```json
{"email": "nurse@example.org", "password": "…", "role": "facility_user", "facility_id": 3}
```

A **scoped role with no scope is a `400`**: it passes every capability check and is bounded by nothing, which is worse than no account at all. `site_ids` (a list) for a village health worker, `facility_id` for a facility user, `district` for a coordinator, `programme_id` for a sponsor.

**`GET /api/v2/users`** — Bearer, `admin.manage`.
**`DELETE /api/v2/users/{id}`** — Bearer, `admin.manage`. **Deactivates, never deletes**: an audit row names a user id, and a deleted user would let somebody erase their own trail by removing their account. An administrator cannot deactivate themselves — with one administrator that would lock the system out of user management.

**`GET /api/v2/audit/persons/{person_id}`** — Bearer, `person.read`

Every access to one person's record. "Who has read my record?" is a question a worker is entitled to an answer to, and §16.3's audit exists so the answer is not "we cannot tell". **Reading the trail is itself audited** — an audit log nobody's reads are recorded in is a log that can be mined quietly.

**Not available to an administrator**, deliberately: §16.3's "administrative access is not a licence to read records". An administrator who needs a record has to be given a clinical role as well, which is a decision somebody makes rather than a capability that arrives with the job.

**`GET /api/v2/audit/refusals`** — Bearer, `admin.manage`

Every refused access, newest first. **These are the rows that matter**: a role boundary nobody can show being enforced is a boundary nobody can show exists.

```json
[{"entry_id": 91, "actor_email": "r@example.org", "actor_role": "researcher",
  "action": "admin.user_create", "object_type": "capability",
  "object_id": "admin.manage", "person_id": null,
  "at": "2026-11-01T18:42:02", "request_id": "a1b2c3d4e5f60718",
  "allowed": false, "details": {"role": "researcher", "capability": "admin.manage"}}]
```

`details` carries codes, counts and ids and **never a name, a number, an answer or a password** — checked by a forbidden-key list rather than trusted, because the log must not become a second copy of the register. A failed-login row records neither the address tried nor the password.

### Changes to existing auth routes

**`GET /api/auth/me` gained fields** (additive; `email` and `role` unchanged): `scope`, `capabilities`, `cannot` and `prototype_account`. A client renders the boundary from the server's definition rather than from a copy.

**`POST /api/auth/login` now authenticates against the `users` table** with `scrypt`-hashed passwords. The two environment-variable accounts still work, but **only while the `users` table is empty** — the moment a real user exists they stop, and a token issued to one stops with them. That is not a feature flag: a flag nobody turns off is how a prototype credential reaches production.

Both successful and failed logins are audited. §15.4 already records that this surface has no rate limiting or lockout; credential stuffing against it is at least visible now.

**`SECRET_KEY` has no fallback.** It previously defaulted to `"dev-secret"` — a value published in this repository, which meant anyone could mint an administrator token against a misconfigured instance. A missing key is now a `503` at signing time.

**The first administrator is created by `backend/scripts/create_admin.py`**, which needs database access. The prototype accounts do not hold `admin.manage`, so they cannot create one, and both alternatives were worse: widening them defeats the point of retiring them, and an unauthenticated user-creation route while the table is empty opens a window in which whoever reaches a fresh instance first owns the system.

Clients pass `X-Request-Id` to correlate the audit rows one request writes, which is what makes a mobile synchronisation traceable from the handset's own log.


### The active instrument — `GET /api/v2/instrument/active` — LIVE, no auth

Master Reference §10.1. What the mobile application fetches before an outreach visit so the handset can run the same cascade with no connectivity — **offline is the normal case** — and what unblocks the JavaScript port of `services/predicates.py` (item 1.14a).

**Conditional GET and gzip, additive as of 31 December 2026.** Identical to the content route's, documented in full under `GET /api/v2/content` above. This is the larger of the two and the one a handset cannot screen without, so it is the fetch most worth not repeating on a bad line. `channel` and `language` each produce a different entity and therefore a different `ETag`: `channel_questions` differs between `app` and `ussd`, and two languages sharing a validator would serve a handset the wrong text.

| Parameter | Default | Meaning |
|---|---|---|
| `channel` | `app` | `app` or `ussd`. **Annotates, does not filter** — see below. |
| `code` | — | Required only when the database holds more than one instrument. An instrument is chosen deliberately, never guessed. |

```json
{
  "code": "SILICA-ASM",
  "version": 1,
  "status": "approved",
  "approved_by": "…",
  "approved_at": "2026-11-01",
  "ruleset_version": "SILICA-ASM-v1",
  "channel": "ussd",
  "channel_questions": ["Q1", "Q2", "Q5"],
  "instrument": { "…the whole document…" }
}
```

**`instrument` is the complete document, including questions this channel does not ask.** That is a safety decision, not an oversight. Removing them would be the obvious optimisation and would silently change what the rules do: a question absent from the document can never be `unknown`, so a safety rule of the form `{"unknown": "Q"}` — the §12.2 item 10 protection that stops an unanswered red flag reading as a negative — would stop firing. A transport optimisation that disarms a red-flag rule is the worst kind of bug, because nothing fails and the tier is simply wrong.

So `channel_questions` names what to *render* while the rules are evaluated over the whole document, exactly as `services/rules_engine.py` does. The two interpreters are given identical input, which is the only way "channels are equivalent" can be guaranteed rather than asserted.

**Branching is not resolved here.** A question whose `branching` predicate depends on an answer cannot be known before the answers exist; the device evaluates it as it goes.

`instrument` is in the shape the rules engine consumes, so the device's interpreter is a *port* rather than a reimplementation.

`404` when nothing is approved — the state until instrument version one lands, and correct rather than a fault. A device must never be handed a draft to screen against.

**`GET /api/v2/instrument/versions`** — no auth. Every stored version with its status and approver, and **no clinical content**. Exists so "which instrument is this server serving?" is answerable without database access — the question §10.1 says every clinical output must be traceable to.

### A worker's history — `GET /api/v2/persons/{participant_code}/sessions` — Bearer, `screening.read`

Encounters newest first, each with its **per-condition results** — a list, not a tier. Follows a merge, so a card printed before one still finds the history the merge joined, which is the reason to perform a merge at all.

```json
{
  "person_id": 41,
  "participant_code": "8NBNFM",
  "longitudinal_consent": true,
  "session_count": 3,
  "sessions": [
    {"session_id": 112, "channel": "APP", "site": "Globe & Phoenix",
     "instrument_code": "SILICA-ASM", "instrument_version": 1,
     "started_at": "…", "completed_at": "…", "previous_session_id": 108,
     "primary_tier": "ORANGE",
     "results": [{"condition": "silicosis", "tier": "ORANGE", "…": "…"}],
     "referral_codes": ["SG-4K7Q"]}
  ]
}
```

`longitudinal_consent: false` is why a history may be shorter than the number of encounters: without it the sessions are never linked, and a trend drawn across them would be an inference the worker refused (§14.2).

**Refused to `national_stakeholder`, `researcher`, `programme_sponsor` and `administrator`** — §16.3's "cannot see" column, including "administrative access is not a licence to read records". Every read writes an audit row.

### The day — `GET /api/v2/dashboard/{today|week|month}` — Bearer, `aggregate.read`

**Counts per condition *and* tier, not per tier alone.** The v1 dashboard counts tiers, which works only while there is one condition: `high_risk_count` becomes ambiguous the day tuberculosis is added — high risk of *what*?

```json
{
  "period": "today", "from_date": "…", "to_date": "…",
  "sessions": 14, "people": 12, "incomplete_sessions": 1,
  "by_condition_and_tier": [
    {"condition": "silicosis", "tier": "GREEN", "count": 8},
    {"condition": "silicosis", "tier": "ORANGE", "count": 3}
  ],
  "referrals_raised": 4, "referrals_attended": 1,
  "referrals_closed_with_outcome": 1,
  "referrals_open_now": 9, "worsened": 2
}
```

**The referral numbers are scoped by their own timestamps — and `referrals_open_now` deliberately is not.** A referral attended today was usually raised last week, so counting attendance against the period's sessions reports the wrong day; `referrals_raised`, `referrals_attended` and `referrals_closed_with_outcome` therefore count `created_at`, `attended_at` and `outcome_recorded_at` falling inside the window. The backlog is the exception: a referral still open from three weeks ago still needs chasing, which is the number a coordinator acts on, so it is the standing total and is named `_now` so it cannot be read as a count for the period. **Corrected 2 November 2026** — until then all three counted every referral in the database, which reported an all-time figure under a `period: "today"` label. No client read the field yet.

**`incomplete_sessions` is counted rather than hidden.** A session that produced no result because an applicable question was unanswered (§13.1) is absent from every tier count, so without a separate number a channel that keeps producing them looks like a channel nobody is using.

Returns **no identified record** — only counts — which is why it sits behind `aggregate.read`, the capability a district coordinator, a national stakeholder and a programme sponsor all hold while none of them may read a person.

**A programme sponsor sees only their own cohort** (built 2 November 2026). §16.3's rows are not equivalent: a district coordinator is refused *identified* records outside their district and may still see the national picture, while a sponsor is refused "anything outside their cohort" — the aggregate included, because §14.4 means an employer or insurer paying for screening must not be handed a picture of anybody else's workforce along with their own. Every count, the referral numbers included, is narrowed through the sessions in that programme. A national stakeholder and a researcher are deliberately **not** narrowed: the national picture is what those roles are for. Whether aggregates should also be narrowed by district is an open question for the team, not a gap in this route.

**This needs a token, and v1's `GET /api/dashboard/today` does not.** That is a deliberate difference: the v2 response names conditions, and an open endpoint returning per-condition clinical counts is a disclosure once a second condition exists. The mobile Home screen therefore needs a device credential — item 1.13, the same gap `routers/persons.py` records for the identity lookup.


### An outreach visit, and what it produced — `GET /api/v2/outreach`, `GET /api/v2/outreach/{visit_id}` — Bearer, `aggregate.read`

Master Reference §13.3. **Why this exists when `GET /api/outreach` works.** The v1 shape reports `screened_count` and a `tier_distribution`, which answers "did people turn up" and, for the second question, only while there is one condition. A district coordinator asks what the visit *found*. Without a v2 shape the dashboard rebuild (item 1.15) would call v1 for outreach and v2 for everything else, mixing a single-tier response with a per-condition one in the same view.

```json
{
  "visit_id": 7, "site": "Globe & Phoenix", "scheduled_date": "2026-11-10T00:00:00",
  "expected_headcount": 40, "health_workers": "sister.moyo",
  "sessions": 38, "people": 36, "incomplete_sessions": 2,
  "by_condition_and_tier": [
    {"condition": "silicosis", "tier": "GREEN", "count": 21},
    {"condition": "silicosis", "tier": "ORANGE", "count": 9}
  ],
  "referrals": 11,
  "recorded_screened_count": 38,
  "announcements_sent": {"three_day": true, "one_day": true},
  "report_generated": true
}
```

**`sessions` is counted from the sessions; `recorded_screened_count` is the stored column.** `outreach_visits.screened_count` is incremented by the screening route, which makes it a running tally rather than a fact: a session reassigned to another visit, or one that produced no result, leaves it wrong. Both numbers are reported so a divergence is **visible rather than hidden** by whichever one a caller happens to read. They should agree; when they do not, the sessions are right.

**`incomplete_sessions`** is counted for the same reason as on the dashboard: a session that produced no result is absent from every tier count, so a visit generating many of them looks like a quiet visit rather than a usability finding.

Returns **no identified record**, which is why it sits behind `aggregate.read` — the capability §16.3's district coordinator holds while being refused every person. Every read writes an audit row.

**A programme sponsor is refused with a `403`**, rather than narrowed. `outreach_visits` carries no programme and its `site` is free text by deliberate design (see the Outreach section), so there is no column a cohort scope could narrow on and serving the rollup would include every other site — which §16.3's "anything outside their cohort" forbids. Deny by default, with the refusal recorded. Resolved by item 1.11, which maps `outreach_visits` onto the v2 tables. A district coordinator is served: outreach planning is what that role is for.

**Read-only, deliberately.** Planning a visit and sending its announcements stay on `POST /api/outreach` and `POST /api/outreach/{id}/send-now` until the adapter (item 1.11). They write to `outreach_visits`, which v2 does not replace, and a duplicate write path is how two of them start disagreeing about one row.


---

## Summary table

| Route | Method | Status |
|---|---|---|
| `/api/health` | GET | LIVE |
| `/api/auth/login` | POST | LIVE (hashed passwords, `users` table; prototype accounts self-disarm) |
| `/api/auth/me` | GET | LIVE (gained scope, capabilities, cannot, prototype_account) |
| `/api/workers` | POST | LIVE |
| `/api/workers/{phone}` | GET | LIVE |
| `/api/mines` | GET, POST | LIVE |
| `/api/miners` | GET | LIVE (dashboard Miners directory) |
| `/api/screenings` | GET | LIVE (dashboard All Screenings log) |
| `/api/screen` | POST | LIVE (four-tier, hard safety overrides, deterioration detection, advice line + Shona explanation, result SMS for all four tiers) |
| `/api/ussd` | POST | LIVE (four-tier) |
| `/api/referrals` | GET | LIVE (facility matching + reminder/escalation cascade) |
| `/api/referrals/{id}` | PATCH | LIVE (new status lifecycle) |
| `/api/referrals/lookup/{code}` | GET | LIVE (unauthenticated, referral-code pivot) |
| `/api/referrals/lookup/{code}/confirm-attendance` | POST | LIVE (unauthenticated) |
| `/api/outreach` | POST, GET | LIVE |
| `/api/dashboard/today` | GET | LIVE (unauthenticated, VHW Home-screen numbers) |
| `/api/dashboard/week` | GET | LIVE (real Population Health Intelligence narrative) |
| `/api/v2/content` | GET | LIVE (first v2 route — approved patient-facing strings, read-only) |
| `/api/v2/persons/resolve` | POST | LIVE (unauthenticated; probable matches queued, never applied) |
| `/api/v2/persons/{participant_code}` | GET | LIVE (Bearer, `person.read` — decrypts a name and a number; audited) |
| `/api/v2/persons/matches/queue` | GET | LIVE (Bearer, `person.read` — the human review worklist) |
| `/api/v2/persons/matches/{match_id}` | POST | LIVE (Bearer, `person.merge` — merge or reject one pair) |
| `/api/v2/persons/merges` | POST | LIVE (Bearer, `person.merge` — administrator only, audited) |
| `/api/v2/persons/merges/{merge_id}` | DELETE | LIVE (Bearer, `person.merge` — reverse one, audited) |
| `/api/v2/consents/permissions` | GET | LIVE (the six permissions, for rendering a consent screen) |
| `/api/v2/consents/texts/{code}` | GET | LIVE (the approved consent text version; 404 until one exists) |
| `/api/v2/consents` | POST | LIVE (unauthenticated; all-or-nothing, names the text version shown) |
| `/api/v2/consents/withdraw` | POST | LIVE (Bearer, `consent.write` — audited; the worker-facing opt-out is 1.9) |
| `/api/v2/persons/{participant_code}/consents` | GET | LIVE (Bearer, `consent.read` — standing position plus full history; audited) |
| `/api/v2/screenings` | POST | LIVE (the §10.3 pipeline; one result per condition; idempotent) |
| `/api/v2/referrals/{referral_code}` | GET | LIVE (facility-facing, with contributing reasons) |
| `/api/v2/referrals/{referral_code}/close` | POST | LIVE (structured outcome — the labelled dataset) |
| `/api/v2/referrals/outcomes/vocabulary` | GET | LIVE (the five permitted outcomes) |
| `/api/v2/roles` | GET | LIVE (the roles and §16.3's "cannot see" column) |
| `/api/v2/users` | POST, GET | LIVE (Bearer, `admin.manage`) |
| `/api/v2/users/{id}` | DELETE | LIVE (Bearer — deactivates, never deletes) |
| `/api/v2/audit/persons/{id}` | GET | LIVE (Bearer, `person.read` — not an administrator) |
| `/api/v2/audit/refusals` | GET | LIVE (Bearer, `admin.manage`) |
| `/api/v2/instrument/active` | GET | LIVE (the whole instrument, for a device to interpret offline) |
| `/api/v2/instrument/versions` | GET | LIVE (provenance only, no clinical content) |
| `/api/v2/persons/{participant_code}/sessions` | GET | LIVE (Bearer, `screening.read` — per-condition results) |
| `/api/v2/dashboard/{today\|week\|month}` | GET | LIVE (Bearer, `aggregate.read` — counts per condition and tier) |
| `/api/v2/outreach`, `/api/v2/outreach/{visit_id}` | GET | LIVE (Bearer, `aggregate.read` — a visit's rollup; planning stays on v1) |
