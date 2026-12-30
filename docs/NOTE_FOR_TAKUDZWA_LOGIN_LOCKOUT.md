# Note for Takudzwa — the dashboard sign-in can now be locked out

**From:** Panashe · **Date:** 30 December 2026 · **Branch:** `be/login-rate-limit`
**Affects:** `dashboard/` sign-in only. Nothing in `mobile/`. No request or response *shape* changes.

I have not touched `dashboard/`. This is the request.

---

## What changed on the server

`POST /api/auth/login` now has a rate limit and a time-based lockout. Two
budgets: one per account, one per caller address.

**The response shape is unchanged.** A failed sign-in is still:

```
401 Unauthorized
{"detail": "Invalid credentials"}
```

## The part that will look like a bug, and is not

**A locked-out user gets exactly that same 401 and that same string** — the
same as a wrong password and the same as an email that has no account. There
is **no `429`**, **no `Retry-After`**, and nothing in the body that says a
lockout happened.

That is deliberate, and it is the whole point. A distinct response for a
lockout would tell somebody guessing passwords two things we do not want them
to know: that the email they guessed is a real account, and that their
guessing has been noticed.

The cost falls on a real user who mistypes five times: they are locked out for
fifteen minutes and **the server cannot tell them why**. There is no way to
tell them without telling an attacker the same thing.

## What I am asking for on the sign-in page

1. **Do not add a "too many attempts" message.** You cannot detect the case,
   and guessing at it from a run of 401s would recreate exactly the oracle
   this avoids.

2. **After three failed attempts, soften the copy** to something that covers
   both cases honestly without claiming to know which. Something like:

   > Sign-in failed. Check your email and password. If you have tried several
   > times, wait a few minutes before trying again.

   Please do not write the final wording yourself — any user-facing string
   needs Gabriel's sign-off and a message code. Put a placeholder in and tell
   me, and I will get it into `content/` with the rest.

3. **Do not auto-retry a failed sign-in**, and do not keep a retry timer
   running in the background. Each attempt spends budget, so an automatic
   retry loop would lock the user out faster than they could by hand.

4. **Tell me if a real user hits this.** The budget is five failures per
   fifteen minutes per account. Somebody who knows their own password should
   never reach it. If a colleague does, the number is wrong rather than the
   person unusual, and I will raise it.

## One thing to check before you test

Sign-in now needs `IDENTITY_HMAC_KEY` set on the server, which it did not need
before — the account budget is keyed by an HMAC of the email, so the email is
never compared or stored in the clear. If that variable is missing, **every**
sign-in returns:

```
503 Service Unavailable
{"detail": "Sign-in is temporarily unavailable on this server. No attempt has been recorded against this account."}
```

`GET /api/health` now reports `identity_keys: "ok" | "missing"`, so you can
check that before assuming the sign-in is broken. If you see `missing`, it is
a server configuration problem and mine to fix, not yours.

## What is not enforced yet

The **address** budget ships in `observe` mode — counted and logged, nothing
refused — because the proxy hop count behind Render is still unverified
(`tools/xff_probe/`). If it is wrong, every caller keys to the same address
and enforcing it would lock the whole team out at once. The **account** budget
enforces today; it uses no address, so that question cannot affect it.

Questions to me, not to the code.
