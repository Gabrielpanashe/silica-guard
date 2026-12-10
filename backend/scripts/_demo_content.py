"""English demonstration wording for SILICA-ASM v1.1. LOCAL DATABASE ONLY.

**This is not clinical content and it must never reach a worker.** Every row
it writes carries `approved_by = "LOCAL DEMO FIXTURE"`, which is both a label
a human reads and the thing `tests/test_demo_content_is_local_only.py` fails
on if it is ever found in a database that is not on localhost.

Why it exists. The v2 pipeline cannot screen anybody without recorded
consent, `consent.record()` refuses a consent text that is not approved, and
`content_store.render()` serves approved messages only. All three refusals are
correct and **none of them is modified or bypassed here.** What the
demonstration needs is wording that satisfies them honestly on a laptop, so
this file supplies it and says loudly what it is.

Three rules it follows, and one it cannot:

  **Inserted directly, never through `content_store.load()` and never in a
  migration.** The loader is the reviewed path and it requires a real
  approver; a migration would carry this into every environment including
  production. Direct inserts in a guarded local-only script are the narrow
  way to get fixture content into one database and no other.

  **Authored at the USSD budget**, 182 septets, because `(code, version)` is
  unique so each code is authored once and has to fit the tightest channel it
  will ever appear on. The app's budget is 480, so USSD-sized text is safe
  everywhere. Every string is checked against GSM 03.38 before insertion and
  the script refuses rather than truncating.

  **Shona and Ndebele are the English, prefixed "DEMONSTRATION ONLY".** Not a
  translation. Master Reference §8.4 requires local-language strings to be
  AUTHORED by a first-language health communicator and forbids machine
  translation, so inventing plausible Shona here would be the single worst
  thing this file could contain -- indistinguishable from reviewed Shona a
  month later. The prefix makes it unmistakable, and the prefix is in the
  language field so it shows up wherever the string does.

  **What it cannot do is be good clinical wording.** It is short, plain and
  structurally correct. The real strings are the Clinical Lead's deliverable
  (item 1.6b) and a first-language health communicator's, and nothing here
  shortens that work by a day.
"""

from __future__ import annotations

from datetime import datetime

#: Written into `approved_by` on every row. The test keys on this exact value.
FIXTURE_MARKER = "LOCAL DEMO FIXTURE"

#: Prefix for the Shona and Ndebele fields. Deliberately in the text itself.
NOT_AUTHORED_PREFIX = "DEMONSTRATION ONLY: "

LANGUAGES = ("en", "sn", "nd")


# ─────────────────────────────────────────────────────── blocks and questions
#
# code -> (channel, purpose, english)
#
# Kept short on purpose: a USSD page has to hold the question AND its options
# AND the navigation hint inside 182 septets, so a long question is a page
# that cannot be rendered rather than a page that scrolls.

QUESTIONS: dict[str, tuple[str, str, str]] = {
    "silica.block.exposure.title":  ("ussd", "Block title", "Your work and dust"),
    "silica.block.symptoms.title":  ("ussd", "Block title", "How you feel"),
    "silica.block.redflags.title":  ("ussd", "Block title", "Urgent questions"),
    "silica.block.history.title":   ("ussd", "Block title", "Past illness"),

    "silica.q.exposure_duration": ("ussd", "Q1 exposure duration",
        "How long have you worked in mining, drilling or crushing?"),
    "silica.q.exposure_duration.under_1y": ("ussd", "Q1 option", "Less than 1 year"),
    "silica.q.exposure_duration.1_to_5y":  ("ussd", "Q1 option", "1 to 5 years"),
    "silica.q.exposure_duration.6_to_10y": ("ussd", "Q1 option", "6 to 10 years"),
    "silica.q.exposure_duration.over_10y": ("ussd", "Q1 option", "More than 10 years"),
    "silica.q.exposure_duration.unknown":  ("ussd", "Q1 option", "Not sure"),

    "silica.q.cough": ("ussd", "Q2 cough",
        "Do you have a cough? If yes, how long have you had it?"),
    "silica.q.cough.none":       ("ussd", "Q2 option", "No cough"),
    "silica.q.cough.under_3w":   ("ussd", "Q2 option", "Less than 3 weeks"),
    "silica.q.cough.3w_or_more": ("ussd", "Q2 option", "3 weeks or more"),
    "silica.q.cough.unknown":    ("ussd", "Q2 option", "Not sure"),

    "silica.q.sputum": ("ussd", "Q3 sputum",
        "When you cough, does anything come up?"),
    "silica.q.sputum.none":        ("ussd", "Q3 option", "Nothing comes up"),
    "silica.q.sputum.clear":       ("ussd", "Q3 option", "Clear or white"),
    "silica.q.sputum.discoloured": ("ussd", "Q3 option", "Yellow, green or brown"),
    "silica.q.sputum.unknown":     ("ussd", "Q3 option", "Not sure"),

    "silica.q.breathlessness": ("ussd", "Q4 breathlessness, mMRC",
        "When does your breathing trouble you most?"),
    "silica.q.breathlessness.none":               ("ussd", "Q4 option", "Breathing is fine"),
    "silica.q.breathlessness.hurrying_or_uphill": ("ussd", "Q4 option", "When hurrying or going uphill"),
    "silica.q.breathlessness.flat_own_pace":      ("ussd", "Q4 option", "Walking slowly on flat ground"),
    "silica.q.breathlessness.rest_or_dressing":   ("ussd", "Q4 option", "Resting or getting dressed"),
    "silica.q.breathlessness.unknown":            ("ussd", "Q4 option", "Not sure"),

    "silica.q.chest_pain": ("ussd", "Q5 chest pain",
        "Do you have chest pain or tightness? How bad is it?"),
    "silica.q.chest_pain.none":     ("ussd", "Q5 option", "No chest pain"),
    "silica.q.chest_pain.mild":     ("ussd", "Q5 option", "Mild"),
    "silica.q.chest_pain.moderate": ("ussd", "Q5 option", "Moderate"),
    "silica.q.chest_pain.severe":   ("ussd", "Q5 option", "Severe"),
    "silica.q.chest_pain.unknown":  ("ussd", "Q5 option", "Not sure"),

    "silica.q.constitutional": ("ussd", "Q6 constitutional, TB co-screen",
        "In recent weeks, have you lost weight, had night sweats or fever?"),
    "silica.q.constitutional.no":      ("ussd", "Q6 option", "No"),
    "silica.q.constitutional.yes":     ("ussd", "Q6 option", "Yes"),
    "silica.q.constitutional.unknown": ("ussd", "Q6 option", "Not sure"),

    "silica.q.haemoptysis": ("ussd", "Q7 haemoptysis",
        "Have you ever coughed up blood?"),
    "silica.q.haemoptysis.never":   ("ussd", "Q7 option", "Never"),
    "silica.q.haemoptysis.past":    ("ussd", "Q7 option", "Yes, in the past"),
    "silica.q.haemoptysis.now":     ("ussd", "Q7 option", "Yes, now"),
    "silica.q.haemoptysis.unknown": ("ussd", "Q7 option", "Not sure"),

    "silica.q.ppe": ("ussd", "Q8 respirator use",
        "Do you wear a dust mask or respirator when working?"),
    "silica.q.ppe.always":    ("ussd", "Q8 option", "Always"),
    "silica.q.ppe.sometimes": ("ussd", "Q8 option", "Sometimes"),
    "silica.q.ppe.never":     ("ussd", "Q8 option", "Never"),
    "silica.q.ppe.unknown":   ("ussd", "Q8 option", "Not sure"),

    "silica.q.past_lung_history": ("ussd", "Q9 past pulmonary history",
        "Have you been treated for TB or another chest illness?"),
    "silica.q.past_lung_history.none":          ("ussd", "Q9 option", "No"),
    "silica.q.past_lung_history.tb_treated":    ("ussd", "Q9 option", "TB, treatment finished"),
    "silica.q.past_lung_history.tb_current":    ("ussd", "Q9 option", "TB, on treatment now"),
    "silica.q.past_lung_history.other_chronic": ("ussd", "Q9 option", "Another chest illness"),
    "silica.q.past_lung_history.unknown":       ("ussd", "Q9 option", "Not sure"),

    "silica.q.fatigue": ("ussd", "Q10 fatigue",
        "In the last 6 months, has your strength for work dropped?"),
    "silica.q.fatigue.none":    ("ussd", "Q10 option", "No change"),
    "silica.q.fatigue.mild":    ("ussd", "Q10 option", "A little"),
    "silica.q.fatigue.marked":  ("ussd", "Q10 option", "A lot"),
    "silica.q.fatigue.unknown": ("ussd", "Q10 option", "Not sure"),
}


# ───────────────────────────────────────────────────────────── consent
#
# One screen, spoken register, read before a keypress. Short because a USSD
# page is 182 septets and a consent statement nobody finishes reading is not
# consent.

CONSENT_CODE = "demo.consent.core"

#: The first USSD screen: the card code, or 0 for a worker without one.
#: §8.2 -- the telephone number is never the identity key, so the code is
#: asked for rather than inferred.
USSD: dict[str, tuple[str, str, str]] = {
    "demo.ussd.code_prompt": ("ussd", "First USSD screen, participant code",
        "SilicaGuard chest check. Enter the code on your card, or press 0 if "
        "you do not have one."),
}


CONSENT: dict[str, tuple[str, str, str]] = {
    CONSENT_CODE: ("ussd", "Core consent statement, read before the keypress",
        "This check asks about your work and your chest. It does not give a "
        "diagnosis. Your answers are kept to follow up your care. Press 1 to "
        "agree, 2 to stop."),
}


# ─────────────────────────────────────────────── results and referrals
#
# Level names, never colours: colour carries no meaning in plain text (§2.6),
# and these are the stems the master document specifies.
#
# No disease is named. `docs/SECURITY.md`: a message says a result needs
# attention and directs to a facility; it does not name a suspected illness on
# a handset that may be shared.

MESSAGES: dict[str, tuple[str, str, str, tuple[str, ...]]] = {
    "demo.result.level1.sms": ("sms", "Level 1 result",
        "Level 1. Your answers show no chest problems now. Keep wearing your "
        "dust mask and use water when drilling. Next check in 12 months.", ()),
    "demo.result.level2.sms": ("sms", "Level 2 result",
        "Level 2. Your dust exposure puts you at risk. Wear your dust mask "
        "every time you work. Please come for another check in 3 months.", ()),
    "demo.result.level3.sms": ("sms", "Level 3 result and referral",
        "Level 3. Please go to {facility} within 14 days for a chest check. "
        "Show code {code} at the desk. Bring this message.", ("facility", "code")),
    "demo.result.level4.sms": ("sms", "Level 4 urgent result and referral",
        "Level 4. Please go to {facility} within 2 days. Show code {code} at "
        "the desk. This is urgent. Bring this message.", ("facility", "code")),

    "demo.referral.reminder.sms": ("sms", "Referral reminder",
        "Reminder: please go to {facility} with code {code} before {deadline}. "
        "If you have already been, no action is needed.", ("facility", "code", "deadline")),

    "demo.referral.facility.email": ("clinician", "Facility referral alert",
        "SilicaGuard referral {code}. A worker screened at {site} has been "
        "referred to you at Level {level} and should attend by {deadline}. "
        "Reasons recorded: {reasons}. Enter code {code} on the SilicaGuard "
        "lookup page when the worker attends, so the referral closes. This is "
        "a screening result and not a diagnosis.",
        ("code", "site", "level", "deadline", "reasons")),
}


def all_records() -> dict[str, tuple]:
    """Everything this fixture writes, keyed by message code."""
    out: dict[str, tuple] = {}
    for code, (channel, purpose, english) in {**QUESTIONS, **USSD, **CONSENT}.items():
        out[code] = (channel, purpose, english, ())
    out.update(MESSAGES)
    return out


def check_all() -> list[str]:
    """GSM 03.38 and channel budget, for every language of every record.

    Run before anything is inserted. A string that does not fit is rewritten,
    never truncated at runtime -- `docs/CHANNELS.md`, and the reason the
    budget is checked at load time as well as in CI.
    """
    from services.content_format import CHANNEL_BUDGET, non_gsm7, septets

    problems: list[str] = []
    for code, (channel, _purpose, english, placeholders) in all_records().items():
        budget = CHANNEL_BUDGET[channel]
        for language in LANGUAGES:
            text = english if language == "en" else NOT_AUTHORED_PREFIX + english
            offenders = non_gsm7(text)
            if offenders:
                problems.append(f"{code} [{language}]: not GSM 03.38: {offenders[:3]}")
            cost = septets(text)
            if cost > budget:
                problems.append(
                    f"{code} [{language}]: {cost} septets over the {channel} "
                    f"budget of {budget}"
                )
        for name in placeholders:
            if "{" + name + "}" not in english:
                problems.append(f"{code}: declares {name!r} but does not use it")
    return problems


def insert(db, now: datetime) -> int:
    """Insert the fixture rows directly. Returns how many messages were added.

    Direct ORM inserts, deliberately: `content_store.load()` is the reviewed
    path and requires a real approver, and this content has none and must
    never pretend to. Idempotent on `(code, version)`.
    """
    from services.content_format import septets

    from db_models import Message, MessageText

    problems = check_all()
    if problems:
        raise SystemExit(
            "demonstration content failed its own checks; refusing to insert:\n  "
            + "\n  ".join(problems)
        )

    added = 0
    for code, (channel, purpose, english, placeholders) in all_records().items():
        if db.query(Message).filter_by(code=code, version=1).one_or_none():
            continue
        message = Message(
            code=code,
            version=1,
            channel=channel,
            status="approved",
            purpose=purpose,
            placeholders=",".join(placeholders) if placeholders else None,
            approved_by=FIXTURE_MARKER,
            approved_at=now,
            area="demo",
            notes=(
                "LOCAL DEMONSTRATION FIXTURE. Not clinical content, not "
                "approved by anybody, and never to be sent to a worker. "
                "Inserted only by scripts/seed_demo_local.py, which refuses "
                "any host but localhost."
            ),
        )
        db.add(message)
        db.flush()
        for language in LANGUAGES:
            text = english if language == "en" else NOT_AUTHORED_PREFIX + english
            db.add(MessageText(
                message_id=message.id,
                language=language,
                text_value=text,
                septets=septets(text),
            ))
        added += 1
    db.commit()
    return added
