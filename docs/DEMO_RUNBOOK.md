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

Open three terminals in `C:\Users\Panashe\Desktop\Projects\silicaguard`.

**Terminal 1 — database, migrations, API, dashboard**

```
cd backend
.\venv\Scripts\activate
python scripts\run_demo_local.py
```

It prints the target host and **asks you to type `yes`** before it migrates.
The host must read `127.0.0.1:55432`. If it reads anything else, stop.

Leave it running. It serves:

| | |
|---|---|
| API | `http://127.0.0.1:8000` |
| Dashboard | `http://127.0.0.1:8080/index.html` |

**Terminal 2 — demonstration data (first run only)**

```
cd backend
.\venv\Scripts\activate
set DATABASE_URL=postgresql+psycopg://silicaguard:demo-only-not-a-secret@127.0.0.1:55432/silicaguard_demo
python scripts\seed_demo_local.py
```

Expect: 18 people, 21 sessions, 21 results, 13 referrals, 2 already
deteriorating. Re-running is safe; `--wipe` starts clean.

**Terminal 3 — the simulator**

```
cd backend
.\venv\Scripts\activate
set DATABASE_URL=postgresql+psycopg://silicaguard:demo-only-not-a-secret@127.0.0.1:55432/silicaguard_demo
python ..\tools\demo\demo_server.py
```

Then **run the preflight before anyone arrives**:

```
python scripts\demo_preflight.py
```

**It must print `27/27 checks passed` and `ready.`** If any check fails, go to §6.

It is safe to run repeatedly: it confirms attendance on a *spare* seeded
referral and then checks that **Miner 2's code is still unattended**, so it
never consumes the confirmation you perform in the room.

**If Docker will not start** — it stopped once on this machine on 10 December
— there is a fallback that needs nothing installed:

```
python scriptsun_demo_local.py --sqlite
```

It builds the schema the way the test suite does rather than by running the
migrations, so it proves nothing about the migration chain. Everything the
demonstration shows works on it. Then re-run the seed and the preflight with
the `DATABASE_URL` it prints.

---

## 1. The instrument, as versioned data  *(2 minutes)*

Open `http://127.0.0.1:8000/api/v2/instrument/active?channel=app`.

> "These are the clinical rules the system screens against. They are not code
> — they are data, with a version, an approver and a date. Every result we
> ever produce records which version produced it, so any result can be
> explained years later."

Point at `code`, `version`, `status: approved`, `approved_by`.

**If asked who approved it:** the Clinical Lead authored the questions and the
level definitions; this version is `SILICA-ASM v1.1` and is in review on a
pull request. Say that it is in review. Do not describe it as finally signed.

---

## 2. Miner 1 — a healthy worker  *(2 minutes)*

`http://127.0.0.1:8090` → click **Miner 1** → **Score this screening**.

Answers: under 1 year · no symptoms · respirator always.

**Expect: Level 1 (GREEN).** Action: reinforce dust control, re-screen in 12
months.

> "A young worker, protected, no symptoms. Level 1. He is not referred — he is
> educated and re-screened in a year. Most workers are this, and a system that
> refers everybody is as useless as one that refers nobody."

---

## 3. Miner 2 — a referral, and the code that closes the loop  *(4 minutes)*

Click **Miner 2** → **Score**.

Answers: 1–5 years · cough three weeks or more · respirator sometimes.

**Expect: Level 3 (ORANGE).** Action: referral within 14 days.

> "Cough for more than three weeks. Level 3 — imaging indicated, referral
> within fourteen days. Now the part nobody else does."

Open `http://127.0.0.1:8000/api/referrals/lookup/SG-NNKU`.

> "This is the hospital's page. No login — a clerk has no account. They type
> the code from the worker's card and see the facility, the deadline, and what
> to look for."

Note: it shows the **participant code, not a name**. Say why:

> "The identity is deliberately separated from the clinical record, and this
> page is unauthenticated, so it will not hand out names."

Then confirm attendance:

```
curl -X POST http://127.0.0.1:8000/api/referrals/lookup/SG-NNKU/confirm-attendance
```

> "That is a confirmed attendance — recorded by the facility, not self-reported.
> This is the only reason we can report a referral completion rate at all. The
> best published Zimbabwean figure for miners needing follow-up is 73 percent,
> from the Kunda Nqob'iTB programme. That is the number we have to beat, and we
> will report whatever we actually get."

---

## 4. Miner 3 — the same man, twelve weeks later  *(4 minutes)*

Click **Miner 3** → **Score**.

Answers: 6–10 years · breathless **walking on the flat** · respirator
sometimes. He was screened nine weeks ago, breathless only **when hurrying**.

**Expect: Level 3 from the rule, raised to Level 4 by deterioration.**

> "The rule alone says Level 3. But we have screened this man before, and his
> breathlessness has moved one grade worse. So the level is raised by one, to
> Level 4 — urgent, within 48 hours.
>
> This is the part that matters most clinically. A ten-question questionnaire
> will miss things on any single visit. Comparing a man against himself over
> time is what catches what the first pass missed."

The panel shows: level from the rule, what worsened, the instrument version,
the ruleset version and the method. That is §7's provenance, on screen.

---

## 5. The dashboard  *(4 minutes)*

`http://127.0.0.1:8080/index.html`, in this order:

1. **Headline tiles** — screened, Level 3 and 4, referrals raised, referral
   completion against the **73 percent** baseline line.
2. **Referral funnel** — raised → reminded → attended → overdue. All four
   states are in the data.
3. **A worker's history** — `DEMOM004`, three screenings, the deterioration
   marked.
4. **Aggregate summary** — read from `tools/demo/cached_summary.json`.

> "The summary is computed from counts only — no individual record goes into
> it. And it is the deterministic version: the system never depends on a model
> being reachable to tell you what is happening."

**If the dashboard panels are not wired yet**, use the API directly:

```
http://127.0.0.1:8000/api/v2/dashboard/week
http://127.0.0.1:8000/api/v2/persons/DEMOM004/sessions
```

Both need a Bearer token — the preflight obtains one and prints the panels, so
run it on screen instead.

---

## 6. Fallbacks, step by step

| If this fails | Do this |
|---|---|
| **Database will not start** | `python scripts\run_demo_local.py --status`. If Docker is down: `python scripts\run_demo_local.py --stop` then start again. Last resort: the backup video. |
| **API will not start** | Check the port: another uvicorn may hold 8000. `Get-NetTCPConnection -LocalPort 8000` then `Stop-Process -Id <pid> -Force`. |
| **Simulator unreachable** | The three miners' answers and expected levels are in §2–§4. Walk through them on the instrument JSON and say what the rules produce. |
| **Referral lookup errors** | Use a different seeded code: `SG-57TD` (reminded), `SG-77EL` (attended), `SG-CK52` (overdue). Any of them demonstrates the page. |
| **Attendance confirmation 409s** | It was already confirmed on a previous run. Say so — it is the duplicate-protection working — and use `SG-PJ4C` instead. |
| **Dashboard blank** | Use the API endpoints in §5, or the preflight output. |
| **Aggregate summary missing** | `python ..\tools\demo\cache_summary.py`, or read the text from §7 below. |
| **Anything else** | The backup video. Say: "I will show you the recording and we can open the system afterwards." |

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
