# The app on v2 — endpoints, samples, and the two things that will bite

**I have not touched `mobile/`.** Everything below is live on this branch and
verified against the local demonstration database on 10 December 2026.

Three endpoints, in the order the app uses them. Every response here is real
output, trimmed.

---

## 0. Pointing the app at the laptop

`scripts/run_demo_local.py` now binds uvicorn to **`0.0.0.0`**, not loopback,
and prints the laptop's LAN address at startup:

```
api       : starting uvicorn on http://0.0.0.0:8000
  API            http://127.0.0.1:8000
  API (phone)    http://192.168.116.161:8000
```

CORS already allows every origin, so there is nothing to add there.

**Check from the phone's browser first**: `http://<lan>:8000/api/health` should
return JSON. If that fails it is the network or the Windows firewall, not your
code — the runbook has the firewall rule.

The database stays bound to loopback. Widening the API does not widen the
data.

---

## 1. The instrument, with wording in one call

```
GET /api/v2/instrument/active?channel=app&language=en
```

**New: `language` inlines the approved wording**, so you do not have to join
to `GET /api/v2/content`. Omit it and you get message codes only, which is
what the rules engine wants.

```json
{
  "code": "SILICA-ASM",
  "version": 2,
  "status": "approved",
  "ruleset_version": "SILICA-ASM-v2",
  "approved_by": "Gabriel Musemani, Clinical Lead — verbal confirmation ...",
  "channel": "app",
  "channel_questions": ["EXPOSURE_DURATION","COUGH","SPUTUM","BREATHLESSNESS",
                        "CHEST_PAIN","CONSTITUTIONAL","HAEMOPTYSIS","PPE_USE",
                        "PAST_LUNG_HISTORY","FATIGUE"],
  "wording_language": "en",
  "wording_missing": [],
  "wording": {
    "silica.q.cough": "Do you have a cough? If yes, how long have you had it?",
    "silica.q.cough.none": "No cough",
    "silica.q.cough.under_3w": "Less than 3 weeks",
    "silica.q.cough.3w_or_more": "3 weeks or more",
    "silica.q.cough.unknown": "Not sure"
  },
  "instrument": { "...": "the whole document: questions, options, scores, tier_rules, safety_rules, intervals" }
}
```

All ten questions, 57 wording entries, nothing missing. Question order is the
order of `instrument.questions`; option order is the order of each question's
`options`, and the **value** you submit is `options[].value`.

### Two rules about this response

**`channel_questions` annotates, it does not filter.** Render those ten;
**evaluate the rules over the whole `instrument`.** Dropping a question the
channel does not ask would silently disarm any safety rule of the form
`{"unknown": "Q"}` — the protection that stops an unanswered red flag reading
as a negative. A question absent from the document can never be `unknown`.

**A code in `wording_missing` has no approved text. Do not fall back to the
code.** `PERSISTENT_COUGH` on screen in front of a worker is worse than an
empty state. Falling back to English in a Shona field is the runtime
translation §8.4 forbids — the endpoint already treats a language fallback as
missing for exactly that reason. Today `wording_missing` is empty on the demo
database and will not be empty in production until item 1.6b lands.

---

## 2. Submitting a screening, idempotently

```
POST /api/v2/screenings
```

```json
{
  "person_id": 75,
  "client_session_uuid": "app-idem-test-001",
  "channel": "APP",
  "answers": {
    "EXPOSURE_DURATION": "1_to_5y", "COUGH": "3w_or_more", "SPUTUM": "none",
    "BREATHLESSNESS": "none", "CHEST_PAIN": "none", "CONSTITUTIONAL": "no",
    "HAEMOPTYSIS": "never", "PPE_USE": "sometimes",
    "PAST_LUNG_HISTORY": "none", "FATIGUE": "none"
  }
}
```

Note the shape: **`answers` is a map of code to value, with no scores.** The
device does not send a score; the server scores from the instrument. That is
the one change that makes a clinical threshold edit a data change rather than
an app release.

Response, first submission:

```json
{
  "session_id": 111, "replayed": false, "primary_tier": "RED",
  "instrument_code": "SILICA-ASM", "instrument_version": 2,
  "results": [{
    "condition": "silicosis", "tier": "RED", "scored_tier": "ORANGE",
    "method": "deterministic_rules", "override_fired": false,
    "deterioration_changed": true
  }],
  "referrals": [{
    "referral_code": "SG-YMY7", "tier": "RED",
    "facility": "Kwekwe District Hospital", "deadline": "..."
  }],
  "not_sent_reason": "..."
}
```

**Send the identical body again and you get `session_id: 111`,
`"replayed": true`, and the same `SG-YMY7`.** Verified. One session, one
referral, no duplicate. That is what `client_session_uuid` is for, and it is
the fix for the 23 August incident where eighteen rows accumulated for one
miner because every offline retry posted a fresh screening.

### Retry rules for the offline queue

| Response | Do |
|---|---|
| `200` | Done. Store `session_id`; the result is final. |
| `200` with `replayed: true` | Also done — a previous attempt already landed. Clear the queue entry. |
| `400` with `answers_saved: true` | **Do not retry.** The answers are saved and the session is incomplete; complete that session rather than starting a new one. |
| `403` | Consent is missing. Back to the health worker, not a retry. |
| `422` | Malformed body. A bug; do not retry. |
| `5xx` / timeout / no network | Retry with the **same** `client_session_uuid`. This is the case the key exists for. |

**Generate the UUID when the screening starts, not when it is submitted**, and
keep it with the queued entry across restarts. A new UUID per attempt makes
every retry a new session, which is the bug.

### What the response does not carry

No `explanation_english`, no `advice_line`, no `confidence`. v2 does not
produce prose — the level, the action and the provenance are the result. Any
text the worker reads comes from the content store by message code.

---

## 3. A worker's level history, with deterioration marked

```
GET /api/v2/persons/{participant_code}/sessions      Bearer
```

`DEMOM004` on the demo database — three screenings, deteriorating:

```
2026-10-01   tier=YELLOW   scored=YELLOW   deterioration=false
2026-11-05   tier=ORANGE   scored=YELLOW   deterioration=true
2026-12-03   tier=RED      scored=ORANGE   deterioration=true
```

**The two fields that make this panel worth building**: `scored_tier` is what
the rule gave, `tier` is what the worker was told after trajectory and
overrides. When they differ and `deterioration_changed` is true, that is a
worker getting measurably worse — mark it on the timeline. It is the clinical
argument for repeat screening and the thing nobody has been able to show for
this population.

`override_fired` true with `tier == scored_tier` means a red flag confirmed a
level rather than raising it. Worth a quieter marker.

---

## 4. Referral notification status, new

`GET /api/v2/referrals/{code}` now carries `notification`:

```json
"notification": {
  "kind": "referral.facility.email",
  "status": "queued",          // queued | retrying | sent | failed
  "attempts": 1,
  "last_error": "RuntimeError: [Errno 11001] getaddrinfo failed",
  "next_attempt_at": "...",
  "sent_at": null,
  "recipient": "<the one address DEMO_EMAIL_RECIPIENT names>"
}
```

**`notification: null` means nothing was ever queued** — a different and
visible state from queued-and-failing. Do not render it as sent.

Four states, so four badges. `retrying` is the one worth showing prominently:
it means the facility has not heard yet.

---

## 5. The two things that will bite

**Identity keys.** `services/crypto.py` refuses to run without
`IDENTITY_HMAC_KEY` and `CONTACT_ENCRYPTION_KEY` and has deliberately no
default. The local `.env` sets neither, so anything that resolves a person
fails with `KeyMissingError` until they are in the environment.
`run_demo_local.py` derives local demonstration keys and prints them; use
those, and do not put them in `.env`.

**`person_id`, not a phone number.** v2 has no "look up a worker by phone"
route and will not get one — the telephone number is never an identity key
(§8.2). Resolve a person with `POST /api/v2/persons/resolve` using the
participant code from the worker's card, and keep `person_id` for the
submission. `GET /api/v2/persons/{code}` needs a Bearer token and the app does
not have one yet; the device credential is item 1.13 and the design is still
open. For the demonstration, `person_id` comes from the seeded data.
