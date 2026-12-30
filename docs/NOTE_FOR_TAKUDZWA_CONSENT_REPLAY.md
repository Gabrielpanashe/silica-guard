# Note for Takudzwa — the offline consent queue needs two new fields

> Written 30 December 2026 by Panashe. **Backend only; nothing in `mobile/` was touched.** This one does need a change from you, and it is small.

## The problem your queue cannot see

`V2_GAPS.md` row 6 and question Q6 already flagged that a retry after a lost response could write a second consent row. It can, and on its own that is untidy rather than unsafe — same permission, same consent text version, two rows seconds apart.

What neither of us had spotted is what happens when a **withdrawal lands in between**:

1. A worker grants `contact_by_message` on the app, offline. The entry sits in the queue.
2. The response is lost, so the queue keeps it.
3. The worker withdraws that permission — by USSD, or through a health worker at the clinic.
4. The phone comes back online and replays what it queued. **It has no way to know the withdrawal happened.**
5. The replayed row had `withdrawn_at` NULL and a later `recorded_at`, so it became the standing grant.

**The permission came back by itself, and nothing recorded that it had been withdrawn in between.** `CLAUDE.md` requires the withdrawal mechanism to be demonstrable; a grant that returns on its own is not that.

## Why the server cannot fix this alone

The replay genuinely *does* arrive after the withdrawal. By server time it looks like the newer decision. The only thing that distinguishes a replay from a worker changing their mind in person is **that it is a replay** — and only the phone knows that.

> **This changed on 30 December, after a review, and it changes what you send.** The first version of this asked for a timestamp and compared it against the withdrawal. That was wrong: **a phone whose clock runs fast** stamps a decision queued *before* a withdrawal with a time *after* it, and the rule then honoured the grant — restoring the withdrawn permission through a client clock instead of through server time. There is now a test that fails if that returns.
>
> So `decided_at` is **recorded and never used to decide anything**, and there is a new field, `is_replay`, which is what actually separates the two cases.

## What to send — this is the part that changed

Three optional fields on `POST /api/v2/consents`:

```json
{
  "person_id": 41,
  "consent_text_id": 3,
  "client_consent_uuid": "<the phone's own id for this consent screen>",
  "decided_at": "2026-12-28T09:14:02",
  "is_replay": true,
  "decisions": { "screening_and_referral": true, "longitudinal_record": false }
}
```

- **`client_consent_uuid`** — generate one when the consent screen is completed, exactly as you already do for `client_session_uuid` on a screening. Keep it with the queue entry across retries. Replaying with the same value returns the same rows and writes nothing new, so a retry is free.
- **`is_replay`** — **the new one, and the important one.** `true` only when you are re-sending something the queue already held. `false` or omitted for a consent screen the worker is completing right now, online. **This is the only thing the server can use to tell the two apart.**
- **`decided_at`** — the moment the worker pressed the button. **Still worth sending, but it no longer decides anything**: it is stored for the record, and if it is a long way ahead of the server's own clock that discrepancy is written into the audit log so a phone with a wrong clock can be found. It can contribute to a refusal, never to an approval.

**The rule in one line: a marked replay never overrides a withdrawal the server already holds, whatever any timestamp says.**

## The new response code: `409`

| | |
|---|---|
| `200` | recorded (or already recorded — a replay with a known uuid) |
| `400` | malformed, unknown permission, unapproved consent text — as before |
| **`409`** | **new.** The permission was withdrawn after this decision was made. The withdrawal stands. |

**A `409` means drop the entry from the queue. Do not retry it.** The request was well-formed; the world moved on. This is the same class as your existing `403` handling — terminal, not retryable — so if you already have a "blocked / needs attention" state, `409` can reuse it, though the worker does not need to do anything.

Please **do not** surface this to the worker as an error. They did not do anything wrong, and in most cases they will not be the person who withdrew the permission. If you show anything, "this consent is no longer current" is closer than "failed".

## How the server decides, after a withdrawal

| what you send | treated as | result |
|---|---|---|
| **`is_replay: true`** | a replay | **`409`** — whatever `decided_at` says |
| `decided_at` at or before the withdrawal | demonstrably queued | **`409`** |
| `client_consent_uuid`, no `decided_at`, unmarked | a queueing client that did not say when | **`409`** |
| none of the above | a worker deciding now | **honoured** |

The last row is why this is not a blanket refusal. The app while **online**, USSD and the dashboard send none of these, and a worker who withdraws and later changes their mind in person must be able to grant again. An earlier version of this rule refused exactly that and broke an existing test, which is how I found it.

**A `decided_at` later than the withdrawal is not evidence of anything** — that is what a fast clock produces. It can only ever refuse.

## One thing I need you to get right

**If you replay without setting `is_replay`, the server will treat it as a worker granting afresh** and the withdrawn permission will come back. The server has no way to detect that, because an unmarked replay is indistinguishable from a real decision. The flag is the whole mechanism.

If that is awkward to thread through the queue, tell me — I would rather change the design than have it depend on a field that is easy to forget.

## The person gets flagged, and a worker should see it

A refused replay does not just vanish. The person is flagged `needs_reconsent` with the reason `replayed_grant_after_withdrawal`, because the withdrawal standing is correct but **what the worker intended when they pressed that button is now unknown** — and that is a question for a human, not for a timestamp.

**This is a screen I would like, and it is yours to design.** Somewhere a health worker can see "this person needs to be asked about consent again", with that reason. `GET /api/v2/persons/{code}` carries the flag. Tell me what shape you want it in and I will match it.

## What I need from you

1. **Set `is_replay: true` on every queued replay.** This is the one that matters.
2. **Keep sending `client_consent_uuid`** so an ordinary retry is free.
3. **Treat `409` as terminal**, like `403`. Do not show it to the worker as an error — they did not cause it, and in most cases will not be the person who withdrew the permission.
4. Tell me if `is_replay` is awkward to thread through the queue, and tell me what you want the re-consent flag to look like.

Nothing else changes. The response body is unchanged, and all existing fields behave as before.
