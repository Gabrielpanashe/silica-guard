# Demonstration runbook — Ministry of Health and Child Care

**Friday 11 December 2026, 09:00. Everything runs on the laptop.** Nothing
touches production, nothing is deployed, no message is sent, no live model
call happens in the room.

> **What is being shown, in one sentence.** The Clinical Lead's screening
> instrument, approved and versioned as data, scoring deterministically on
> every channel, producing a referral with a code that a hospital clerk
> confirms — which is what makes referral completion measurable.
>
> **What is deliberately not being shown**, and say so plainly if asked: the
> words a worker reads. They are authored and approved separately in English,
> Shona and Ndebele, none are approved yet, and the system refuses to send or
> display unapproved text. That refusal is a feature.

---

## 0. Startup, in order

Four terminals in `C:\Users\Panashe\Desktop\Projects\silicaguard`.

**Terminal 1 — database, migrations, API, dashboard**

```
cd backend
.\venv\Scripts\activate
python scripts\run_demo_local.py
```

It prints the target host and **waits for you to type `yes`** before any
migration. The host must read `127.0.0.1:55432`. If it reads anything else,
stop.

It then prints four `set` lines and the laptop's LAN address. **Copy those
four lines** — the other terminals need them.

| | |
|---|---|
| API | `http://127.0.0.1:8000` |
| API, from the phone | `http://<lan>:8000` |
| Dashboard | `http://127.0.0.1:8080/index.html` |

**If Docker will not start** — it stopped once on this machine on 10 December:

```
python scripts\run_demo_local.py --sqlite
```

Builds the schema the way the test suite does rather than by running the
migrations. Everything the demonstration shows works on it.

**Terminal 2 — demonstration data**

Paste the four `set` lines, then:

```
python scripts\seed_demo_local.py --wipe
```

Expect **19 people, 22 sessions, 14 referrals, 2 already deteriorating**, and
`content : 65 messages`. `--wipe` is safe and starts clean; it refuses any
host but localhost.

**Terminal 3 — the simulator**

Paste the four `set` lines, then:

```
python ..\tools\demo\demo_server.py
```

**Terminal 4 — the preflight, before anyone arrives**

Paste the four `set` lines, then:

```
python scripts\demo_preflight.py
```

**It must print `45/45 checks passed` and `ready.`**

Safe to run as often as you like: it screens a *twin* of Miner 3, confirms
attendance on a *spare* referral, and sends a *scratch* outbox row — then
asserts that Miner 3's trajectory, Miner 2's referral and the sixteen queued
alerts are all still intact for the room. If any check fails, go to §6.

**Phone setup** — only if you are showing the app:

1. Put the phone on the same wifi as the laptop.
2. Point the app at `http://<lan>:8000` (printed at startup).
3. Allow the Windows Firewall prompt on **private** networks. If no prompt
   appeared and the phone cannot connect, in an elevated PowerShell:
   ```
   New-NetFirewallRule -DisplayName "SilicaGuard demo API" `
     -Direction Inbound -LocalPort 8000 -Protocol TCP `
     -Action Allow -Profile Private
   ```
4. **Test from the phone's browser first**: `http://<lan>:8000/api/health`
   should return JSON. If that fails it is the network or the firewall, not
   the app.

---

## 1. The instrument, as versioned data  *(2 minutes)*

`http://127.0.0.1:8000/api/health?recheck=1`

```json
"active_instrument": {
  "code": "SILICA-ASM", "version": 2, "questions": 10,
  "approved_by": "Gabriel Musemani, Clinical Lead — verbal confirmation to ..."
}
```

> "These are the clinical rules the system screens against. They are not code
> — they are data, with a version, an approver and a date. Every result we
> produce records which version produced it, so any result can be explained
> years later."

Then `http://127.0.0.1:8000/api/v2/instrument/active?channel=app&language=en`
to show the ten questions, their options and the wording.

**If asked who approved it:** Gabriel Musemani, the Clinical Lead, authored the
questions and the level definitions and confirmed this version by telephone
today. His own approval is on pull request #66 and the record here says so.
**Do not describe it as finally signed.**

---

## 2. USSD — a miner with any handset  *(5 minutes)*

`http://127.0.0.1:8000/ussd-simulator`

This is the real webhook path, on v1.1, through the full pipeline: participant
code, consent, the ten questions from the instrument, then the level.

### Miner 1 — a healthy worker

| Screen | Enter |
|---|---|
| Card code | `DEMOM001` |
| Consent | `1` |
| Then, in order | `1 1 1 1 1 1 1 1 1 1` |

**Expect: Level 1.** "No chest problems now. Keep wearing your dust mask..."

### Miner 2 — a referral

| Screen | Enter |
|---|---|
| Card code | `0` (no card) |
| Consent | `1` |
| Then | `2 3 1 1 1 1 1 2 1 1` |

**Expect: Level 3**, with a referral code on the last screen. Write it down.

> "Cough for more than three weeks. Level 3 — imaging indicated, referral
> within fourteen days."

### Miner 3 — the same man, twelve weeks later

| Screen | Enter |
|---|---|
| Card code | `DEMOM003` |
| Consent | `1` |
| Then | `3 1 1 3 1 1 1 2 1 1` |

**Expect: Level 4.** He was breathless only when hurrying nine weeks ago;
today he is breathless walking on the flat.

> "The rule alone says Level 3. But we have screened this man before, and his
> breathlessness has moved one grade worse — so the level rises to Level 4,
> urgent, within 48 hours. A ten-question questionnaire will miss things on any
> single visit. Comparing a man against himself over time is what catches what
> the first pass missed."

**Say this once, early:** pressing `2` at the consent screen ends the session
and records nothing. The system asks, and it accepts no.

---

## 3. The simulator — the same rules, visibly  *(3 minutes)*

`http://127.0.0.1:8090` — presets for all three miners.

Use it to show **what USSD cannot**: the level from the rule, the level after
trajectory, which answer worsened, the instrument version, the ruleset
version and the method. That is the provenance panel, and it is the answer to
"how do you know?".

> "Patient wording is pending approval in English, Shona and Ndebele. These
> are the Clinical Lead's clinical labels. The words a worker reads are
> authored and approved separately, none are approved yet, and the system
> refuses to invent any."

---

## 4. The referral loop closes  *(4 minutes)*

`http://127.0.0.1:8000/api/referrals/lookup/<Miner 2's code>`

> "This is the hospital's page. No login — a clerk has no account. They type
> the code from the worker's card and see the facility, the deadline and what
> to look for."

It shows the **participant code, not a name**: identity is separated from the
clinical record and this page is unauthenticated, so it will not hand out
names.

Then confirm attendance:

```
curl -X POST http://127.0.0.1:8000/api/referrals/lookup/<code>/confirm-attendance
```

> "A confirmed attendance, recorded by the facility, not self-reported. This is
> the only reason we can report a referral completion rate at all. The best
> published Zimbabwean figure for miners needing follow-up is 73 percent. That
> is the number we have to beat, and we will report whatever we actually get."

---

## 5. The referral that is never lost  *(5 minutes — the strongest moment)*

**Turn the laptop's wifi off before you start.**

1. Screen a Level 3 or 4 miner over USSD (Miner 2's answers are quickest).
2. Show the alert queued:
   ```
   http://127.0.0.1:8000/api/v2/referrals/<new code>
   ```
   `"notification": {"status": "queued", "attempts": 0}`
3. Force an attempt with no connection, in Terminal 4:
   ```
   python -c "import database; from services import notification_outbox as o; db=database.get_fresh_session(); print(o.process_due(db))"
   ```
   The same endpoint now shows `"attempts": 1` and a `last_error` naming the
   DNS failure. **Still queued.**
4. **Turn the wifi back on.** Run the same command again.
5. `"status": "sent"`, with `sent_at`. The email arrives at the mailbox
   `DEMO_EMAIL_RECIPIENT` names — for the 11 December 2026 demonstration that
   is **panashechandiwana11@gmail.com**, set on the Render service and in the
   local `.env`. Check that inbox, not `silicaguardzw@gmail.com`, which was
   the old default and is not monitored today.

   The address is configuration, not code: this repository is public, so a
   personal mailbox is never committed to it. `scripts/demo_preflight.py`
   checks that exactly one recipient is permitted and deliberately does not
   print which.

> "On a mine site there is often no signal. A notification is written to a
> durable outbox before any send is attempted, retried with backoff until it
> is delivered, and every attempt is recorded with its time and its error. It
> cannot be sent twice. The facility hears, even if the health worker's phone
> did not have a bar of signal when the referral was created."

**Email goes only to our own address.** The sender refuses any other recipient
unless an environment variable is deliberately set — a demonstration cannot
reach a real facility inbox by accident.

---

## 6. Fallbacks, step by step

**Every step has one. Nothing here needs the internet except step 5, which is
about not needing it.**

| If this fails | Do this |
|---|---|
| **Docker will not start** | `python scripts\run_demo_local.py --sqlite`. Needs nothing installed. Re-seed and re-run the preflight with the `DATABASE_URL` it prints. |
| **Database will not come up** | `python scripts\run_demo_local.py --status`, then `--stop` and start again. The container keeps its data across a stop. |
| **API will not start** | Another uvicorn probably holds the port. `Get-NetTCPConnection -LocalPort 8000` then `Stop-Process -Id <pid> -Force`. |
| **USSD simulator page is blank** | Drive the handler from Terminal 4 instead — the preflight prints each miner's final screen. Or use the standalone simulator at `:8090`, which exercises the same engine. |
| **A USSD session gets stuck** | Dial again: session state is in memory and a fresh `sessionId` starts clean. This is a known Phase Two gap and worth saying so if asked. |
| **`:8090` simulator unreachable** | Everything it shows is in §2 and §3. Walk the answers on the instrument JSON and say what the rules produce. |
| **Referral lookup errors** | Use another seeded code — the preflight prints one. Any Level 3 or 4 referral demonstrates the page. |
| **Attendance confirmation 409s** | It was already confirmed. Say so: that is the duplicate protection working. Use a different code. |
| **The phone cannot reach the API** | Check `http://<lan>:8000/api/health` in the phone's **browser** first. If that fails it is wifi or the firewall — §0 has the rule. Fall back to the USSD simulator, which needs no phone. |
| **The app misbehaves** | Do not debug it in the room. The USSD flow shows the same instrument, the same engine and the same levels. Say the app is Takudzwa's current work and move on. |
| **The offline referral moment goes wrong** | The outbox state is visible either way: show `notification.status` and `attempts` on the referral endpoint and explain what the retry does. If the email never arrives, that *is* the queued state — which is the point being made. |
| **Dashboard blank** | Use the API endpoints directly, or run the preflight on screen: it prints every panel's response. |
| **Aggregate summary missing** | `python ..\tools\demo\cache_summary.py`, or read §7. |
| **Anything else** | The backup video. "I will show you the recording and we can open the system afterwards." |

**The one thing not to do**: do not start debugging in front of the room. Every
step above has a path that still makes the point.

---

## 7. The cached summary text

```
21 workers screened this period, 13 at ORANGE/RED risk (referral completion
23%). Most screening activity at Gaika Mine area (demo). (Automated narrative
unavailable this week — AI service could not be reached.)
```

**The parenthetical is honest and you should leave it.** If asked:

> "That is the deterministic fallback. The narrative is the one place we use a
> language model, over aggregate counts only, and it is not reachable from this
> laptop right now — so the system produced the version that needs nothing.
> Nothing clinical has ever depended on a model."

---

## 8. Three questions you will be asked

**"Is this approved for use?"**
> "The instrument is approved as a version and in clinical review for its
> latest revision. The system has never screened a real patient. We have no
> ethics approval yet, no Ministry clearance, and no shortcode. That is what we
> are here to start."

**"What is your accuracy?"**
> "We do not have one, and we will not invent one. The closest prospectively
> validated analogue is CAPTURE, published in JAMA on 4,325 patients: 48
> percent sensitivity. We will not beat a decade of consortium work with ten
> questions on a keypad. But their comparator was a health system with
> spirometry. Ours is nothing at all."

**"Who owns the data?"**
> "Not us. A national register of workers' occupational health data should not
> be owned by a startup. We are the operator and technical custodian;
> stewardship belongs with the Ministry."

---

## 9. What is demonstration data, and say it once

Every person is `DEMO`-prefixed, every site name ends `(demo)`, and the consent
text in this database reads **"DEMONSTRATION ONLY, NOT APPROVED"**. No real
worker has been screened by this system. Say it in the first two minutes so
nobody has to ask.
