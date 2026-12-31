# Note for Gabriel — three USSD strings only you can author

**Written for:** Gabriel Musemani, Clinical Lead.

**Dated 31 December 2026.** Backend branch `be/ussd-session-persistence`
(workplan item B1). Nothing here needs code from you — it needs wording, and
your recorded approval on the pull request that carries it.

---

## Why you are being asked

USSD session state now lives in the database rather than in process memory, so
a caller whose session is interrupted by a restart or a free-tier sleep keeps
their place instead of meeting a screen that has forgotten them.

That change made the failure path real for the first time. When the database
is unreachable, the handler now answers the caller with a message instead of
crashing — and **the message it sends is one I wrote, not one you approved.**

`content/EXCEPTIONS.md` entry 1 already reviews the *exception*: this one
string cannot come from the content store, because the store is the database.
Your own entry says the rest plainly:

> Not yet authored. The English draft is Gabriel's to write; the Shona and
> Ndebele must be authored by a first-language health communicator, not
> translated.

So I have not written it. The English placeholder currently in the code is
marked `TODO-CLINICAL` and is listed below so it is impossible to mistake for
reviewed text.

## The three codes

| Code | What it must say | Where it appears |
|---|---|---|
| `ussd.error.unavailable` | The service is temporarily **unavailable**, **no screening was recorded**, and the caller should **dial again later**. All three, per your entry 1 — rule 7 is *fail toward recording, never toward silence*, and a caller who believes they were screened when they were not is the failure mode that matters. | Any turn where the database cannot be reached. Ends the session. |
| `ussd.error.not_understood` | Reply with one of the numbers shown. | A keypress outside the options. The session continues. |
| `ussd.error.stopped` | Nothing has been recorded; dial again any time. | The caller declines consent. Ends the session. |

**Each needs English, Shona and Ndebele**, and the Shona and Ndebele must be
authored by a first-language health communicator rather than translated — your
rule, and I have not worked around it.

**Length:** a USSD screen is 160 characters including the `END ` or `CON `
prefix. Shorter is better; these are read by someone whose session has just
failed.

## What the code says today, so you can see what you are replacing

```
UNAVAILABLE     = "END Service is not available right now. Please try again later."
NOT_UNDERSTOOD  = "Please reply with one of the numbers shown."
STOPPED         = "END No problem. Nothing has been recorded. Dial again any time."
```

The first one **does not currently say that no screening was recorded**, which
your entry 1 requires. That is the clearest reason it needs replacing rather
than blessing.

## What happens when you send them

I add them to the content store as approved messages, swap the constants for a
store lookup with the English as the last-resort fallback — the fallback has to
exist, because the store is what is unreachable on that path — and update
`content/EXCEPTIONS.md` entry 1 from **Planned** to **Built**. I have not
touched that file: it is yours, and the status is not mine to change.

---

## What I need from you

1. **The three messages, three languages each.** Nothing else on this item is
   blocked on you.
2. **Tell me if `ussd.error.*` is the wrong naming convention** for the store —
   the existing codes use `demo.ussd.*`, which I assume is demonstration-era
   and not the pattern to copy.
