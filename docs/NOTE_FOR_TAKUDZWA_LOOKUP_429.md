# Note for Takudzwa — the referral lookup can now answer `429`

> Written 30 December 2026 by Panashe. **Backend only. I have not touched `dashboard/`.** This is a request for one small change to the hospital lookup page.

## What changed

The public referral-code routes are rate limited. There are four of them and they **share one budget**, because a caller is one caller whichever surface they use:

- `GET /api/referrals/lookup/{code}` ← the lookup page uses this one
- `POST /api/referrals/lookup/{code}/confirm-attendance`
- `GET /api/v2/referrals/{code}`
- `POST /api/v2/referrals/{code}/close`

**Right now, on production, nothing is actually refused.** It starts in *observe* mode — everything is counted and logged, nothing is blocked — until one open question about Render's proxy is settled. So you can make this change calmly; it is not yet load-bearing. But it will be.

## The response shape

```
HTTP/1.1 429 Too Many Requests
Retry-After: 847
Content-Type: application/json

{"detail": "Too many attempts. Please wait and try again."}
```

`Retry-After` is **always present** on a `429`, in **seconds**.

The `detail` string deliberately says nothing about the budget — not the limit, not how many attempts remain, not which of the two budgets was hit. Somebody probing the code space should not be told how fast they may probe. **So do not try to parse it**; it carries no information beyond "wait".

## What the page should show

A plain message built from `Retry-After`:

> **Too many attempts. Please wait 15 minutes and try again.**

Rounding up to whole minutes is fine — `Math.ceil(retryAfter / 60)`. If `Retry-After` is missing or unparseable for any reason, "please wait a few minutes and try again" is better than showing a number you had to invent.

Three things I would ask for specifically:

1. **Do not present it as a bad code.** A `429` says nothing about the code the clerk typed, which may be perfectly valid. If the page says "unknown referral code" here, a clerk will retype a correct code repeatedly and get further and further from being served.
2. **Disable the submit button until the time has passed**, if that is easy. Retrying during a lockout extends nothing, but it also achieves nothing, and a clerk hammering a button is a clerk who thinks the system is broken.
3. **Do not auto-retry.** Let the person choose.

## Why there is a limit at all

The lookup has no login and a six-character code space, which makes it the most exposed identified-data surface in the system. Until now the only control was that every lookup was logged — detection with no prevention, and an unauthenticated caller could grow the audit table one row per attempt.

The budget is deliberately shaped so a facility is not caught by it: the ceiling on ordinary attempts is generous, and the tight budget is on **misses** — requests for a code that does not exist. A clerk typing a code off an SMS hits almost none, because the code is in their hand. A **success clears the miss count** entirely, so two mistypes followed by a real code leave no trace on the budget.

In other words: a clerk working normally should never see a `429`. If one is reported in the field, tell me — that is a signal the shape is wrong, not that the user did something unusual.

## What I need from you

1. The `429` branch on the lookup page, with the message above.
2. Tell me if you see a `429` in normal use, with roughly how many lookups preceded it.

No request shape changed. Nothing else on the page is affected.
