# SilicaGuard

**Screen. Track. Follow Through.**

An occupational lung health screening and referral system for Zimbabwe's artisanal and small-scale mining communities — more than 500,000 people who produce roughly three quarters of the country's gold and sit outside every occupational health and compensation system that exists. Nobody screens them, nobody tracks them, and when a donor-funded outreach campaign does reach them, the campaign ends and the tracking ends with it.

> Derived from `docs/master/MASTER_REFERENCE.md` §2, §4 and §6.1 (Master Reference v1.0, September 2026) — the single source of truth for this project. Where this file and that document disagree, the document is right.

## What it is, and what it is not

SilicaGuard takes a worker through a short structured screening, assigns a risk tier using transparent clinical rules, compares the result to that worker's own previous screening, and produces either a health message or a referral. A referral carries a named facility, a deadline, a text message to the worker, a pre-alert to the facility, a reminder cascade, and a short human-readable code that hospital staff enter on a lookup page to confirm attendance. That last step is what makes referral completion measurable rather than assumed, and referral completion is the metric this system is judged on.

**SilicaGuard is not a diagnostic tool and does not diagnose, treat or replace clinical judgement.** Hospitals diagnose silicosis, through imaging and clinical assessment. SilicaGuard decides who gets on the imaging list first and makes sure they turn up — the front end to radiology, not an alternative to it.

It does not replace Ministry of Health outreach or donor campaigns. It is the layer that keeps working after the truck leaves.

## Two entry channels, one backend

- **Mobile** — a village health worker with an Android device at a mine site. A group education session, then individual screening of roughly ten minutes each. Works entirely offline, scores locally, synchronises when a connection is available. The higher-quality data channel.
- **USSD** — a miner dialling a shortcode from any handset. No smartphone, no internet and, once reverse billing is in place, no cost. This channel is the reason SilicaGuard reaches people that every smartphone-based health tool structurally excludes.
- The **dashboard** serves coordinators, hospitals and eventually national stakeholders. A consumer of the data, not a producer.

## The four modules — and which of them use a language model

| Module | What it does | Method |
|---|---|---|
| 1. Risk Stratification Engine | Assigns a risk tier from the screening answers, with hard safety overrides that can raise a tier but never lower one. | **Deterministic clinical rules, on every channel, as of 9 December 2026.** A language model assigned the base tier on the online app until then. The rules are not yet clinically signed off and the v1 path is not yet on the versioned instrument (`ARCHITECTURE.md`). |
| 2. Longitudinal Deterioration Detection | Compares the current screening against the same worker's previous one on a tracked subset of answers and escalates on worsening. | Deterministic engineering. Not artificial intelligence and never described as such. |
| 3. Referral Routing and Follow Through | Matches a facility, sets an urgency deadline, issues a referral code, pre-alerts the facility, runs the reminder cascade, escalates on non-attendance. | Deterministic engineering. Not artificial intelligence and never described as such. |
| 4. Population Health Intelligence | A narrative summary of aggregate screening activity for the dashboard, with a deterministic fallback. | Genuine language-model application, on aggregate statistics only, never on an individual clinical decision. |

Everything else — the mobile interface, the dashboard, message dispatch, the USSD decision tree, the outreach planner, the education content — is engineering.

## Risk tiers

| Tier | Internally | In messages | Meaning | Action |
|---|---|---|---|---|
| 1 | Green | Level 1 | No current symptomatic indicators | Reinforce dust control and protective equipment; routine re-screen |
| 2 | Yellow | Level 2 | Cumulative unprotected exposure or mild isolated symptoms | Targeted education; shortened re-screen interval |
| 3 | Orange | Level 3 | Core chronic symptoms present; imaging indicated | Referral with a defined window; reminder cascade |
| 4 | Red | Level 4 | Red-flag indicators; possible complicated disease or active tuberculosis | Urgent referral within 48 hours with active tracking |

Colour is never used alone. Intervals and windows are subject to clinical sign-off (`docs/CLINICAL.md`).

## Where the system stands

SilicaGuard won the Cimas Healthathon 3.0 in August 2026. What exists is a working prototype. **What does not yet exist is a system that has ever touched a real patient.**

> **Re-audited 1 November 2026.** Phase One's backend rebuild landed between the Healthathon and now: the five irreversible decisions in `ARCHITECTURE.md` are all in code, and `docs/PROGRESS_LOG.md` records what changed. The clients still read the prototype routes, which is why the table below describes both.

### Built and working

| Component | State |
|---|---|
| Backend | Python and FastAPI, service layer separated from routing. **832 tests passing** and seven CI gates as of 1 November 2026, up from 189 and none in September. |
| Database | PostgreSQL through a managed free tier, Alembic migrations exercised forward and backward in CI. **Thirty-five tables**: the nine prototype tables plus the version-two model — people and contacts, the instrument and its rules as data, the content store, per-condition result rows, consent, users and an append-only audit log. |
| Mobile | React Native and Expo, eight screens, offline-first with a local queue |
| Dashboard | Static markup and vanilla script with charting and mapping: login, statistics, tier distribution, site breakdown, facility map, referral queue, outreach planner, miner directory, activity log |
| Referral lookup | Unauthenticated code lookup and attendance confirmation, so hospital staff can close a referral without an account |
| USSD | Working decision tree with a browser simulator |
| Messaging | Seven message senders through the gateway's REST interface, every send written to an audit table |
| Scheduler | Background jobs for the referral cascade, outreach announcements and database keep-alive |

### Not true yet

- No real patient has ever been screened. Every record is demonstration data.
- No ethics approval, no Ministry clearance, no data-controller registration.
- No USSD shortcode. No shortcode appears in any material until one is allocated.
- No confirmed message delivery to a physical handset outside the sandbox.
- **Instrument version one is approved and loaded** (`SILICA-ASM` v1, 10 December 2026) — but on a *relayed* attestation rather than the Clinical Lead's own entry on the pull request, with no citations, no Shona or Ndebele, and **four tier downgrades he has not confirmed**. No sign-off on any patient-facing text.
- Teach Mode as designed — illustrated in-app education cards — is not built; text-message health tips are the stand-in.
- No validation of any kind: no sensitivity, no specificity, no radiological comparison.
- Hosting outside Zimbabwe; device classification not formally determined. Phone numbers are stored in plaintext in the prototype `miners` table, which the clients still read; the version-two `contacts` table stores a keyed hash beside an encrypted value, and the old column goes when the clients move.
- **The prototype path still has two of the three architectural defects, and the version-two path has none.** `POST /api/screen` still produces one tier as columns and identity is still keyed on phone number there. **The model is no longer on it**: as of 9 December 2026 that route, `POST /api/ussd` and the handset's offline path all classify through one deterministic rule with one red-flag set (`backend/services/prototype_classifier.py`), so the same answers can no longer produce different tiers on different channels. Those rules are still the unsigned Healthathon draft. Alongside them, `POST /api/v2/screenings` runs a deterministic cascade over a versioned instrument, writes one result row per condition with its provenance, resolves identity without treating a number as a key, and refuses to screen without recorded consent. **The clients have not moved yet**, so what a worker meets today is still the prototype path — which is why this bullet stays under *Not true yet* rather than moving up the page.

## Scope decisions that are locked

No formal or enterprise mining in phase one. No chest X-ray or imaging analysis. No WhatsApp. No QR codes. No voice or IVR. No mercury toxicity module. Not reopened without an explicit, recorded, team-wide decision.

## Documentation

| File | What it holds |
|---|---|
| `docs/master/MASTER_REFERENCE.md` | The master document, rendered from the `.docx`. Source of truth. |
| `ROADMAP.md` | Phases, exit criteria, critical path, individual deadlines. Current phase: Zero. |
| `ARCHITECTURE.md` | The five irreversible decisions, the classification decision, principles, pipeline, data model. |
| `docs/STACK.md` | Stack, accounts, repository layout, branching, definition of done, testing, CI gates, local setup. |
| `docs/CLINICAL.md` | The instrument: corrections required, version two question set, sign-off record. Owner: Gabriel. |
| `docs/CHANNELS.md` | USSD, messaging, devices, dashboard constraints. |
| `docs/SECURITY.md` | Legal obligations, consent, threat model, controls, roles, incident response, pre-pilot checklist. |
| `docs/REGISTER.md` | What the national register is and is not; stewardship; data classification. |
| `docs/VALIDATION.md` | External evidence, realistic performance, validation questions, research partners. |
| `docs/FIGURES.md` | The only permitted source of numbers for any material. |
| `docs/API_CONTRACT.md` | The v1 API request/response shapes both frontends build against. |
| `docs/PROGRESS_LOG.md` | Dated, append-only build history. |
| `CONTRIBUTING.md` | The five operating disciplines, working practices, ownership, decision rights. |
| `CLAUDE.md` | Operating guidance for AI-assisted development sessions. |

## Running it

```
cd backend
python -m venv venv && ./venv/Scripts/activate           # Windows
pip install -r requirements.txt -r requirements-dev.txt
copy .env.example .env                                    # fill from the vault
uvicorn main:app --reload                                 # http://127.0.0.1:8000, Swagger at /docs
pytest
./venv/Scripts/python.exe scripts/seed_demo_data.py       # synthetic demo data
```

Mobile: `cd mobile && npm install && npx expo start`. Dashboard: open `dashboard/index.html`. USSD: `http://127.0.0.1:8000/ussd-simulator`. Full setup, Alembic, environments and procedures in `docs/STACK.md`.

## Team

Panashe M. Chandiwana — Team Leader, Founder, Backend and AI Engineer. Takudzwa — Mobile, Web and Design Engineer. Gabriel — Clinical Lead. Dr S. Bopoto (Cimas) — mentor, advisory.
