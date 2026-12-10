# SILICA-ASM v1 — review notes for the Clinical Lead

**Status: `draft`. It classifies nobody.** `instrument_store.active_version()`
selects only `status: approved`, so this file and the instrument beside it can
be loaded, read and reviewed without changing what any miner is told. Making
it live is one word plus your name in `approved_by`, on a pull request.

Transcribed 10 December 2026 from a prose specification supplied by the team
leader. **Nothing clinical was added.** No scores were invented, no citations
were guessed, no patient-facing wording was written, and the internal
conflicts in the source are marked rather than resolved.

---

## 1. Read this first: approving this lowers four tiers

Run against the real rules engine, side by side with the rules running in
production today:

| Answer | Today | This draft | |
|---|---|---|---|
| Exertional dyspnoea / severe breathlessness | **Level 4** — 48 h urgent | **Level 3** — 14 d | ⚠️ **downgrade** |
| Chest pain or tightness | **Level 4** — 48 h urgent | **Level 3** — 14 d | ⚠️ **downgrade** |
| Current TB treatment | **Level 4** — 48 h urgent | **Level 3** — 14 d | ⚠️ **downgrade** |
| Prior lung diagnosis | **Level 4** — 48 h urgent | **Level 3** — 14 d | ⚠️ **downgrade** |
| Haemoptysis (coughing blood) | **nothing at all** | **Level 4** — 24 h | ✅ real gap closed |
| Night sweats / fever / weight loss | partial (weight loss only, scored) | **Level 4** — 24 h | ✅ improvement |
| A red-flag question left unanswered | read as a negative | **Level 3** | ✅ improvement |
| Over a year's exposure with no PPE | Level 2 | Level 2 | unchanged |
| Persistent cough over three weeks | varies by channel | Level 3 | now consistent |

The four downgrades may be clinically right. Today's thresholds are an
unsigned Healthathon draft with no citations, and a 48-hour window for a
prior lung diagnosis is arguably over-escalation. **But it is a downgrade of
an urgent referral, and it is yours to take knowingly rather than mine to
ship quietly.** Operationally: a miner who cannot get dressed without
stopping for breath currently gets a 48-hour deadline with active tracking;
under this draft he gets fourteen days.

The gain is real too. **Coughing up blood currently scores nothing** — the
instrument running today has no haemoptysis question at all. That is a
worse gap than any of the four downgrades.

---

## 2. A hole in the specification, found by running it

Transcribed literally, the supplied Tier 1 profile excludes anyone with a red
flag ("negative for Q1–Q7, Q9, Q10") — but the Tier 2 and Tier 3 profiles do
not list the red-flag questions either. So a miner whose **only** finding was
haemoptysis matched no tier rule at all, and the engine refused to produce a
result:

```
InstrumentError: no tier rule matched for condition 'silicosis' (score 0).
Every condition needs a reachable baseline rule.
```

Not a wrong tier — **no tier**. That is correct engine behaviour, and a real
gap in the specification, because Tier 4 is applied by a safety rule that
*raises* a tier and therefore needs a base tier to raise from.

Resolved the only safe way: **Tier 1 is now the unconditional baseline** and
every finding raises from it. A miner with only haemoptysis is Level 4, which
is plainly what was intended. Confirm that structure is what you want, rather
than a fourth tier rule naming the red flags explicitly.

---

## 2b. A scoreless instrument turns off longitudinal deterioration

Found after transcribing, by running the engine. `rules_engine._deterioration`
detects worsening as **a move to a higher-scoring answer** on a question
flagged `tracked_for_trajectory`:

```python
scores = question.get("scores") or []
if not scores:
    continue
```

The supplied specification is purely yes/no with no scores, so there is
nothing to compare and **nothing can ever be detected as worsening.** A miner
who had no cough at his last screening and a persistent cough at this one
still moves to Level 3 — the tier rules see the new answer — but the
trajectory flag stays false and the one-level escalation never fires. The
fixture `trajectory_cannot_fire` pins exactly that case.

This matters more than it sounds. `docs/VALIDATION.md` is explicit that a
ten-question instrument cannot outperform CAPTURE's 48.2% sensitivity, and
that **repeat screening compared against the same worker is the compensating
mechanism** — *"The longitudinal module is a core part of the clinical
rationale, not a feature."* Module 2 of the system's four is inert under this
design.

Two ways out, both yours: give the options scores so trajectory can be
computed, or grade the symptom questions (which conflict #1 needs anyway) so
that a move from "none" to "severe" is a move to a higher-scoring answer.

---

## 3. Four internal conflicts, marked not resolved

| # | Conflict | Why I did not resolve it |
|---|---|---|
| 1 | **Q10 is in both Tier 2 and Tier 4.** Tier 2 calls it "minor fatigue"; Tier 4 calls it "severe progressive physical decline". It is one yes/no question. | With no graded options, one answer places a miner in two tiers. Resolved toward Tier 4 because that is the safe direction — almost certainly not what you meant. Needs graded options, or removal from one tier. |
| 2 | **Tier 2's "(Q3 or Q10 = Yes)" is glossed as "an occasional cough or minor fatigue"** — but Q3 is sputum production, not cough. | Transcribed by question number, which is what the logic states. Confirm which was meant. |
| 3 | **Tier 1 says "negative for Q1–Q7"**, but Q1 is exposure duration and has no negative; the same profile separately states a short exposure history. | Read as "no symptom question positive", the only coherent reading. |
| 4 | **Q9 bundles current TB treatment with completed treatment and with other chronic lung disease.** | Today's rules treat *current* treatment as a hard Level 4 and completed treatment as a lesser finding. That distinction is not expressible as written, and losing it is the largest single part of the downgrade in §1. |

---

## 4. What is still yours, and is not in the file

`docs/CLINICAL.md`'s "Deliverable required from the Clinical Lead", checked
against what was supplied:

| Required | Supplied? |
|---|---|
| Internal code, clinical label, response options per question | ✅ transcribed |
| **A citation for every question and every threshold** | ❌ **none.** Every `citation:` field reads `TODO-CLINICAL` |
| Patient-facing wording in **English** | ⚠️ supplied as prose (§6 below), not authored against the character budget |
| Patient-facing wording in **Shona** | ❌ none |
| Patient-facing wording in **Ndebele** | ❌ none |
| Tier cascade in unambiguous logic | ⚠️ supplied, with the four conflicts above |
| Red-flag override list as an explicit set | ✅ transcribed as three safety rules |
| Re-screen interval per tier | ✅ annual / 3 months |
| **Referral window for Tier 3** | ❌ **not supplied.** The 336 hours in the file is carried over from today's rules, and is the one number taken from outside your specification |
| Handling of unknown and refused answers | ❌ not supplied; §12.2 item 10's escalation rule added as engineering, tier to confirm |
| **A statement of what the instrument does not detect** | ❌ none. The three `limitations` entries are structural facts about the draft, not that statement |

Two further decisions that are yours, both flagged in the file:

- **One condition or two.** The specification screens for silicosis and
  co-screens for tuberculosis (Q6 is labelled "TB Co-Screen"; Tier 4's
  interpretation names active TB) but states a single tier ladder. §5.1
  requires one result row per condition assessed. Left as one condition.
- **Whether Q4 should be the Modified Medical Research Council dyspnoea
  scale.** `docs/VALIDATION.md` instructs that questions come from validated
  instruments rather than being invented. A graded dyspnoea question would
  also restore the severity distinction whose loss causes one of the four
  downgrades.

---

## 5. Two things from the supplied text that cannot ship, and are not in the file

- **`*365#`.** No USSD shortcode has been allocated. `docs/CHANNELS.md`: *"No
  shortcode is printed in any material until one is allocated."* Printing a
  number that does not route is worse than printing none.
- **"Kwekwe General Hospital", hardcoded as the destination.** Facility
  matching has been dynamic since August (`services/facility_matching.py`
  replaced exactly this hardcoded literal), and `docs/SECURITY.md` requires
  minimal clinical detail in message text — a referral SMS names a facility
  from the match, and does not name a suspected disease on a handset that may
  be shared.

Neither is a clinical question; both are recorded here so nothing is lost.

---

## 6. The supplied English wording, for you to author against

Not placed in the instrument: the format carries `label_message_code`, and
the words live in the content store in three languages, pass the GSM 03.38
check and the 182-septet USSD page budget, and need your approval (item
1.6b). Several of these are too long for a USSD page as written — the Shona
is usually longer than the English — so they need rewriting for the channel
rather than truncating at runtime.

| Code | Supplied English |
|---|---|
| `DUST_EXPOSURE_MONTHS` | How many years or months have you been actively working in underground mining, rock-face drilling, or operating surface rock-crushing/hammer mills? |
| `PERSISTENT_COUGH` | Do you currently have a chronic cough that has lasted for longer than three consecutive weeks? |
| `SPUTUM_PRODUCTION` | Is your cough productive, regularly bringing up phlegm, mucus, or discoloured sputum? |
| `EXERTIONAL_DYSPNOEA` | Do you experience unusual or worsening shortness of breath when walking on level ground, climbing inclines, or navigating mine shafts? |
| `CHEST_PAIN_TIGHTNESS` | Do you feel a tight, heavy, or sharp pain in your chest when taking a deep breath or performing physical labour? |
| `CONSTITUTIONAL_SYMPTOMS` | Have you experienced unexplained weight loss, drenching night sweats, or persistent low-grade fevers over recent weeks? |
| `HAEMOPTYSIS` | Have you ever coughed up blood-stained sputum or frank blood? |
| `PPE_COMPLIANCE` | Do you consistently wear an appropriate N95 or particulate respirator mask during high-dust activities like dry drilling or ore crushing? |
| `PAST_PULMONARY_HISTORY` | Have you ever been formally diagnosed with or treated for pulmonary tuberculosis or other chronic lung conditions? |
| `PROGRESSIVE_FATIGUE` | Have you noticed a rapid, unexplained decline in your physical stamina or overall work capacity over the past six months? |

---

## 7. What approving this would set in motion

Once `status: approved` with your name and date:

1. `scripts/gen_instrument_migration.py` writes the data migration; the
   instrument becomes selectable and `POST /api/v2/screenings` classifies
   against it with full provenance on every result row.
2. **It still does not reach a miner.** The v1 routes the clients actually
   call classify against the hardcoded `questions.py` set until the adapter
   (item 1.11) moves them onto the versioned instrument, and no patient-facing
   string ships until 1.6b.
3. The question codes change, so longitudinal comparison against existing
   demonstration records does not carry over — `deterioration.py` compares by
   question code and the old codes do not appear here. That only affects demo
   data, which is the entire point of doing this before the first real record.
4. It becomes quotable in the ethics submission, which is what the pilot is
   waiting on.

**Fixtures are still needed.** `clinical/<CODE>-v1.fixtures.yaml` is the
regression harness: a set of answer combinations with their expected tier, so
that a later edit cannot silently change what a past answer produces. I have
not written them, because a fixture asserting a tier is a clinical assertion.
Six to ten cases, one per tier plus each red flag, is enough.

---

## 8. Fixtures worksheet — for you to correct and sign

**There is deliberately no `.fixtures.yaml` file in this repository.**
`backend/scripts/validate_fixtures.py` scans `clinical/` recursively and
refuses any fixtures file without `approved_by` and `approved_at`, because
*"an expected tier is a clinical assertion."* That gate is right, and I am not
the person who can satisfy it, so the profiles live here as a worksheet
instead of as a file pretending to be approved.

The equivalent assertions **are** under test — `backend/tests/
test_silica_asm_draft.py` checks that the transcription produces what the
supplied specification says, which is a transcription claim rather than a
clinical one. That is the honest split: I can assert "this file says what
that document said"; only you can assert "this answer profile must come out
Level 3".

Every expectation below was derived by hand from the four supplied tier
profiles **before** the engine was run, then checked against it. Correct what
is wrong — in particular the three `*_level_3` profiles, which are the
downgrades in §1, and `trajectory_cannot_fire`, which is §2b.

**To sign:** correct the expectations, add `approved_by` and `approved_at`,
save as `clinical/instruments/SILICA-ASM-v1.fixtures.yaml`, and move the
instrument alongside it with `status: approved`. All four gates then apply in
full, which is exactly what you want them to do.

```yaml
instrument: SILICA-ASM
version: 1
status: draft
notes: >-
  Covers all four tiers, each of the three supplied red flags, the unknown
  escalation, a partially answered session, and the trajectory consequence of
  an unscored instrument. The baseline answer set is every symptom negative
  with under a year of exposure; each profile changes only what it names.

profiles:

  # ── Tier 1: the baseline ────────────────────────────────────────────────
  - name: Nothing reported, under a year of exposure, PPE worn
    answers:
      DUST_EXPOSURE_MONTHS: under_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "no"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "no"
      PPE_COMPLIANCE: "yes"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: GREEN
      tiers: { silicosis: GREEN }
      overrides: []
      deterioration_changed: false

  # ── Tier 1 boundary: long exposure is not enough on its own ─────────────
  # The supplied Tier 2 profile requires long exposure AND poor compliance.
  - name: Over a year of exposure but PPE consistently worn
    answers:
      DUST_EXPOSURE_MONTHS: over_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "no"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "no"
      PPE_COMPLIANCE: "yes"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: GREEN
      tiers: { silicosis: GREEN }
      overrides: []

  # ── Tier 2: unprotected cumulative exposure ─────────────────────────────
  - name: Over a year of exposure with no respirator use
    answers:
      DUST_EXPOSURE_MONTHS: over_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "no"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "no"
      PPE_COMPLIANCE: "no"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: YELLOW
      tiers: { silicosis: YELLOW }
      overrides: []

  # ── Tier 2: a mild isolated symptom ─────────────────────────────────────
  # TODO-CLINICAL: the supplied Tier 2 text names Q3 and glosses it as "an
  # occasional cough", but Q3 is sputum production. Transcribed by number.
  - name: Productive cough only, short exposure
    answers:
      DUST_EXPOSURE_MONTHS: under_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "yes"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "no"
      PPE_COMPLIANCE: "yes"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: YELLOW
      tiers: { silicosis: YELLOW }
      overrides: []

  # ── Tier 3: a core chronic symptom ──────────────────────────────────────
  - name: Persistent cough over three weeks
    answers:
      DUST_EXPOSURE_MONTHS: under_12
      PERSISTENT_COUGH: "yes"
      SPUTUM_PRODUCTION: "no"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "no"
      PPE_COMPLIANCE: "yes"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: ORANGE
      tiers: { silicosis: ORANGE }
      overrides: []

  # ── Tier 3, and a DOWNGRADE from the live rules ─────────────────────────
  # Severe breathlessness is a hard Level 4 with a 48-hour window today.
  - name: dyspnoea_level_3 — exertional breathlessness only (Level 4 today)
    answers:
      DUST_EXPOSURE_MONTHS: under_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "no"
      EXERTIONAL_DYSPNOEA: "yes"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "no"
      PPE_COMPLIANCE: "yes"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: ORANGE
      tiers: { silicosis: ORANGE }
      overrides: []

  - name: chest_pain_level_3 — chest pain only (Level 4 today)
    answers:
      DUST_EXPOSURE_MONTHS: under_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "no"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "yes"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "no"
      PPE_COMPLIANCE: "yes"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: ORANGE
      tiers: { silicosis: ORANGE }
      overrides: []

  - name: past_pulmonary_level_3 — prior TB or lung disease (Level 4 today)
    answers:
      DUST_EXPOSURE_MONTHS: under_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "no"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "no"
      PPE_COMPLIANCE: "yes"
      PAST_PULMONARY_HISTORY: "yes"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: ORANGE
      tiers: { silicosis: ORANGE }
      overrides: []

  # ── Tier 4: haemoptysis, a gap the live rules do not cover at all ───────
  - name: Haemoptysis — scores nothing under the live instrument
    answers:
      DUST_EXPOSURE_MONTHS: under_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "no"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "yes"
      PPE_COMPLIANCE: "yes"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: RED
      tiers: { silicosis: RED }
      # The tier before any safety rule ran. Asserting both is what
      # distinguishes "the red flag fired" from "it was already Level 4".
      scored_tiers: { silicosis: GREEN }
      overrides: [haemoptysis_red]

  # ── Tier 4: the tuberculosis co-screen ──────────────────────────────────
  - name: Constitutional symptoms suggesting active tuberculosis
    answers:
      DUST_EXPOSURE_MONTHS: under_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "no"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "yes"
      HAEMOPTYSIS: "no"
      PPE_COMPLIANCE: "yes"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: RED
      tiers: { silicosis: RED }
      scored_tiers: { silicosis: GREEN }
      overrides: [constitutional_tb_red]

  # ── Tier 4, and THE CONFLICT ────────────────────────────────────────────
  # TODO-CLINICAL: the supplied Tier 2 profile uses this same question for
  # "minor fatigue" and the supplied Tier 4 profile for "severe progressive
  # physical decline". One yes/no cannot tell those apart, so this profile
  # pins the safe resolution — Level 4 — which is probably not what was
  # meant. Needs graded options, or removal from one of the two tiers.
  - name: Progressive fatigue only — resolved toward Level 4, unresolved in the source
    answers:
      DUST_EXPOSURE_MONTHS: under_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "no"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "no"
      PPE_COMPLIANCE: "yes"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "yes"
    expect:
      primary_tier: RED
      tiers: { silicosis: RED }
      overrides: [progressive_decline_red]

  # ── a red flag outranks a symptom, and is applied last ──────────────────
  - name: Persistent cough and haemoptysis — the override wins
    answers:
      DUST_EXPOSURE_MONTHS: over_12
      PERSISTENT_COUGH: "yes"
      SPUTUM_PRODUCTION: "yes"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "yes"
      PPE_COMPLIANCE: "no"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: RED
      tiers: { silicosis: RED }
      scored_tiers: { silicosis: ORANGE }
      overrides: [haemoptysis_red]

  # ── an unanswered red flag must not read as a negative (§12.2 item 10) ──
  # Not supplied; added as an engineering rule, with the tier to confirm.
  - name: Haemoptysis left unanswered — escalated rather than treated as absent
    answers:
      DUST_EXPOSURE_MONTHS: under_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "no"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: unknown
      PPE_COMPLIANCE: "yes"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: ORANGE
      tiers: { silicosis: ORANGE }
      scored_tiers: { silicosis: GREEN }
      overrides: [unknown_red_flag_escalates]

  # ── a partially answered instrument produces no tier at all (§13.1) ─────
  - name: Three questions unanswered — no tier, not a provisional one
    answers:
      DUST_EXPOSURE_MONTHS: under_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "no"
    expect:
      incomplete: true

  # ── the trajectory consequence of an unscored instrument ────────────────
  # TODO-CLINICAL. The engine detects worsening as a move to a higher-SCORING
  # answer on a tracked question. This specification has no scores, so
  # nothing can ever be detected as worsening — the miner below went from no
  # cough to a persistent cough between screenings and the trajectory flag
  # stays false. His tier still rises, because the tier rules see the new
  # answer; what is lost is the escalation that `docs/VALIDATION.md` calls
  # the compensating mechanism for a symptom questionnaire's limited
  # sensitivity. Module 2 of four is inert until the questions carry scores.
  - name: trajectory_cannot_fire — worsened between screenings, no trajectory detected
    answers:
      DUST_EXPOSURE_MONTHS: over_12
      PERSISTENT_COUGH: "yes"
      SPUTUM_PRODUCTION: "yes"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "no"
      PPE_COMPLIANCE: "no"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    previous_answers:
      DUST_EXPOSURE_MONTHS: over_12
      PERSISTENT_COUGH: "no"
      SPUTUM_PRODUCTION: "no"
      EXERTIONAL_DYSPNOEA: "no"
      CHEST_PAIN_TIGHTNESS: "no"
      CONSTITUTIONAL_SYMPTOMS: "no"
      HAEMOPTYSIS: "no"
      PPE_COMPLIANCE: "no"
      PAST_PULMONARY_HISTORY: "no"
      PROGRESSIVE_FATIGUE: "no"
    expect:
      primary_tier: ORANGE
      tiers: { silicosis: ORANGE }
      overrides: []
      deterioration_changed: false
```
