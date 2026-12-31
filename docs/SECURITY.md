# Data governance, security and ethics

> Derived from `docs/master/MASTER_REFERENCE.md` §14 and §16 (Master Reference v1.0, September 2026). The master document wins on any conflict. The team is not legally qualified; the specifics must be confirmed by a lawyer and directly with the relevant authorities. **Built** = true today; **Planned** = specified, not yet in place. First audited 18 September 2026 against the prototype; **re-audited 1 November 2026** after Phase One's backend rebuild, so the markers in this file describe the code as it stands rather than as it stood in September.

The standard applied: the system holds sensitive health data about a vulnerable population, and it is built as though a breach would be both a legal event and a personal catastrophe for the people in it, because it would be.

## Legal obligations — all Planned, several before the first real record

- Zimbabwe's **Cyber and Data Protection Act** treats health data as sensitive personal information, requires data controllers to register with the data protection authority, and requires a data protection officer. Assume this must be complete before the first real record.
- **Research ethics approval** from the Medical Research Council of Zimbabwe before screening real people under a protocol. The submission needs the instrument at a specific version, consent documents in all three languages, data flows, retention period and withdrawal mechanism.
- **Medical device classification** with the Medicines Control Authority of Zimbabwe requires a formal determination. The system is designed to sit outside device classification; obtaining the determination is a pre-pilot checklist item. **It is never described as settled.**
- **Ministry of Health and Child Care clearance** at national and district level before any deployment.

## Consent design — Built, except the worker-facing opt-out

Consent is layered, recorded as data, and separated into distinct permissions rather than bundled.

| Permission | Scope | Notes |
|---|---|---|
| Screening and referral | The core service: screening, tier, referral, and the messages required to deliver that. | Required to proceed. |
| Longitudinal record | Retention for comparison at future screenings. | Separable — a worker may accept screening and decline retention. |
| Contact by message | Result messages, reminders, escalation. | Required for follow-through. Distinct from education broadcast. |
| Education broadcast | Unsolicited health education messaging. | Separate consent with a working, permanent opt-out. |
| Research and national statistics | De-identified data for validation, research, aggregate reporting. | Separate and refusable without losing the service. |
| Employer disclosure | Any disclosure of individual results to an employer or programme sponsor. | **Future phase only.** Separate, specific, refusable. Never bundled. |

For USSD, consent is a short statement in spoken register followed by an explicit keypress, recorded with a timestamp and the version of the consent text displayed. Consent text is versioned content like every other patient-facing string.

**Built, as of 1 November 2026.** `consent_texts` and `consent_records` (migration `0004`, uniqueness in `0008`), `backend/services/consent.py`, `backend/routers/consents.py`. Three properties are enforced in code and tested:

- **Absence is never consent.** A permission nobody recorded reads as not granted. No default, no inheritance from a related permission, and no grant implied by a programme — an employer-funded cohort does not consent on a worker's behalf.
- **A record must name the wording.** `consent_text_id` is required and must name an *approved* text, because a row saying "agreed" with nothing attached is not evidence. The wording itself is a message code in the content store, so consent text goes through the same review, the same three languages and the same GSM-7 checks as every other patient-facing string.
- **A withdrawal is recorded, never a deletion.** The original row is kept and stamped, so "granted, then withdrawn on this date" stays distinguishable from "never granted".

`employer_disclosure` **cannot be granted at all** — `record()` refuses it, so the boundary exists in code before any commercial pressure exists to blur it. A refusal may still be recorded, because a refusal is a real answer. `may_disclose_to_employer()` is written as a real per-person lookup rather than a hardcoded `False`, so the day a formal-sector module exists the check is already in the code path.

**Consent capture does not work until the Clinical Lead approves a consent text.** That is correct sequencing rather than a gap: nobody is asked to agree to unreviewed wording, and `GET /api/v2/consents/texts/{code}` returns `404` until one is approved.

**Planned — the worker-facing opt-out, and the two channels.** `POST /api/v2/consents/withdraw` requires a token, so withdrawal is staff-operated today. A worker's own withdrawal should not need one, but an open endpoint keyed on a person id would let anyone stop anyone's referral reminders — a harm to the person it pretends to serve. The worker-facing route is the USSD and SMS opt-out, reaching the same service function server-side through the gateway, and it lands with item 1.9 alongside the USSD consent keypress screen. Until then §14.2's "working and permanent opt out" is not finished.

**Still true today**: neither channel asks for consent yet, and the v1 education broadcast (`POST /api/education/broadcast`) still sends without it. The gate exists — `consent.may_broadcast()` — and cannot be wired until the v1 `miners` rows map to `persons`, which is the adapter (item 1.11). The broadcast route is Bearer-protected, so only the team can fire it, which bounds the exposure without excusing it.

## The employer boundary — the most consequential governance rule

If an employer or insurer funds screening, that organisation **never receives individual results** without separate, specific and refusable consent from the worker. It receives aggregate exposure and risk intelligence. Any individual fitness-to-work communication goes through a clinician, never through a data interface.

Built into the programme model now, before any commercial pressure exists, it is defensible to a union, a ministry and an ethics committee. It is also commercially load-bearing: it is the reason workers answer honestly rather than concealing symptoms to protect their jobs, and honest answers are what make the data worth paying for. The technical control is that programme scoping is enforced at the data-access layer, with a test that attempts cross-programme access and confirms it fails (`ARCHITECTURE.md`, the nullable programme reference).

## Data sovereignty — decision due before the pilot

Hosting is currently outside Zimbabwe (Render, Oregon; Supabase, eu-west-1), a gap relative to national policy expectations that Professor Mushiri has already flagged. Three honest options: accept and disclose it for the pilot; move to in-country hosting; or split the architecture so identifiers remain in Zimbabwe while de-identified analytics run elsewhere. Any is defensible if chosen deliberately and explained. What is not defensible is being asked and having no answer.

## Ownership of the register

A national register of workers' occupational health data should not be owned by a startup, and saying so first is what protects the project. SilicaGuard is the **operator and technical custodian**; stewardship belongs with the Ministry of Health and Child Care, with a defined governance structure and handover path. Stated in the first substantive Ministry meeting, unprompted. Detail in `docs/REGISTER.md`.

## Threat model

| Threat | Realistic scenario | Primary control | Today |
|---|---|---|---|
| Lost or stolen field device | A handset lost at a mine site with queued screenings and a pre-synced roster. | Encrypted local storage, access code, minimal retention, server-side revocation, remote wipe. | Unencrypted AsyncStorage, no PIN, no protocol. |
| Credential compromise | A reused or phished password gives access to hosting or the database. | Password manager, unique credentials, two-factor by authenticator, least privilege, no shared logins. | Personal accounts; no vault; Phase Zero. |
| Insider or over-broad access | A dashboard account sees far more than needed; an engineer queries production out of curiosity. | Role-based access scoped to site, facility or programme; read auditing; production access restricted and logged. | **Built**: seven scoped roles, deny by default, append-only read auditing that records refusals. **Still true**: the dashboard exercises only the two prototype roles until Week 22, the v1 Bearer routes check a token rather than a capability (item 1.11), and production is queried directly for diagnosis with no restriction or log on that path. |
| Data exposure through a test or demo | A staging demo sends a real message; production data copied to a laptop. | Separate credentials per environment; synthetic data outside production; prohibition on copying production data. | One environment; one credential set. |
| Message misdelivery | A result goes to a recycled number now held by a stranger. | Number verification, delivery-failure handling, reverification of dormant contacts, minimal clinical detail in text. | None; ORANGE text names an X-ray and a hospital. |
| Interception in transit | Data intercepted between device, gateway and backend. | Transport encryption everywhere, certificate validation, webhook signature verification where supported. | HTTPS on Render and Supabase; no webhook verification. |
| Public endpoint abuse | The open referral lookup is enumerated to harvest data. | Non-sequential codes from a restricted alphabet; rate limiting; lockout; minimal data returned; all lookups logged. | Codes non-sequential (built). **Every lookup logged, hit or miss (built 2 November 2026)** — a miss is an `allowed=False` row, so a walk through the code space appears as a run of refusals in `GET /api/v2/audit/refusals` rather than as nothing. **Rate limiting and lockout built 30 December 2026** (`backend/services/rate_limit.py`): a generous attempt ceiling plus a tight, separate budget for **misses**, because enumeration is made of misses while a clerk typing a code off an SMS hits almost none. A success clears the miss count. Both referral-code surfaces share one bucket. The audit write is now bounded: one row when a lockout begins and none afterwards, with the refused attempts counted on it. **In-process, so per-instance and cleared by a restart**, and it **fails open** — see below. |
| Dependency compromise | A vulnerable or malicious package enters the build. | Pinned dependencies; vulnerability scanning in CI; high severity blocks merge. | Backend requirements largely unpinned; no CI. |
| Coercion or pressure to disclose | An employer, official or other party pressures the team for individual results. | The employer boundary; a documented refusal position; a governance process; consent records. | No consent records exist to point to. |
| Loss of data | Corruption, deletion, provider failure. | Automated backups, tested restores, recovery objectives, reversible migrations. | No backups configured beyond the provider default; no restore ever tested. The 6 September Supabase pause was recovered by a dashboard restore, not a backup. |

## Controls by layer

| Layer | Control |
|---|---|
| Transport | Encryption in transit on every connection including gateway callbacks. No unencrypted endpoint in any environment. Webhook payloads verified where the provider supports signing. |
| Storage at rest | Encryption at rest. Direct identifiers separated from clinical content into distinct tables with distinct access paths. National identity numbers, if collected, stored only as a salted hash. |
| Key management | Secrets in the hosting platform's secret store and the vault. Never in the repository, a chat message or a log. A secret exposed once is rotated immediately and the exposure recorded. |
| Application | Input validation through request schemas. Parameterised queries only. Rate limiting on public endpoints. Idempotency on webhooks and synchronisation. No personal data in error messages. |
| Authorisation | Role-based least privilege. Every clinical read scoped to the requester's legitimate relationship with that record. |
| Device | Encrypted local storage, access code, minimum pre-synced data, clearing of synced records, lost-device procedure with server-side revocation. |
| Messaging | Minimal clinical detail. A message says a result requires attention and directs to a facility; it does not name a suspected disease on a handset that may be shared. |
| Audit | Append-only audit of clinical reads and writes, consent changes, merges, exports and administrative actions, retained and reviewable. |
| Backup | Automated encrypted offsite backups; restore tested before the pilot and at least once during it. A backup that has never been restored is not a backup. |
| Build and supply chain | Pinned dependencies, vulnerability scanning, secret scanning, protected `main`, review before merge. |

## Roles and permissions — Built, backend only

| Role | Can see | Cannot see |
|---|---|---|
| Village health worker | People they are screening at their assigned site, their own encounters, the pre-synced roster for that outreach. | Other sites, other workers' encounters, national data. |
| Facility user | Referrals directed to their facility; the lookup and confirmation function. | Screenings with no referral to them, other facilities' referrals, aggregate national data. |
| District coordinator | Aggregate and operational data for their district; referral ageing. | Identified records outside their district; clinical detail beyond what coordination requires. |
| National stakeholder | Aggregate views with small-cell suppression. | Any identified record. |
| Researcher | Pseudonymised extracts under an approved protocol. | Direct identifiers and the re-identification key. |
| Programme sponsor | Aggregate data for their own cohort only. | Individual results; anything outside their cohort. |
| Administrator | System configuration, instrument versions, user management. | Routine clinical browsing. Administrative access is not a licence to read records; every read audited. |
| The person screened | Their own record and referral status. | Anyone else's. |

**Built, as of 1 November 2026** — `users` and `audit_log` (migration `0010`), `backend/services/authz.py`, `backend/services/audit.py`, `backend/routers/admin.py`. Seven of the eight rows above are roles with capabilities and a scope; the eighth, **the person screened**, has no login — a worker reaches their own record through USSD and the card in their pocket, so their access is bounded by the participant code rather than by a role.

**A role plus a scope, never a role alone.** "Facility user: can see referrals directed to their facility" is not a role, it is a role *and* a facility; a village health worker covers a handful of workings, not one and not all. Creating a scoped role with no scope is **refused**, because it passes every capability check and is bounded by nothing. The scoped-query helpers narrow to **nothing** when the scope is missing, never to everything — that is the whole reason they exist instead of an inline condition.

**Deny by default.** A capability a role does not list is refused, including one that does not exist, so a new capability is invisible to every role until somebody grants it deliberately.

**Administrative access is not a licence to read records.** The administrator role holds `admin.manage`, `person.merge` and `aggregate.read` — and deliberately **not** `person.read` or `screening.read`. An administrator who needs a worker's record has to be given a clinical role as well, which is a decision somebody makes rather than a capability that arrives with the job. A test asserts it, as do twenty-one other negative tests drawn from the "cannot see" column above.

**Passwords are hashed** with `hashlib.scrypt` and a per-user salt. The prototype accounts compared plaintext from an environment variable. **`SECRET_KEY` no longer falls back to `"dev-secret"`** — that default meant a production instance missing the variable signed tokens with a value published in this repository, so anyone could mint an administrator token; it now raises at signing time.

**The prototype accounts are self-disarming.** `hospital` and `cimas` authenticate only while the `users` table is empty. The moment a real user exists they stop working, and a token issued to one stops working with them. That is deliberately not a feature flag: a flag nobody turns off is how a prototype credential reaches production.

**The first administrator is created by `backend/scripts/create_admin.py`**, which needs database access. The prototype accounts do not hold `admin.manage`, so they cannot create one — and the two alternatives were both worse: widening them defeats the point of retiring them, and letting the route run unauthenticated while the table is empty opens a window in which whoever reaches a fresh instance first owns the system.

### The audit log

Append-only: there is no update and no delete anywhere in `services/audit.py`, and a test asserts that by inspecting the module, because a log that can be edited afterwards answers nothing. Enforced in the service layer rather than by a trigger — triggers are PostgreSQL-only and invisible to the SQLite unit suite (§16.2).

- **A refused access writes a row.** These are the rows that matter: a role boundary nobody can show being enforced is a boundary nobody can show exists. `GET /api/v2/audit/refusals` lists them.
- **"Who has read my record?" is answerable.** `GET /api/v2/audit/persons/{id}`, and reading the trail is itself audited — an audit log nobody's reads are recorded in is a log that can be mined quietly.
- **No personal data in a log line**, checked rather than trusted — in two places, because the audit log was never the only thing writing lines.
  - In the **audit log**: a forbidden-key list rejects a name, a number, an answer or a password in `details`. A failed-login row records neither the address tried nor the password.
  - In the **application log**, built 10 November 2026. `services/notifications.py` logged the recipient's telephone number on every send, again on every failure, and logged the gateway's whole response body — which carries `SMSMessageData.Recipients[].number`, so removing the number we passed in would have left the number arriving back from the provider. That third line is the one that mattered, because it is the one nobody thinks to look for; `services/email_notifications.py` logged its provider's body the same way. Every sender now logs `worker=<id> template=<name>` and an HTTP status, which still answers "did this worker's RED result get out?" from the log alone while carrying nothing a leaked log file could be used to contact anybody with. Guarded behaviourally (a fake gateway answering the way Africa's Talking does, asserting the number appears nowhere, including through a traceback) **and structurally** — an AST sweep over every service, router and script that fails on a `logger.*` call taking an argument named like personal data, or a provider's whole response. The sweep exists because a behavioural test only covers the call sites somebody exercised, and the next leak will be in one nobody has written yet.
- **An audit write cannot fail a clinical write.** `record()` joins the caller's transaction so a screening is never lost because a log row would not fit; a refusal commits on its own session, because a refused request has no transaction to join and is never allowed to turn a clean `403` into a `500`.

**Built 2 November 2026 — a programme sponsor's aggregates are narrowed to their cohort.** `authz` has had scoped query helpers since the role model landed and **no route applied one**, so a sponsor reading `GET /api/v2/dashboard/*` was handed every cohort's numbers and the community outreach ones alongside their own. §16.3's rows are not equivalent and the fix follows them rather than flattening them: a district coordinator is refused *identified* records outside their district and may still see the national picture, while a sponsor is refused "anything outside their cohort" — the aggregate included, which is §14.4's reasoning, since an employer or insurer paying for screening must not be handed a picture of anybody else's workforce with their own. A national stakeholder's and a researcher's purpose *is* the national picture, so neither is narrowed. The sponsor's referral counts are narrowed through their cohort's sessions too, because half a boundary is not a boundary. `GET /api/v2/outreach/*` **refuses** a sponsor rather than narrowing: `outreach_visits` carries no programme and its `site` is free text by deliberate design, so there is no column to narrow on — deny by default, with the refusal recorded, and resolved by item 1.11.

**Whether aggregates should also be narrowed by district is left open**, deliberately: the district coordinator role declares a district scope that no aggregate route applies, and the master document does not require one, since an aggregate names nobody. A test asserts the current behaviour so that narrowing it later is a deliberate change rather than a drift. **This needs the team's decision, not a pull request.**

**Built 2 November 2026 — the identity routes consult the role table.** Every route in `backend/routers/persons.py` used the plain v1 token dependency, so the role model sat beside them and was never asked. Until this landed, **any authenticated account** could read `GET /api/v2/persons/{participant_code}` — which decrypts a name and a telephone number — including the three roles §16.3 refuses an identified record outright (a national stakeholder: "Any identified record"; a researcher: "Direct identifiers and the re-identification key"; a programme sponsor: §14.4), and could merge two people through `POST /api/v2/persons/merges`, which `ARCHITECTURE.md` calls a clinical safety event belonging to one named role. The reads and merges now require `person.read` and `person.merge` respectively, and `person.merge` is held by the administrator alone.

**And none of it was recorded.** `person.read`, `person.merge`, `person.unmerge` and `person.match_decide` were all declared in `audit.ACTIONS` and written by nothing, so `GET /api/v2/audit/persons/{id}` — the route whose purpose is answering "who has read my record?" — returned an empty list however many people had. Each of the four is now written on success and on refusal, keyed to the `person_id`, so the question is answerable. A test asserts that no action stays declared-but-unwritten, and another asserts no route in that file is back on the plain token dependency.

Two things are recorded in both places on a merge, because they are different facts: the payload's `merged_by` names the clinician who **judged** two records to be one person, and the audit row names the **account** that submitted it. One answers "who decided this?", the other "who did it?".

**The same sweep found `routers/consents.py`.** `GET /api/v2/persons/{code}/consents` and `POST /api/v2/consents/withdraw` were on the plain token dependency too, so any authenticated role could read a named worker's consent position or withdraw a permission on their behalf. They now need `consent.read` and `consent.write`, which §16.3 gives to the village health worker. A withdrawal writes an audit row, because §14.3 requires the withdrawal mechanism to be **demonstrable** — "granted, then withdrawn on this date" is a different story from "never granted". A test now walks every router and fails if any file serving an `/api/v2` path still imports `get_current_user`.

**Nothing broke**: both prototype accounts hold `person.read`, so the dashboard's lookup works where it already worked, and no client calls these routes today (`grep` across `dashboard/` and `mobile/src` finds none). `POST /api/v2/persons/resolve` stays unauthenticated — the field application has no login — and its audit row lands with the unauthenticated-device sentinel.
**Built 2 November 2026 — a programme sponsor's aggregates are narrowed to their cohort.** `authz` has had scoped query helpers since the role model landed and **no route applied one**, so a sponsor reading `GET /api/v2/dashboard/*` was handed every cohort's numbers and the community outreach ones alongside their own. §16.3's rows are not equivalent and the fix follows them rather than flattening them: a district coordinator is refused *identified* records outside their district and may still see the national picture, while a sponsor is refused "anything outside their cohort" — the aggregate included, which is §14.4's reasoning, since an employer or insurer paying for screening must not be handed a picture of anybody else's workforce with their own. A national stakeholder's and a researcher's purpose *is* the national picture, so neither is narrowed. The sponsor's referral counts are narrowed through their cohort's sessions too, because half a boundary is not a boundary. `GET /api/v2/outreach/*` **refuses** a sponsor rather than narrowing: `outreach_visits` carries no programme and its `site` is free text by deliberate design, so there is no column to narrow on — deny by default, with the refusal recorded, and resolved by item 1.11.

**Whether aggregates should also be narrowed by district is left open**, deliberately: the district coordinator role declares a district scope that no aggregate route applies, and the master document does not require one, since an aggregate names nobody. A test asserts the current behaviour so that narrowing it later is a deliberate change rather than a drift. **This needs the team's decision, not a pull request.**

**Planned**: the dashboard exercises only the prototype roles until the Week 22 rebuild, so the negative tests are what protect the boundary in the meantime (`docs/IMPLEMENTATION_PLAN.md` §12 item 13). The v1 Bearer routes still use the plain token dependency rather than a capability, and move across with the adapter (item 1.11). Rate limiting and lockout on the **public lookup** and on **`POST /api/auth/login`** are both built (30 December 2026) — see below for each.

**Built 2 November 2026 — the four unauthenticated referral-code routes are audited.** `GET /api/referrals/lookup/{code}`, `POST /api/referrals/lookup/{code}/confirm-attendance`, `GET /api/v2/referrals/{code}` and `POST /api/v2/referrals/{code}/close` were the only clinical surfaces escaping §16.3's audit, and they escape it from the most exposed position in the system: no login, by design, because hospital staff have no dashboard account. Each records a row on a hit and an `allowed=False` row on a miss or a refused write.

Three decisions in it:

- **The actor is a sentinel, not an absent principal.** `audit.FACILITY_LOOKUP` records `actor_role: "facility_lookup_unauthenticated"`. A NULL actor must mean one thing — left empty, an unauthenticated facility caller would be indistinguishable from a route that forgot to pass its principal, and "who read this worker's record?" must be answerable with *something*. The role is deliberately absent from `authz.ROLES`, holds no capability, and `require()` can never produce it: it is a log label, not an account.
- **A read that cannot be recorded does not happen.** On this surface the audit row is load-bearing, which is the opposite of the rule everywhere else, and the difference is what silence costs: a screening lost because a message failed is a worker who was screened and never told, so the recording is what is worth saving; a lookup served without a log is a read of a name and a telephone number that nobody can account for afterwards. A failure on the *miss* path still returns a clean 404, because an attacker must not be able to tell the log is broken by watching status codes.
- **`object_id` is capped at 64 characters.** It records the code that was *attempted*, so an arbitrary string from the request path reaches the table.

**And `POST /api/v2/screenings` recorded nothing**, which was the largest gap of the set: the deterministic cascade is the clinical act this whole system exists to perform, and §16.3 is an audit of clinical reads *and writes*. It now writes a row per submission naming the session, person, channel, tier, conditions, referrals and instrument version — never an answer, a name or a number. A replay writes nothing, matching the clinical behaviour; an incomplete session writes an `allowed=False` row naming the missing questions. The actor is a second sentinel, `audit.UNAUTHENTICATED_DEVICE`, because the handset has no login.

**One route where a failed audit write must not fail the request.** `audit.record_best_effort()` is used by the screening submit alone: the screening is already committed when the row is written, and §10.3's "a completed screening is never discarded" decides it — the worker gets his tier, the failure is logged at ERROR. This is the **opposite** of the rule for a read, where refusing is right because nothing is lost by refusing and an unaudited read of an identified record is precisely what §16.3 forbids. Both directions are tested, so neither can be adopted for the other case by accident.

**This was detection, not prevention, and it was not free**: an unauthenticated caller could grow the audit table one row per attempt. **Closed on 30 December 2026** by `backend/services/rate_limit.py`, with three properties worth stating because each is a deliberate trade:

- **Misses are counted separately from attempts**, and the miss budget is far tighter. Enumeration is made of misses; a facility holding real codes generates almost none. So a busy hospital is not punished for being busy, and a success *clears* the miss count — a clerk who mistypes twice and then succeeds has demonstrated they hold real codes.
- **The audit write is bounded.** One row when a lockout begins and none afterwards, with the attempts it absorbs counted on that row. Detection is not lost: a lockout row is a louder signal than a run of individual refusals, and it still reaches `GET /api/v2/audit/refusals`.
- **It fails open, and that is the right default here and nowhere else.** This route is a hospital's only way to confirm that a referred miner attended, and referral completion is the metric the whole system is judged on. A limiter bug that silently locked out every facility would corrupt that number *and look like miners not attending rather than like a software fault*. An enumeration window is recoverable; a hole in the completion data is not. A test asserts the fail-open behaviour, because the first version of this module documented it and did not implement it.

**Two limits remain, and the first has a hard deadline.**

**The state is in memory, so every limit is per-instance and a restart or a free-tier sleep clears it.** That is acceptable today because there is exactly one instance, which makes per-instance and per-deployment the same thing. **It stops being acceptable the moment staging or production runs more than one instance**: each instance would hold its own budget, so the effective limit multiplies by the instance count and a lockout on one does not apply to the others. **This must be revisited before any environment scales past a single instance** — item C6 creates staging, and whoever sets its instance count owns this. A shared store is the fix; by then there is a staging environment to test one in. And the caller key is an address, which bounds what the limiter can claim. It comes from `services/client_address.py` — the **rightmost** `TRUSTED_PROXY_HOPS` entry of `X-Forwarded-For`, which Render's proxy sets and a caller cannot choose. **The first version of the limiter took the leftmost entry instead** (corrected 30 December 2026, PR #86), which a caller *can* choose, and which therefore bought a fresh budget per request. Even now it limits rather than prevents: somebody with addresses to spend gets a bucket per address. It is never used for identity or authorisation, never recorded against a person, and every attempt is still logged.

### Login — built 30 December 2026

`POST /api/auth/login` had no rate limit and no lockout: an unauthenticated,
unlimited guessing surface against credentials. `backend/services/login_rate_limit.py`
is the control. It shares the sliding-window arithmetic with the lookup limiter
and **nothing else** — the policies are opposites and live in separate modules
so that neither file's docstring claims a property the other's code has.

- **Two budgets, two attacks.** Keyed by **account** (a keyed, domain-separated
  HMAC of the normalised email, under `IDENTITY_HMAC_KEY`, purpose
  `login_email`) it catches brute force against one account from anywhere.
  Keyed by **caller address** it catches a spray — one guess against each of
  many accounts — which trips no single account's budget at all. Neither sees
  the other's attack, which is why the budgets are separate numbers.
- **The email is never stored, logged or compared in the clear**, and the
  account key is never joined to a person, never written to `persons` and
  never a matching key. `crypto.PURPOSES` says so beside the value.
- **It is the same key and the same derivation as `contacts.number_hmac` and
  `persons.name_hmac`, not a separately derived one.** Stated precisely, because
  "purpose-derived key" would mean something stronger than what is here: the key
  material is byte-identical across all four purposes, and the separation is in
  the *message* — `HMAC(key, purpose + ":" + normalised_value)` — not in a subkey.
  There is no HKDF step. Domain separation makes a cross-purpose collision
  infeasible, which is what the separation is for, and it is **not** compartment-
  alisation: anyone holding `IDENTITY_HMAC_KEY` can test a guess at an email just
  as they can test a guess at a phone number. A second key was considered and
  rejected as a second thing to configure, rotate and forget — a defensible trade,
  and recorded here so it is a decision rather than an assumption. The rotation
  consequences, including the one purpose rotation does *not* touch, are under
  **Rotation** below.
- **Every failure is identical from outside.** A wrong password, an unknown
  account and a locked-out account return the same `401` and the same string,
  and a locked-out caller gets **no `Retry-After`** — deliberately unlike the
  lookup's `429`, which would confirm the account exists and that the guessing
  was noticed. The cost: a legitimate locked-out user cannot be told why.
- **Time based only.** A lockout expires; nothing here disables an account and
  no administrator unlocks anything. The residual attack is that somebody who
  knows an email can burn its budget and lock it for `LOGIN_LOCKOUT_SECONDS` —
  inherent to keying by account, mitigated by keeping the window to fifteen
  minutes. A day would be a weapon.
- **It fails closed: a limiter fault refuses with `503`.** The opposite of the
  lookup, for the opposite reason. There is no clinical data behind this route,
  only credentials, and a sign-in box that is briefly unavailable is
  recoverable in a way a guessed administrator password is not. A *recording*
  fault, after the caller has already been judged, still returns the `401`.
- **`IDENTITY_HMAC_KEY` is now required for login**, which it was not before.
  A server missing it refuses every sign-in. `GET /api/health` reports
  `identity_keys` so that is visible before a demonstration rather than at the
  sign-in box. `_signing_key()` already behaved this way for `SECRET_KEY`.
- **The audit write is bounded.** `auth.login_failed` still records each
  evaluated failure — it is what makes stuffing visible — and stops once a
  lockout engages, because the gate refuses before the credentials are read.
  **One `auth.login_locked_out` row per lockout, never one per attempt.**
- **The account budget enforces; the address budget observes.** Two modes
  rather than one, and reasoned rather than inherited: the account budget
  touches no address, so the unverified `TRUSTED_PROXY_HOPS` hop count cannot
  affect it. The address budget is keyed by that address, and if an unexpected
  layer sits in front of Render every caller keys to the same bucket and
  enforcement would lock the whole team out of the dashboard at once.
  `tools/xff_probe/` settles it; `LOGIN_ADDRESS_RATE_LIMIT_MODE=enforce` turns
  it on afterwards.

**The cross-account alarm — built 31 December 2026, and it refuses nothing.**
Both budgets above are per key, and a wide spray trips neither: one guess
against each of ten thousand accounts, from ten thousand addresses, is one
failure per account and one per address. Nothing is locked out and nothing
looks wrong, which is the shape somebody with a list of emails and a botnet
would choose precisely because per-key counting cannot see it.

- Failed sign-ins are therefore counted across **every** account and address in
  a rolling window. Above `LOGIN_GLOBAL_FAILURE_THRESHOLD`, **one warning and
  one `auth.login_failure_alarm` audit row per window** — not per failure.
- **It cannot refuse, lock out or delay anybody.** A global threshold that
  blocked would hand an attacker a way to shut the entire team out of the
  dashboard with traffic they do not even have to aim: a denial of service
  bought for the price of some failed sign-ins, and worse than the spray it
  would prevent. The row carries `locked_out: False` so a reader of
  `GET /api/v2/audit/refusals` is not left wondering whether somebody was.
- **The row names no account and no address, not even a hashed one.** There is
  no single subject — the signal is the aggregate, and naming one of the
  accounts caught up in it would be arbitrary and would put an identifier in a
  row that does not need one.
- **It counts on an instance of its own**, not on either budget. Fed from the
  account budget it would miss a failure whose email did not parse; fed from
  both it would count a parsed email twice. More importantly, `record_miss()`
  returns early when the limiter is disabled, so an alarm riding a budget
  would go dark exactly when somebody pulls `LOGIN_RATE_LIMIT_ENABLED=false`
  during an incident. **Disabling a control must not blind the thing that
  watches it**, and `LOGIN_GLOBAL_ALARM_ENABLED` is a separate switch for the
  same reason.
- **Fifty in ten minutes is an operational estimate, not an evidence-backed
  figure**, and is marked as one because `docs/FIGURES.md` governs every
  number that describes the world while this one describes only our own
  traffic. The dashboard has a handful of users, so a bad morning across the
  whole team is a few failures. It needs re-setting from observed data: too
  low and the row is noise nobody reads, which is worse than no row at all.
- **`observe` and `enforce` are the same thing here**, because the alarm never
  refuses. `GET /api/health` reports `global_alarm` as `on`/`off` rather than
  as a mode, since a field reporting a distinction the code does not make is
  worse than no field.

**Still not built, and not pretended to be: nothing alerts a human.** The
warning and the row are written where somebody has to go and look. Routing
them to an email, a dashboard tile or a pager is not here. **Per instance**
applies as above — two instances halve the alarm's sensitivity rather than
doubling its threshold, which is the safe direction but is still a reason it
needs revisiting with staging.

**And the per-instance limitation above applies to this surface too**, with the
same deadline: the login budgets are in memory, so more than one instance
multiplies the effective limit.

## De-identification and analysis — Planned

All analysis, dashboards and reporting run against a de-identified view by default. Direct identifiers are removed, not masked, and the re-identification key held separately under the governance process. Small-cell suppression on every aggregate output, thresholds set in advance. Site-level reporting considered carefully: a small workings with few workers is close to identifying and may need grouping upward. **Today**: every dashboard number is computed on the identified tables.

## Incident response — Planned, written before it is needed

1. **Detect and contain.** Revoke the affected credential or device access immediately. Containment before investigation.
2. **Assess.** What data, how many people, identified or not, still exposed?
3. **Record.** A written incident log started at the moment of detection.
4. **Notify.** The data protection authority and affected individuals as the law requires, through district and facility structures where direct contact is not practical.
5. **Remediate.** Fix the cause, verify the fix.
6. **Review.** A blameless written review within two weeks, changes tracked to completion.

Incident owner: the team leader, unless the incident concerns his access, in which case the mobile engineer. Authority and ethics-committee contact details recorded before the pilot.

## Security roadmap

| Phase | Security work |
|---|---|
| Zero | Password manager and two-factor across all accounts. Secret scanning and dependency scanning in CI. Separate credentials per environment. Written lost-device procedure. |
| One | Identifier/clinical separation in the new schema. Encryption at rest. Hashed national identity numbers. Consent records. Role model implemented. Audit logging of clinical reads and writes. |
| Two | Device encryption and access code. Rate limiting and lockout on the public lookup. Message content minimisation. Backup automation and a tested restore. |
| Three | Data-controller registration complete. Sovereignty decision implemented. Independent security review if a partner or budget allows. Incident response rehearsed. Pre-pilot checklist signed. |
| Pilot and beyond | Periodic access review, audit review, restore testing, dependency updates, threat-model review on any material architecture change. |

## Pre-pilot security checklist

No real screening takes place until every item is true and the list has been signed and dated.

- [ ] Data-controller registration complete and a data protection officer named.
- [ ] Ethics approval granted, with the approved consent texts loaded as versioned content.
- [ ] Encryption in transit and at rest verified, not assumed.
- [ ] Identifiers separated from clinical content; identity numbers hashed.
- [ ] Role-based access implemented and tested by attempting access that should fail.
- [ ] Audit logging active for clinical reads, writes, merges, exports and consent changes.
- [ ] Backups automated and a restore successfully tested end to end.
- [ ] Device encryption, access code and lost-device procedure in place; health workers trained on it.
- [ ] Staging and production fully separated; no possibility of a test message reaching a real person.
- [ ] Public lookup rate-limited and monitored.
- [ ] Incident response plan written, owner named, authority contacts recorded.
- [ ] No production data on any personal device or personal account.

Signed: ______________________ Date: ____________

## Identifier storage and key handling — Built, with one gap named

> Implements the "Storage at rest" and "Key management" rows above, and `docs/IMPLEMENTATION_PLAN.md` §12 item 11. Code: `backend/services/crypto.py`.

### Two columns for one value

Every direct identifier is stored twice: a **keyed hash** for equality lookup and an **encrypted value** for use.

| Value | Hash column | Encrypted column | Why both |
|---|---|---|---|
| Telephone number | `contacts.number_hmac` (indexed) | `contacts.number_encrypted` | A number must be *found* — the USSD webhook arrives with a caller number — and also *sent to*. |
| Name | `persons.name_hmac` (indexed) | `persons.name_encrypted` | Exact-match candidate lookup without a plaintext index; a health worker and a referral letter need the name back. |
| National identity number | `persons.national_id_hash` (indexed) | **none** | §16.2: stored only as a hash. It is used for matching and never displayed, so there is nothing to recover. |

An encrypted column cannot be indexed for equality and a hash cannot be reversed, so one alone cannot do both jobs.

### Three decisions worth stating plainly

**A keyed hash, not a per-row salt.** The textbook answer for storing an identifier is a random salt per row, and it is the wrong answer here: a per-row salt makes two records holding the same national identity number hash differently, which destroys the one deterministic match §8.2 relies on. The key *is* the salt, it is the same for every row, and it lives in the platform secret store rather than in the database. This protects against disclosure of the database; it does **not** protect against disclosure of the database and the key together. That is the trade-off, and it is accepted rather than assumed.

**Domain separation.** Every digest is computed over `purpose + ":" + value`, with `purpose` from a closed set. Without it, a number typed into the national-identity field would produce the same digest as the same number typed into the phone field, and the system would merge two people — the clinical safety event §8.2 names.

**Authenticated encryption.** Fernet (AES-128-CBC with an HMAC-SHA256 tag), so a tampered column fails to decrypt rather than returning different plaintext. That matters for a telephone number a result message is about to be sent to: silently delivering a worker's result to a different handset is a disclosure, not a glitch.

### Keys

| Variable | Holds | Generate |
|---|---|---|
| `IDENTITY_HMAC_KEY` | The HMAC key for every lookup digest | `python -c "import base64,os; print(base64.urlsafe_b64encode(os.urandom(32)).decode())"` |
| `CONTACT_ENCRYPTION_KEY` | The Fernet key for every recoverable value | `python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"` |
| `SECRET_KEY` | The HMAC key that signs auth tokens (HS256). **At least 32 bytes** | `python -c "import secrets; print(secrets.token_urlsafe(48))"` |

Set on the hosting platform, never in the repository. **`.env.example` names both variables and carries no values**, and that is a deliberate reversal: it first shipped with working development keys so a fresh checkout would run, gitleaks flagged both, and the gate was right — a working key in a public example file is indistinguishable from a real one, to the scanner and to a reader. Allowlisting that file would have been the worst exception in the repository, because it is exactly where a real secret gets pasted by accident. A checkout without keys gets a clean `503` from `/api/v2/persons/*` naming the missing variable; every v1 route is unaffected. Two tests keep it that way, one of them asserting that the suite derives its own keys from readable ASCII rather than committing a high-entropy literal anywhere.

**The token library is PyJWT, since 31 December 2026, and the algorithm is pinned.** `python-jose[cryptography]` signed and verified every token until then. It was replaced because it carried **PYSEC-2026-4298 / GHSA-3qf3-8w2g-rqmx, rated critical, with no fixed version**: python-jose through 3.5.0 accepts DER-encoded public keys as HMAC secrets, so a holder of the service public key can forge HS256 tokens that verify — *when the caller does not restrict algorithms*. `ci.yml` suppressed that advisory, and its stated reason was correct, because `routers/auth.py` passes `algorithms=["HS256"]`. **A security property that rests on one keyword argument nobody may ever delete is not a property, it is a convention**, so the dependency went instead. `ecdsa` and its own unfixed Minerva advisory left with it, and `pip-audit` now suppresses nothing at all. Tests assert the property rather than the package: a token carrying `alg: none`, or signed under any algorithm but HS256, is refused, and every failure returns one identical `401`.

**`SECRET_KEY` shorter than 32 bytes has been silent until now.** PyJWT warns `InsecureKeyLengthWarning` below the length RFC 7518 §3.2 requires; python-jose said nothing. **This needs checking on the Render service** — it is not visible from the repository, and a short signing key is a weak one whatever library reports it.

**There is deliberately no fallback.** A missing key raises, and the HTTP layer turns that into a retryable `503` rather than saving an unprotected record. `routers/auth.py:29` falls back to `"dev-secret"` when `SECRET_KEY` is unset; that pattern is **not** copied here, because a production instance quietly hashing national identity numbers under a guessable default produces a column that looks protected, is not, and cannot be fixed afterwards — the plaintext is gone.

### Rotation — Planned, and required before the first real record

**Changing either key orphans existing data.** Every hash stops matching and every encrypted value stops decrypting. There is no partial failure: the register simply stops recognising anybody.

Rotation is therefore a migration, not an edit, and the procedure below must be written as a runnable script and tested on staging before any real record exists. Until that script exists, **a key exposure is an incident with no clean recovery**, which is the honest statement of where this stands.

1. Set the new key alongside the old one (`IDENTITY_HMAC_KEY_NEXT`, `CONTACT_ENCRYPTION_KEY_NEXT`).
2. Decrypt with the old key and re-encrypt with the new one, row by row, in a transaction per batch; recompute every digest with the new HMAC key in the same batch. Hashes and ciphertext must move together or a row becomes unfindable.
3. Verify a sample end to end — a participant code lookup, a USSD caller-number lookup, and one outbound message to a test handset.
4. Promote the new keys and remove the old ones. Record the rotation, its reason and its date.

Steps 2 and 3 need the whole table, so plan it for a quiet window and expect the API to be read-only while it runs.

**One column cannot be rotated at all, and step 2 above quietly assumes otherwise.** `persons.national_id_hash` has **no encrypted twin** — §16.2 says to store the national identity number only as a hash, so there is no plaintext anywhere to recompute a new digest from. Step 2 says "recompute every digest with the new HMAC key"; for this one column that is *impossible*. Rotating `IDENTITY_HMAC_KEY` therefore **permanently destroys national-identity matching** for every person already on file, and the only recovery is to re-collect the number from each one. The rotation script must say so before it runs and must not pretend the column moved with the others. This is a consequence of a decision taken deliberately, not a bug to fix — but it was unwritten, and a procedure that cannot do what it says is worse than one that admits a gap.

**`login_email` is the one purpose rotation does not touch.** It keys an in-memory rate-limit bucket, nothing is stored under it, and the buckets reset on restart in any case. A rotation re-keys every live bucket, so an account part way through a lockout gets a fresh one and the lockout is lost — **it fails open for at most one `LOGIN_LOCKOUT_SECONDS` window**, which is the same exposure a deploy or a free-tier sleep already causes several times a day. No rotation step is needed for it, and that is worth stating so nobody adds one.

**What rotation now breaks that it did not before:** sign-in. Since 30 December `POST /api/auth/login` requires `IDENTITY_HMAC_KEY`, so the window in step 1 where the old key is removed before the new one is promoted now takes the dashboard down as well as the register. Promote before removing, and check `identity_keys` on `GET /api/health` afterwards.

## Phone-number storage — documented tradeoff, expiring

`miners.phone` is stored in plaintext because it is the operational identity for SMS delivery, USSD caller lookup and `GET /api/workers/{phone}`, and a one-way hash breaks all three. This was an acceptable prototype tradeoff and **ceases to be acceptable the moment real patient data exists**.

**The replacement is built** — `contacts`, hashed and encrypted, separated from clinical content (see the section above, and `ARCHITECTURE.md` decisions 1 and 2) — **and the v1 column is still there and still in use.** `routers/ussd.py`, `GET /api/workers/{phone}` and the mobile application's `resolveMinerId()` all still read it, and `miners` is dropped by migration `0009` once the v1 adapter is deleted (`docs/IMPLEMENTATION_PLAN.md` §4). Until then both forms exist, which is the transition working as designed and not a reason to relax the expiry: **no real record before `miners` is gone.**
