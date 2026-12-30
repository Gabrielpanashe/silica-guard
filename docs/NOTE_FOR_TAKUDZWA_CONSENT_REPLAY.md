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

The replay genuinely *does* arrive after the withdrawal. By server time it looks like the newer decision. The only thing that distinguishes a replay from a worker changing their mind is **when the worker decided**, and only the phone knows that.

## What to send

Two optional fields on `POST /api/v2/consents`:

```json
{
  "person_id": 41,
  "consent_text_id": 3,
  "client_consent_uuid": "<the phone's own id for this consent screen>",
  "decided_at": "2026-12-28T09:14:02",
  "decisions": { "screening_and_referral": true, "longitudinal_record": false }
}
```

- **`client_consent_uuid`** — generate one when the consent screen is completed, exactly as you already do for `client_session_uuid` on a screening. Keep it with the queue entry across retries. Replaying with the same value returns the same rows and writes nothing new, so a retry is free.
- **`decided_at`** — the moment the worker pressed the button, not the moment you send it. ISO-8601.

**Send both or neither.** A uuid without a `decided_at` is treated as a replay that did not say when, and is refused — see the table below.

## The new response code: `409`

| | |
|---|---|
| `200` | recorded (or already recorded — a replay with a known uuid) |
| `400` | malformed, unknown permission, unapproved consent text — as before |
| **`409`** | **new.** The permission was withdrawn after this decision was made. The withdrawal stands. |

**A `409` means drop the entry from the queue. Do not retry it.** The request was well-formed; the world moved on. This is the same class as your existing `403` handling — terminal, not retryable — so if you already have a "blocked / needs attention" state, `409` can reuse it, though the worker does not need to do anything.

Please **do not** surface this to the worker as an error. They did not do anything wrong, and in most cases they will not be the person who withdrew the permission. If you show anything, "this consent is no longer current" is closer than "failed".

## How the server decides

| what you send | treated as | after a withdrawal |
|---|---|---|
| `decided_at` | that time | honoured if later than the withdrawal, `409` if earlier |
| `client_consent_uuid`, no `decided_at` | a queued replay that did not say when | **`409`** |
| neither | a caller that does not queue, deciding now | **honoured** |

The third row is why this is not a blanket refusal. The app while **online**, USSD and the dashboard send neither field, and a worker who withdraws and later changes their mind in person must be able to grant again. The first version of this rule refused exactly that and broke an existing test, which is how I found it.

## What I need from you

1. **Add both fields to the queued consent entry** and send them on replay. Until you do, nothing breaks — a replay without them is refused with `409` rather than silently restoring a permission, which is the safe side to be on, but it also means a legitimate queued consent is refused if a withdrawal happened to land first.
2. **Treat `409` as terminal**, like `403`.
3. Tell me if generating `decided_at` on the device is awkward for any reason — it is the field the whole fix rests on.

Nothing else changes. The response body is unchanged, and all existing fields behave as before.
