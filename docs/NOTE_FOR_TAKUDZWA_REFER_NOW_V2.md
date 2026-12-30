# Note for Takudzwa — Refer Now now counts v2 referrals

> Written 30 December 2026 by Panashe. **Backend change only; nothing in `mobile/` was touched.** `GET /api/dashboard/today` is the route the Home screen's Refer Now tile reads.

## What was wrong

The route built the Refer Now list with an **inner join** from `referrals` to `miners` and `screenings`:

```python
.join(Miner, Miner.id == Referral.miner_id)
.join(Screening, Screening.id == Referral.screening_id)
```

A referral created by the v2 pipeline has neither — it is keyed to `result_id` and `person_id`. So every v2 referral was discarded **before the count was taken**, and the route answered `200` with a number that was quietly too low.

**Measured on production on 30 December:** `refer_now.count` reported **16** where **22** was correct. Six RED, still-open v2 referrals were missing. The Home screen has been under-reporting by **27%** since 11 December.

Worth saying plainly: the sibling defect on `GET /api/referrals` was a 500 and you found and fixed it inside a day. This one answered 200 and went nineteen days unnoticed. A queue that errors gets fixed; a count that is quietly wrong does not.

## What changed

Outer joins, and the tier read from whichever side of the pipeline produced it. **The response shape is unchanged** — same fields, same types, same nesting. You do not have to change anything for the count to become correct.

## What you should know before you look at it on a phone

A v2 row fills three fields differently from a v1 row:

| field | v1 referral | v2 referral |
|---|---|---|
| `miner_name` | the miner's name, e.g. `"Tendai Moyo"` | the **participant code**, e.g. `"DEMOM003"` |
| `phone` | the number, e.g. `"+263791000900"` | **`""` — an empty string** |
| `mine_site` | `miners.mine_site` | the session's site name, or its free-text fallback, or `null` |

### Why there is no phone number, and what it costs

This route is **unauthenticated** — the VHW app has no login, which is the whole reason it exists in this form. A v2 person's name and number are encrypted on `persons` and `contacts`. Decrypting either here would hand identified data to anyone who can reach the URL.

So the honest position is that **this is a real functional loss**: a health worker cannot ring the miner back from the Refer Now list for a v2 referral. I am not going to pretend otherwise. It is the right trade for now, and the fix is not to decrypt — it is:

- **A5, the device credential** — a per-device token issued by an administrator, scoped and revocable
- **A6, a scoped v2 worklist route** — which is also what replaces this list properly (your `V2_GAPS.md` row 8 already says no v2 route lists open referrals)

Both are in `docs/WORKPLAN_2027Q1.md`. Until they land, a v2 referral on Refer Now is actionable by **referral code**, not by phone.

`phone` is a required field on `ReferNowItem`, so it is `""` rather than `null` — a client rendering it shows nothing rather than the text "null". If your code does `item.phone.length` or similar it is safe; if it does anything that assumes a non-empty string, that is the one place to check.

### `tier`

Always `"RED"` on this list, as before — Refer Now filters on RED and open. A v2 referral whose result row cannot be read has no knowable tier, so it is **excluded rather than guessed at**, and there is a test for that. You will not see `"UNKNOWN"` here. (You can on `GET /api/referrals`, which lists every tier — that is documented in `docs/API_CONTRACT.md`.)

### The `?site=` filter

It used to match `miners.mine_site` only, which would have put every v2 row straight back in the bin. It now also matches the session's registered site name and its free-text fallback. No change on your side.

## What I would like from you

1. **Confirm the Home screen's count looks right** against the dashboard's own referral list once this deploys. The two should finally agree.
2. **Tell me if an empty `phone` breaks any rendering.** I would rather hear it from you than find it in a demonstration.
3. Nothing else. There is no API change to code against.

## Request and response, for reference

**Request** — unchanged:

```
GET /api/dashboard/today
GET /api/dashboard/today?site=Gaika%20Mine%20area%20(demo)
```

No authentication.

**Response** — `refer_now` only; the other sections are untouched:

```json
{
  "refer_now": {
    "count": 2,
    "items": [
      {
        "referral_id": 94,
        "miner_name": "DEMOM003",
        "phone": "",
        "mine_site": "Gaika Mine area (demo)",
        "tier": "RED",
        "status": "pre_alerted",
        "deadline": "2026-12-13 06:13:02",
        "referral_code": "SG-NS2Z",
        "facility_name": "Kwekwe District Hospital"
      },
      {
        "referral_id": 87,
        "miner_name": "Tendai Moyo",
        "phone": "+263791000900",
        "mine_site": "Empress Nickel Mine",
        "tier": "RED",
        "status": "pre_alerted",
        "deadline": "2026-12-12 12:03:21",
        "referral_code": "SG-HE49",
        "facility_name": "Kwekwe District Hospital"
      }
    ]
  }
}
```

The first item is a v2 referral, the second a v1 one. Both are real shapes from the tests; the values are illustrative, not production rows.
