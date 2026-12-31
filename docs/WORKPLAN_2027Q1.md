# Workplan — 2027 Q1 (backend, AI and ML)

> Written 30 December 2026. **Owner: Panashe.** Status read from the code on that date, not from the other documents — where this disagrees with `docs/IMPLEMENTATION_PLAN.md`'s prose rows, this is the later reading.
>
> Every number in this file that describes the world comes from `docs/FIGURES.md`. Effort figures are engineering estimates and are labelled as such.

## How to read the columns

- **Effort** is engineering days for one person who already knows this codebase, excluding review and excluding anything waiting on someone else.
- **Before first patient?** means: must this exist before the first real, non-demonstration patient record. A "yes" here is a gate, not a preference.
- **Blocked on** names a person or an external body. An item with no blocker can start the day the one before it merges.

## The gates, before anything on this list ships to a real person

Four things are true today and each one independently stops a real screening. They are not work items; they are the conditions the work items run under.

| Gate | State | Who clears it |
|---|---|---|
| `scripts/pilot_readiness.py` exits zero | **Red.** 65 demonstration messages and the CORE consent text are on production. Issue #73. | Gabriel authors the words; Panashe loads and deletes |
| Patient-facing wording exists in three languages | **None written.** Item 1.6b. | Gabriel |
| The instrument's citations are real | **Every one reads `TODO-CLINICAL`**, in v1 and v1.1 | Gabriel |
| Clinical sign-off is recorded where it belongs | **PR #66 carries no review and no comment** | Gabriel, one comment |

## Order

The order below is the team lead's, with one deviation argued for in "Deviations" at the end.

Stage 2 defects → A1 → C1 → C5 → B2 → B1 → A6 → A5 → B4 → A4 → C2 → C3 → D1 → D2 → D3 → D4 → D5 → then A2, A3, A7 as blockers clear.

---

## Stage 2 — the two live defects

### 2a. `GET /api/dashboard/today` drops every v2 referral

**In plain words.** The route builds the "Refer Now" list with an inner join from `referrals` to `miners` and `screenings`. A referral created by the v2 pipeline has neither — it is keyed to `result_id` and `person_id` — so every one of them is discarded before the count is taken. The route answers `200` with a number that is quietly too low, which is why this went unnoticed while the sibling 500 on `GET /api/referrals` was fixed within a day.

**Measured on production, 30 December:** `refer_now.count` reports **16**. Six RED, still-open v2 referrals are dropped. The correct figure is **22**, so the phone has been under-reporting by 27% since 11 December.

| | |
|---|---|
| Files | `backend/routers/dashboard.py`; `backend/tests/test_dashboard_today_drops_v2_referrals.py` (flip the strict xfail); a note for Takudzwa in `docs/` |
| Migrations | none |
| Tests | the strict xfail flips to a passing assertion; a v1-only case to prove nothing regressed; a mixed v1+v2 case; a v2 row whose result cannot be read showing `UNKNOWN` |
| Effort | 0.5 day |
| Dependencies | none |
| Blocked on | nobody. Takudzwa must retest the Home screen after it deploys |
| Before first patient? | **Yes** — a referral a worker is waiting on must be counted whichever pipeline made it |

**Constraints.** Outer join, tier read from the result row, participant code and never a decrypted name (this route is unauthenticated), `UNKNOWN` where a tier cannot be read and never a guess, response shape unchanged.

### 2b. Consent replayed after a withdrawal restores the permission

**Decision needed before any code.** Three options, with what each means for a phone that has been offline. See "Stage 2b — the three options" below. Whatever is chosen needs a client consent UUID for idempotency, and an older grant must never outrank a later withdrawal.

| | |
|---|---|
| Files | `backend/services/consent.py`, `backend/routers/consents.py`, `backend/models_v2.py`, a migration for the UUID column and a withdrawal-aware index |
| Migrations | one: `consent_records.client_consent_uuid` UNIQUE, and whatever the chosen option needs |
| Tests | the strict xfail in `test_consent_replay_after_withdrawal.py` flips; replay-is-idempotent; a withdrawal beating a later replay; a refused replay recorded in the audit log |
| Effort | 1.5 days once the option is chosen |
| Dependencies | none |
| Blocked on | **Panashe's choice of option** |
| Before first patient? | **Yes.** `CLAUDE.md` requires the withdrawal mechanism to be demonstrable |

---

## A. Finish the core

| # | Item | Effort | Blocked on | Before first patient? |
|---|---|---|---|---|
| A1 | Retire `ai_risk_engine.py`, its prompt and its tests | 0.5 | nobody | No, but it closes a `FIGURES.md` row |
| A2 | USSD v2 as the default path | 4 | **Gabriel** (1.6b words) | **Yes** |
| A3 | Content strings wiring + the code list for Gabriel | 2 | **Gabriel** (authoring) | **Yes** |
| A4 | Messaging on v2 | 6 | A3 | **Yes** |
| A5 | Device credential for the app | 3 (design 1, build 2) | Takudzwa for the app half | No |
| A6 | v2 worklist route | 2 | A5 for the app to call it | No |
| A7 | `drop_v1` plan and its trigger | 1 (plan only) | 1.14, 1.15 | No |

**A1 — retire the model module.** A deletion, not a refactor: no router imports it, and `test_one_classifier.py:362`, `test_screening_v2.py:673` and `test_v1_adapter.py:392,403` already assert that nothing does. Deleting `services/ai_risk_engine.py`, `prompts/risk_engine_prompt.txt` and `tests/test_ai_risk_engine.py` closes the open `risk_engine_prompt.txt` row in `docs/FIGURES.md` — that prompt still carries two prevalence figures absent from the master document's Appendix B, which is why the row exists and why deleting the file is what closes it. The figures are not restated here; the row names them. `services/population_intelligence.py` only *mentions* it in comments; those get repointed, nothing of its behaviour changes. **Guard to add:** a test that the module is gone, so it cannot return.

**A2 — USSD v2 default.** Delete `_classify` and `_DANGEROUS_TRIGGERS` from `services/ussd_handler.py` and the find-or-create-by-phone shortcut, using `services/identity.py` instead so a caller with no card becomes a provisional person rather than being attached to whoever last held the handset. Flip `USSD_V2_ENABLED` to default true, then remove the flag. **Cannot ship before A3**: the v2 USSD path reads every prompt from the content store, so with no approved words a caller sees nothing.

**A3 — content strings.** Build the wiring and the loader; produce the list of message codes Gabriel must approve. **Do not write the words.** The five services (`tier_messages`, `advice_engine`, `explanation_shona`, `education_messages`, `notifications`) become thin selectors keyed by tier or answer to a message code. Verified 30 December: none of the five imports `content_store` today.

**A4 — messaging on v2.** Rebuild `notifications` with a contact or facility recipient (so it no longer requires a v1 `miners` row), send through the existing durable outbox, add a delivery-receipts webhook, and gate education on consent, opt-out, quiet hours, a frequency cap, and never on the same day as a referral reminder. Stop contacting a number after repeated failures. **Sandbox stays until Panashe switches it** — `AT_USERNAME=sandbox` today, and a sandbox send to an unregistered number returns `201` and never arrives.

**A5 — device credential.** Design first. A per-device token issued by an administrator, scoped to the capabilities the app actually needs, revocable, held in `expo-secure-store`, with a written lost-phone procedure. V2_GAPS rows 9–11 all wait on it. Backend half only; the app half is Takudzwa's.

**A6 — v2 worklist.** Open referrals and today's sessions by site, role-scoped. V2_GAPS row 8 records that no v2 route lists open referrals, so the app's Worklist has no replacement and is the reason it still reads v1.

**A7 — `drop_v1`.** Plan only this quarter. The trigger condition: the app and the dashboard both reading v2, the adapter deleted, and no client sending `X-SilicaGuard-Client` for a v1 route for a full week.

---

## B. Light, offline, basic phones

| # | Item | Effort | Blocked on | Before first patient? |
|---|---|---|---|---|
| B1 | USSD sessions persisted | 3 | **Gabriel** for three strings | **Yes** |
| B2 | ~~ETag, If-None-Match, gzip, payload size test~~ **Done 31 December 2026** | 1.5 | nobody | No |
| B3 | Roster pre-sync for outreach | 2 | A5 | No |
| B4 | Ministry feedback: facilities, sites, age and sex | 5 | **Gabriel** for the v1.2 draft | Partly |

**B1 — built 31 December 2026 except the words, and this entry had one thing wrong.** `ussd_sessions` (migration `0016`) carries the state for `services/ussd_v2.py`: a session resumes, a retried turn replays the stored screen without advancing, per-question timestamps survive the screening, and a database outage now ends with a screen rather than a `500` — the session factory was called *outside* the `try`, so an unreachable database reached the worker as Africa's Talking's own error page, which is the defect `content/EXCEPTIONS.md` entry 1 describes.

**The correction: entry 1 is reviewed as an *exception*, and its text is explicitly not authored.** The entry says so in its own words — the English draft is Gabriel's and the Shona and Ndebele must be authored by a first-language health communicator, never translated. So the constant that ships is still developer-written English, marked `TODO-CLINICAL`, and `docs/NOTE_FOR_GABRIEL_USSD_STRINGS.md` lists the three codes. **Gabriel is on this item**, which this row did not say.

Two other things remain: *explicit resumption* — a dropped caller is resumed silently rather than offered continue-or-start-again — and the prototype `services/ussd_handler.py`, which keeps its dictionary and is what `USSD_V2_ENABLED=false` leaves live today. It is retired by A2/A3 rather than migrated.

**B2 — done 31 December 2026.** `ETag`/`If-None-Match` and gzip on `GET /api/v2/instrument/active` and `GET /api/v2/content`, and the 5 KB screening-payload ceiling is now a test rather than a sentence in `CLAUDE.md`. The digest is taken over the response **body**, not over a version number: approved wording changes without the instrument version moving, so a version-derived validator would let a handset hold superseded clinical text indefinitely. `generated_at` is excluded from it, or no conditional request would ever have matched.

**B4 — from the Ministry's feedback.** Facilities gain coordinates and a service list; nearest suitable facility by straight-line distance in pure Python, no paid map API on the server; SMS directions by message code with a landmark and an optional maps link. Sites gain a GPS point, a ward and a local name, because many areas have no registered name. Age band and sex fields prepared for **instrument v1.2, which stays draft until Gabriel approves it** — the fields can be built; their clinical use cannot be assumed.

---

## C. Security and data integrity

| # | Item | Effort | Blocked on | Before first patient? |
|---|---|---|---|---|
| C1 | Rate limiting, lockout and audit on the public lookup | 2 | nobody | **Yes** |
| C2 | Error monitoring and structured logging | 2 | nobody | **Yes** |
| C3 | Backup plan and a scripted restore drill | 2 | nobody | **Yes** |
| C4 | Retention, withdrawal, breach plan, DPO pack | 3 | Ministry (DPO) | **Yes** |
| C5 | ~~Replace `python-jose`~~ **Done 31 December 2026** | 1 | nobody | **Yes** |
| C6 | Staging blueprint | 2 | Panashe for the dashboard steps | No, but it is overdue |

**C1 — the most exposed surface in the system.** No login, a six-character code space, and `routers/referral_lookup.py` states in its own comments that rate limiting is Phase Two and the audit log is the only control until then. It also notes the cost: an unauthenticated caller can add one audit row per attempt. So the current state is an unbounded write amplification on an unauthenticated route, mitigated only by detection. Needs a limiter, a lockout, and a bound on what a miss can write.

**C3.** The 11 December backup is proof the mechanism works — `pg_dump` custom format, restored into a throwaway database with row counts matching exactly. What does not exist is a *schedule* and a *drill*. The drill runs against a scratch database, never production.

**C5 — done 31 December 2026, and worse than this entry said.** `python-jose[cryptography]` was not only unmaintained (no release since 3.5.0, 28 May 2025): it carried **PYSEC-2026-4298 / GHSA-3qf3-8w2g-rqmx, rated critical, with no fixed version** — DER-encoded public keys accepted as HMAC secrets, so a holder of the service public key can forge HS256 tokens *when the caller does not restrict algorithms*. `ci.yml` had been suppressing it, with the correct observation that `auth.py` pins `algorithms=["HS256"]`. **A security argument resting on one keyword argument is a standing invitation to a future edit.** Replaced by PyJWT, which has no runtime dependencies on 3.12; `ecdsa` and `rsa` went with it, and with `ecdsa` the second suppression. Unsuppressed, the audit reported three findings in two packages before and reports none after.

**C6 — staging.** Item 0.5 from Phase Zero, still unbuilt, and the reason the Ministry demonstration ran against production. Needs a real Blueprint-synced `render.yaml` for a staging service with **separate** Africa's Talking and Gemini credentials, plus a checklist of the dashboard steps only Panashe can do. Note that `render.yaml` governs nothing today: the live service was created through the REST API and never Blueprint-synced.

---

## D. AI and ML — advisory only

**The rule that governs all of D.** The rules engine decides the level on every channel. Overrides run last and only raise. No model, Bayesian or otherwise, may set, lower or replace a level. Every output here is advisory, stored separately from the result, and labelled as such.

| # | Item | Effort | Blocked on | Before first patient? |
|---|---|---|---|---|
| D1 | Bayesian starting-risk model | 4 (design 1.5) | **Gabriel — see below** | No |
| D2 | Labelled dataset pipeline | 3 | referral outcomes existing | No |
| D3 | Evaluation harness | 3 | D2; X-ray outcomes | No |
| D4 | Population intelligence on v2 | 3 | nobody | No |
| D5 | Follow-up risk model | 4 | D2 | No |
| D6 | Second reader | deferred | — | No |

### D1 has a problem worth stating before it is scheduled

A Bayesian starting-risk model needs priors, and **rule 7 says numbers come only from `docs/FIGURES.md`**. That table holds three figures a model could use as a prior: silicosis prevalence of approximately 19 percent in a sample of 3,821 miners (Moyo and colleagues, 2022), tuberculosis at 39 times the national average, and a mean age of 35.

Everything else such a model wants — per-symptom likelihood ratios, exposure-duration gradients, a PPE effect size, any interaction between them — **is absent, and rule 3 forbids inventing them**.

So D1 as described is buildable in this sense: the design document, the feature list drawn from the instrument's own answer codes, the storage, the flag, the offline Python and JavaScript implementations and their equivalence test. The coefficient table will run and will be **empty but for the three priors above**, with every other parameter marked `TODO-CLINICAL`. That is an honest skeleton, and it is not a model until Gabriel fills it. **It should not be counted as a deliverable that produces a number this quarter.**

### The rest of D

**D2.** Referral outcomes at close, joined to answers and exposure, exported as de-identified rows with small-cell suppression. This is the pilot's real asset — `0009`'s structured `outcome` field exists precisely so that every completed referral becomes a labelled example.

**D3.** Sensitivity and specificity by level and by channel against X-ray outcomes, plus calibration. Synthetic fixtures now. The external comparators already approved in `docs/FIGURES.md` are CAPTURE at 48.2 percent sensitivity and 88.6 percent specificity over 4,325 patients. Ready for the Kunda Nqob'iTB records **if** the Ministry shares them; that is a request, not a plan.

**D4.** A narrative per condition from aggregates only, with the deterministic fallback kept, and hotspots by site with small-cell suppression. Model-generated free text never reaches a patient-facing surface.

**D5.** Which referred miners are least likely to attend, so reminders and health-worker visits go to them first. **Operational, never clinical.** Synthetic data until the pilot. The headline baseline it would be measured against is the 73 percent follow-up completion in the Kunda Nqob'iTB report.

**D6 — second reader, deferred, and why.** A second reader is a model that reviews a completed screening and raises a flag for human attention. It is deferred because the system has no labelled outcomes yet, so there is nothing to train or evaluate it against, and because the clinical path is the one place where an unvalidated model is least welcome — the project's regulatory position rests on the tier being deterministic and reproducible. If it is built, it runs as a **batch job after the fact**: it reads completed sessions, writes advisory flags to their own table, and never touches a level, a tier or a referral. It would be introduced only once D2 and D3 exist, so that its false-positive rate can be stated rather than hoped for.

---

## Stage 2b — the three options

What happens when a consent queued offline is replayed *after* the permission was withdrawn. The phone cannot know the withdrawal happened.

| | Reject | Ignore | No-op with an audit line |
|---|---|---|---|
| Server behaviour | `409`, permission stays withdrawn | `200`, nothing written, permission stays withdrawn | `200`, a row recorded as a refused replay, permission stays withdrawn |
| What the phone does | Must handle a terminal error and show the worker | Treats it as success; nothing to show | Treats it as success; nothing to show |
| What the worker sees | "This could not be recorded" — accurate but confusing when they did not withdraw it themselves | Nothing | Nothing |
| Audit trail | The refusal is in the audit log | **Nothing. The replay is invisible.** | "A replay arrived and was declined", with its time |
| Risk | The app's queue needs a new terminal state; a worker is shown an error for something a third party did | An ethics committee asks "what happened to this consent?" and the answer is silence | None identified |
| Effort | 2 days (app change needed) | 1 day | 1.5 days |

**Recommendation: the third.** The permission must stay withdrawn under all three, so the only real question is what the record says afterwards. "Ignore" answers an ethics committee's question with silence, which is the one thing `docs/SECURITY.md` §14.3 is written to prevent. "Reject" is defensible but pushes a terminal error onto the phone for an event the worker did not cause, and it needs a change in `mobile/`, which adds a dependency on Takudzwa for no gain in safety. The third keeps the phone's queue simple, keeps the permission withdrawn, and leaves a sentence in the log that says exactly what happened.

All three need the same two things: a `client_consent_uuid` so an ordinary retry is idempotent rather than duplicating, and a rule that a grant can never outrank a later withdrawal regardless of `recorded_at` — because the current `_standing()` takes the newest non-withdrawn row, and that is the whole defect.

---

## Deviations from the given order

One, and it is small. **C5 (`python-jose`) and C1 (rate limiting) are the two items on this list that most deserve to be early**, and the given order already puts them second and third after A1. I would keep that order. The note is only that **A2 and A3 are both blocked on Gabriel and may not clear this quarter at all** — so the plan should not assume the quarter ends with USSD on v2. If his wording arrives late, A4 slips with it, and the pilot gate moves with A4.

## What Panashe must do by hand

| | |
|---|---|
| Merge #78 | Until it merges, the suite is red on any machine with a demonstration `.env` and green in CI. Every later "N passed" is measured against that. |
| Choose a Stage 2b option | Nothing in 2b can be built before this. |
| Ask Gabriel for one comment on PR #66 | The clinical sign-off has no record where `CONTRIBUTING.md` requires it. |
| Decide when sandbox SMS ends | A4 stays on sandbox until then. |
| The staging dashboard steps (C6) | Only the account owner can create the service and set its credentials. |
| Ask the Ministry about the Kunda Nqob'iTB records | D3 is ready for them; without them it runs on synthetic fixtures only. |
