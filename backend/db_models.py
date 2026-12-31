"""SQLAlchemy ORM models — the schema-preserving replacement for the raw SQL
that used to live in `database.SCHEMA` (see git history for that string if
you need to compare column-for-column). Table and column names are
unchanged from the pre-migration schema on purpose: this is a storage-layer
swap, not a data-shape redesign, so nothing about request/response shapes
in `models.py` or `docs/API_CONTRACT.md` needed to change alongside it.

One addition: `Referral.referral_code`, new as of 14 August 2026 (master
doc v6.0 Section 1.1 — the QR referral card was reframed into a plain
human-readable code). It rides along with this migration instead of a
second one later, since we're touching this file anyway.

Every column that had a `DEFAULT` in the old raw-SQL schema gets BOTH a
Python-side `default=` and a matching `server_default=` here, not just one:
`server_default` is what makes the legacy `get_connection()`/raw-SQL
callers still still in the codebase during this migration (see
`database.py`) behave identically to before — a plain `INSERT INTO ...`
that omits the column now needs the *database* to supply the default,
since it never goes through SQLAlchemy's insert construct at all. The
Python-side `default=` is for callers already converted to the ORM, so a
freshly-added object's attribute is populated immediately without an extra
round trip. Drop the `server_default` half only after every raw-SQL caller
is gone.

See `database.py` for the engine/session that binds these models to either
SQLite (local dev/tests) or PostgreSQL via Supabase (production).
"""

from datetime import datetime, timezone

from sqlalchemy import (
    CheckConstraint,
    Column,
    Date,
    DateTime,
    Float,
    ForeignKey,
    Index,
    Integer,
    String,
    Text,
    UniqueConstraint,
    text,
)
from sqlalchemy.orm import DeclarativeBase, relationship


class Base(DeclarativeBase):
    pass


def _utcnow() -> datetime:
    # Naive UTC on purpose, matching the project's existing convention
    # (CLAUDE.md: "All timestamps stored in UTC, ISO 8601") and sidestepping
    # the SQLite-vs-Postgres timezone-aware-datetime breakage the master doc
    # flags (Section 16.2): every timestamp column below is a plain
    # TIMESTAMP/DATETIME on both backends, never TIMESTAMPTZ, so comparisons
    # against `datetime.utcnow()` elsewhere in the codebase (e.g.
    # `services/referral_cascade.py`) keep working unchanged.
    return datetime.now(timezone.utc).replace(tzinfo=None)


_NOW = text("CURRENT_TIMESTAMP")  # portable across SQLite and Postgres


class Miner(Base):
    __tablename__ = "miners"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)
    phone = Column(String, unique=True, nullable=False)
    mine_site = Column(String)
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    screenings = relationship(
        "Screening", back_populates="miner", foreign_keys="Screening.miner_id"
    )
    referrals = relationship("Referral", back_populates="miner")


class Screening(Base):
    __tablename__ = "screenings"

    id = Column(Integer, primary_key=True, autoincrement=True)
    miner_id = Column(Integer, ForeignKey("miners.id"))
    previous_screening_id = Column(Integer, ForeignKey("screenings.id"))
    screened_by = Column(String)
    channel = Column(String)
    tier = Column(String)
    risk_confidence = Column(Float)
    advice_line = Column(Text)
    ai_explanation_shona = Column(Text)
    ai_explanation_english = Column(Text)
    ai_contributing_factors = Column(Text)
    provisional = Column(Integer, default=0, server_default=text("0"))
    fallback_used = Column(Integer, default=0, server_default=text("0"))
    synced = Column(Integer, default=1, server_default=text("1"))
    outreach_visit_id = Column(Integer, ForeignKey("outreach_visits.id"))
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    __table_args__ = (
        CheckConstraint("tier IN ('GREEN','YELLOW','ORANGE','RED')", name="ck_screenings_tier"),
    )

    miner = relationship("Miner", back_populates="screenings", foreign_keys=[miner_id])
    answers = relationship("ScreeningAnswer", back_populates="screening")
    referrals = relationship("Referral", back_populates="screening")


class ScreeningAnswer(Base):
    __tablename__ = "screening_answers"

    id = Column(Integer, primary_key=True, autoincrement=True)
    screening_id = Column(Integer, ForeignKey("screenings.id"))
    #: The v2 owner, added in `0009`. `0004` was supposed to add this and did
    #: not, which is why the v2 pipeline could not persist an answer until
    #: now. Plain Integer rather than a ForeignKey for the same reason as
    #: `referrals.result_id`: it arrives by ALTER and SQLite has no ALTER for
    #: constraints, so a database-level key would exist on PostgreSQL only
    #: (§16.2). Exactly one of `screening_id` and `session_id` is set.
    session_id = Column(Integer, index=True)
    question_code = Column(String)
    #: **Never written by the v2 pipeline.** The wording of a question is a
    #: patient-facing string and lives in the content store against a message
    #: code (§8.4); copying it into a clinical row is a second, unreviewed
    #: copy of text a worker read. Kept only for the v1 rows already holding
    #: it, and dropped when the `drop_v1` migration rebuilds the table.
    question_text = Column(String)
    answer_value = Column(String)
    #: v1 only. v2 scores per condition in `services/rules_engine.py`, so one
    #: score per answer cannot express it — that is the silicosis-shaped
    #: defect §8.1 names, in a different table.
    answer_score = Column(Integer)

    screening = relationship("Screening", back_populates="answers")


class Facility(Base):
    __tablename__ = "facilities"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)
    level = Column(String)
    address = Column(String)
    phone = Column(String)
    latitude = Column(Float)
    longitude = Column(Float)


class Referral(Base):
    __tablename__ = "referrals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    screening_id = Column(Integer, ForeignKey("screenings.id"))
    miner_id = Column(Integer, ForeignKey("miners.id"))
    # ── v2 keys, added in `0009` ──────────────────────────────────────────
    #: **The referral is keyed to a RESULT, not a session** (§10.4, item
    #: 1.10). A session produces one result per condition, and a referral is
    #: always for a particular condition at a particular tier -- a worker
    #: referred for silicosis and later also flagged for tuberculosis needs
    #: two referrals with two deadlines, not one row whose meaning depends on
    #: which result you read it against.
    #: Plain Integer, not a ForeignKey, and that is forced rather than
    #: chosen: this column arrives by ALTER and SQLite has no ALTER for
    #: constraints at all, so a database-level foreign key here would exist
    #: on PostgreSQL and not on SQLite -- exactly the divergence §16.2
    #: warns about, and it would also make the autogenerate drift check
    #: disagree with itself between engines. Integrity is enforced in
    #: `services/referrals_v2.py`, which refuses to create a referral for a
    #: result it cannot read, with a test. the `drop_v1` migration rebuilds this table when
    #: the v1 columns go, and the real foreign key arrives then.
    result_id = Column(Integer, index=True)
    #: Denormalised from the result's session so the cascade and the hospital
    #: lookup do not have to join through two tables on every tick. The
    #: result is the authority if they ever disagree.
    person_id = Column(Integer, index=True)
    #: Which condition this referral is for. A value, never a column name.
    condition_code = Column(String)
    #: §10.4's addition that the Section 9 roadmap depends on: closing a
    #: referral captures the radiological or clinical OUTCOME, not merely
    #: that the person attended. Without it the pilot produces an
    #: operational result and no labelled dataset; with it every completed
    #: referral is a training example nobody else in the country holds.
    outcome = Column(String)
    outcome_notes = Column(Text)
    outcome_recorded_at = Column(DateTime)
    outcome_recorded_by = Column(String)
    #: Why this referral was raised, as the fired rule codes and the tier
    #: that drove it -- so a facility reading the pre-alert knows what to
    #: look for, and so an audit can reconstruct the decision.
    contributing_reasons = Column(Text)
    hospital = Column(
        String, default="Kwekwe District Hospital", server_default=text("'Kwekwe District Hospital'")
    )
    facility_id = Column(Integer, ForeignKey("facilities.id"))
    # New 14 August 2026 (master doc v6.0 Section 1.1) — short human-readable
    # code (e.g. "SG-4K7Q"), sent by SMS and typed into a hospital web page
    # to confirm attendance. Nullable (GREEN/YELLOW screenings never get
    # one) but unique where set — added 16 August 2026 once Alembic/Postgres
    # (Step B) made a real migration possible; originally left DB-level-loose
    # only because SQLite's ALTER-free create_all() couldn't backfill
    # uniqueness cleanly on a table with existing NULL rows. Application
    # code already guarantees uniqueness at generation time via a
    # collision-check loop (services/referrals.py::_generate_referral_code)
    # — this is defense-in-depth against that theoretical race, not the
    # only thing preventing a collision.
    referral_code = Column(String, unique=True, index=True)
    deadline = Column(DateTime)
    pre_alert_sent = Column(Integer, default=0, server_default=text("0"))
    status = Column(String, default="open", server_default=text("'open'"))
    reminder_stage = Column(Integer, default=0, server_default=text("0"))
    attended_at = Column(DateTime)
    closed_at = Column(DateTime)
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    __table_args__ = (
        CheckConstraint(
            "status IN ('open','pre_alerted','reminded','attended','closed','escalated')",
            name="ck_referrals_status",
        ),
    )

    #: The structured outcome vocabulary (§10.4). Enforced in
    #: `services/referrals_v2.py` rather than by a CHECK constraint, because
    #: this column arrives by ALTER and SQLite cannot add a CHECK that way --
    #: the same §16.2 reasoning as `persons.provisional_reason`.
    OUTCOMES = (
        "attended_imaging_normal",
        "attended_imaging_abnormal",
        "attended_no_imaging",
        "not_attended",
        "other",
    )

    miner = relationship("Miner", back_populates="referrals")
    screening = relationship("Screening", back_populates="referrals")
    facility = relationship("Facility")


class OutreachVisit(Base):
    __tablename__ = "outreach_visits"

    id = Column(Integer, primary_key=True, autoincrement=True)
    site = Column(String, nullable=False)
    scheduled_date = Column(Date)
    expected_headcount = Column(Integer)
    screened_count = Column(Integer, default=0, server_default=text("0"))
    health_workers = Column(String)
    report_generated = Column(Integer, default=0, server_default=text("0"))
    sms_3day_sent = Column(Integer, default=0, server_default=text("0"))
    sms_1day_sent = Column(Integer, default=0, server_default=text("0"))


class Mine(Base):
    __tablename__ = "mines"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False, unique=True)
    district = Column(String)
    province = Column(String, default="Midlands", server_default=text("'Midlands'"))
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)


class Notification(Base):
    __tablename__ = "notifications"

    id = Column(Integer, primary_key=True, autoincrement=True)
    worker_id = Column(Integer, ForeignKey("miners.id"), nullable=False)
    channel = Column(String, nullable=False, default="sms", server_default=text("'sms'"))
    template = Column(String, nullable=False)
    payload = Column(Text, nullable=False)
    sent_at = Column(DateTime, default=_utcnow, server_default=_NOW)
    delivery_status = Column(String, nullable=False)

    __table_args__ = (
        CheckConstraint(
            "delivery_status IN ('sent','failed','skipped')",
            name="ck_notifications_delivery_status",
        ),
    )


class KeepAlivePing(Base):
    """One fixed row (id=1), touched on the same APScheduler cadence as the
    referral cascade — see `services/db_keepalive.py`. Exists solely so a
    free Supabase project (Step B, master doc v6.0 Section 16.2) sees
    regular database activity and never hits its 7-day auto-pause window
    between now and the 28 August showcase."""

    __tablename__ = "keepalive_pings"

    id = Column(Integer, primary_key=True)
    pinged_at = Column(DateTime, default=_utcnow, server_default=_NOW)


# ─────────────────────────────────────────────────────────────────────────
#  VERSION TWO MODEL — Master Reference v1.0 §8.1, §8.2, §8.5, §10.5
#
#  Added alongside the version one tables, not in place of them. Both sets
#  exist during the transition: the v1 routes keep serving the mobile app and
#  dashboard from `miners`/`screenings` until those clients move to v2, and
#  the `drop_v1` migration removes the old tables once the adapter is deleted
#  (docs/IMPLEMENTATION_PLAN.md §3, §5).
#
#  The rule that holds all of it together, worth writing on the wall: the
#  word silicosis may appear in this database as a VALUE. It may never appear
#  as a column name. Follow that and the day tuberculosis is added is a day
#  of adding rows, not of migrating patient records.
#
#  There is no backfill from v1. The database holds only demonstration data,
#  so the v2 tables are cut clean and `scripts/seed_demo_data.py` is rewritten
#  against them (§8.1: "cut the version two schema deliberately while the
#  database still contains only demonstration data, and reseed").
# ─────────────────────────────────────────────────────────────────────────


class Person(Base):
    """The identity anchor. Renamed from `miners` because a construction
    worker or a tobacco grader is not a miner and the same individual moves
    between sectors (§8.1).

    Holds identity only: no clinical content, no occupation, no site. Those
    live in ExposureProfile and ScreeningSession, which is what lets analysis
    run against a de-identified view by default (§10.1, §16.4).

    Telephone number is NOT here. It is an attribute with history on
    Contact, never an identity key (§8.2) — handsets are shared, borrowed
    and sold, and a false merge mixes two clinical histories in a way no
    inspection can detect afterwards.
    """

    __tablename__ = "persons"

    id = Column(Integer, primary_key=True, autoincrement=True)
    #: Short human-readable code, printed on a card the worker keeps. Six
    #: characters from the referral-code alphabet: about a billion codes,
    #: against the four-character referral format's million, because this one
    #: addresses a register meant for more than 500,000 people and a
    #: collision here is a clinical safety event rather than an annoyance
    #: (docs/IMPLEMENTATION_PLAN.md §12 item 4).
    participant_code = Column(String, unique=True, index=True)
    #: Keyed hash only, never a recoverable form (§16.2). Voluntary, and the
    #: one field §8.2 allows a deterministic match on.
    national_id_hash = Column(String, index=True)
    #: The name, in the same two-column form as a contact number and for the
    #: same reason (§12 item 11): the hash finds an exact match without a
    #: plaintext index, the encrypted value is what a health worker and a
    #: referral letter actually need. Added in `0007` — `0004` omitted the
    #: name entirely, which left §8.2's matching bundle with nothing to match
    #: on besides a hashed identity number most workers will not have.
    name_hmac = Column(String, index=True)
    name_encrypted = Column(Text)
    #: Banded rather than a birth date: enough for stratified analysis and
    #: reference values, less identifying.
    age_band = Column(String)
    sex = Column(String)
    #: Preferred language for every patient-facing string sent to them.
    language = Column(String, default="en", server_default=text("'en'"))
    #: §8.2 part four, the anonymous USSD case. A caller who supplies no
    #: participant code gets a person flagged unverified, for a health worker
    #: to resolve at the next contact. The alternative — attaching the
    #: screening to whoever the telephone number was last seen with, which is
    #: what `ussd_handler._find_or_create_miner` does today — "would corrupt
    #: the longitudinal dataset faster than anything else in the system".
    provisional = Column(Integer, default=0, server_default=text("0"))
    #: Why it is provisional, in a closed vocabulary rather than free text, so
    #: the review queue can be worked by category. The vocabulary is
    #: `identity.PROVISIONAL_REASONS` and is enforced there with a test rather
    #: than by a CHECK constraint: SQLite cannot add one by ALTER, and a
    #: constraint only PostgreSQL can apply is the SQLite/PostgreSQL
    #: divergence §16.2 warns about — the same reasoning that keeps instrument
    #: immutability in the service layer rather than in a trigger.
    provisional_reason = Column(String)
    #: **Set when a consent decision could not be recorded and the person must
    #: be asked again in person.** Today that is one case: a grant queued on a
    #: phone before a withdrawal and replayed after it. The replay is refused,
    #: the withdrawal stands -- and the worker's intent when they pressed the
    #: button is then unknown, so the honest resolution is to ask them rather
    #: than infer it from a timestamp. A flag rather than a silent refusal,
    #: because §14.3 requires the withdrawal mechanism to be demonstrable and
    #: "we refused something and told nobody" is not that.
    #: Indexed because the worklist query this exists to serve filters on
    #: it. Declared here as well as in `0015` because a migration that
    #: creates an index the model does not know about is exactly the drift
    #: the CI gate catches -- it bit the outbox tables on 10 December.
    needs_reconsent = Column(
        Integer, default=0, server_default=text("0"), index=True
    )
    #: Why, in short machine-readable form, so a health worker's screen can
    #: say something specific rather than "please re-consent".
    reconsent_reason = Column(String)
    #: Set when this record loses a merge. The losing record is kept rather
    #: than deleted so that every merge is reversible from the first day
    #: (§8.2).
    merged_into_id = Column(Integer, ForeignKey("persons.id"))
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    __table_args__ = (
        CheckConstraint(
            "sex IS NULL OR sex IN ('male','female','prefer_not_to_say')",
            name="ck_persons_sex",
        ),
    )


class Contact(Base):
    """Telephone numbers and other contact points, with validity dates.

    Many people may share a number; one person may hold several over time.
    Never an identity key (§8.2).

    Two columns for one number, deliberately: `number_hmac` is a keyed hash
    for equality lookup (the USSD webhook arrives with a caller number and
    must find the person), and `number_encrypted` is the recoverable form
    needed to actually send a message. An encrypted column cannot be indexed
    for equality, so one alone cannot do both jobs — see
    docs/IMPLEMENTATION_PLAN.md §12 item 11. Key handling and rotation are in
    docs/SECURITY.md.
    """

    __tablename__ = "contacts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    person_id = Column(Integer, ForeignKey("persons.id"), nullable=False)
    kind = Column(String, default="phone", server_default=text("'phone'"))
    number_hmac = Column(String, index=True, nullable=False)
    number_encrypted = Column(Text, nullable=False)
    is_primary = Column(Integer, default=0, server_default=text("0"))
    #: Verified at a screening. A long-dormant contact is re-verified before
    #: use, and sends stop after repeated delivery failures, because a
    #: recycled number means disclosing health data to a stranger (§13.2).
    verified = Column(Integer, default=0, server_default=text("0"))
    verified_at = Column(DateTime)
    valid_from = Column(DateTime, default=_utcnow, server_default=_NOW)
    valid_to = Column(DateTime)

    person = relationship("Person")


class Site(Base):
    """Renamed from `mines`, and carries a sector and a type, because the
    exposure axis grows to quarrying, construction, foundries and tobacco
    processing (§5.2).

    Deliberately NOT a hard foreign-key target from a session: informal
    workings are informal, many are entered as free text, and forcing
    structure that does not exist produces worse data than a curated list
    with a free-text fallback (§15.6).
    """

    __tablename__ = "sites"

    id = Column(Integer, primary_key=True, autoincrement=True)
    name = Column(String, nullable=False)
    sector = Column(String, default="asm_gold", server_default=text("'asm_gold'"))
    type = Column(String)
    district = Column(String)
    province = Column(String)
    latitude = Column(Float)
    longitude = Column(Float)
    #: True for the curated list offered in a dropdown; False for a name a
    #: health worker typed in the field.
    curated = Column(Integer, default=1, server_default=text("1"))
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)


class Programme(Base):
    """An employer- or insurer-funded cohort.

    This table plus the one nullable reference on ScreeningSession is the
    entire formal-sector seam (§5.3, §8.1). No formal-sector features are
    built in phase one; the only discipline is that no code may assume a
    session has no programme. Absent, or kind 'community', means outreach.

    Employer disclosure consent lives on ConsentRecord, not here: an employer
    never receives individual results without separate, specific, refusable
    consent from the worker (§14.4), and that is a per-person permission, not
    a programme setting.
    """

    __tablename__ = "programmes"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String, unique=True, nullable=False)
    name = Column(String, nullable=False)
    kind = Column(String, default="community", server_default=text("'community'"))
    payer = Column(String)
    data_owner = Column(String)
    #: Which consent text version this programme's workers are shown.
    consent_text_code = Column(String)
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    __table_args__ = (
        CheckConstraint(
            "kind IN ('community','employer','insurer')",
            name="ck_programmes_kind",
        ),
    )


class ExposureProfile(Base):
    """Occupation history: what the worker does, for how long, with what
    controls.

    Separated from the screening on purpose (§8.1). This is the block that
    changes when the system moves to a new sector, while the symptom core
    stays the same — which is what makes a new sector a configuration change
    rather than a rebuild (§5.2).
    """

    __tablename__ = "exposure_profiles"

    id = Column(Integer, primary_key=True, autoincrement=True)
    person_id = Column(Integer, ForeignKey("persons.id"), nullable=False)
    #: Recorded during a session, but kept as its own row so a work history
    #: accumulates across sessions and across sectors.
    session_id = Column(Integer, ForeignKey("screening_sessions.id"))
    sector = Column(String)
    occupation = Column(String)
    tasks = Column(Text)
    years_band = Column(String)
    controls = Column(Text)
    wet_or_dry = Column(String)
    recorded_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    person = relationship("Person")


class ScreeningSession(Base):
    """The encounter. Replaces `screenings`, which carried a tier in its own
    columns — the silicosis-shaped defect §8.1 names.

    A session now produces zero or more ScreeningResult rows, one per
    condition assessed. That single change is what makes tuberculosis a day
    of adding rows rather than a migration of patient records.
    """

    __tablename__ = "screening_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    person_id = Column(Integer, ForeignKey("persons.id"), nullable=False)
    channel = Column(String, nullable=False)
    screened_by = Column(String)
    #: Curated site where known, free text otherwise (§15.6).
    site_id = Column(Integer, ForeignKey("sites.id"))
    site_text = Column(String)
    #: The formal-sector seam. Null, or a 'community' programme, means outreach.
    programme_id = Column(Integer, ForeignKey("programmes.id"))
    #: Provenance as a natural key rather than a surrogate foreign key: §10.1
    #: requires a result to name the instrument and rules that produced it,
    #: and a code plus version answers that directly and survives any later
    #: restructuring of the instrument tables. `0005_v2_instrument` may add a
    #: foreign key alongside these if normalisation is wanted; the audit value
    #: is in these two columns either way.
    instrument_code = Column(String)
    instrument_version = Column(Integer)
    ruleset_version = Column(String)
    #: Longitudinal link, for deterioration. Null where the worker declined
    #: retention of a longitudinal record (§14.2) or this is a first visit.
    previous_session_id = Column(Integer, ForeignKey("screening_sessions.id"))
    #: Idempotency key, generated on the device when the session starts and
    #: replayed on retry. A mobile retry or a gateway redelivery must not
    #: create a second session (§10.3) — this is the column that makes the
    #: duplicate-screening incident of 23 August structurally impossible.
    client_session_uuid = Column(String, unique=True, index=True)
    outreach_visit_id = Column(Integer, ForeignKey("outreach_visits.id"))
    #: Screening duration is a pilot indicator and cannot be added
    #: retrospectively (§13.3, §19.2), so the clock starts in the schema.
    started_at = Column(DateTime)
    completed_at = Column(DateTime)
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    person = relationship("Person", foreign_keys=[person_id])
    results = relationship("ScreeningResult", back_populates="session")

    __table_args__ = (
        CheckConstraint("channel IN ('APP','USSD')", name="ck_sessions_channel"),
    )


class ScreeningResult(Base):
    """One row per condition assessed. **The single most important change in
    the whole schema** (§8.1).

    Carries the provenance §10.1 requires: which instrument version, which
    ruleset, by what method, and whether a safety override fired. Nothing
    clinical is ever produced by logic that cannot be named afterwards —
    without this, every tier assigned before a threshold moved becomes
    uninterpretable and no sensitivity claim can be made at all (§8.3).
    """

    __tablename__ = "screening_results"

    id = Column(Integer, primary_key=True, autoincrement=True)
    session_id = Column(Integer, ForeignKey("screening_sessions.id"), nullable=False)
    #: A value, never a column name.
    condition_code = Column(String, nullable=False)
    tier = Column(String, nullable=False)
    score = Column(Integer)
    #: Fixed for rule-based classification; kept because the four-tier API
    #: has always carried one and the dashboards read it.
    confidence = Column(Float)
    #: How the tier was reached. 'deterministic_rules' is the only value the
    #: engine produces; the column exists so that a future method is
    #: distinguishable in the data rather than inferred from a date.
    method = Column(
        String, nullable=False, default="deterministic_rules",
        server_default=text("'deterministic_rules'"),
    )
    instrument_code = Column(String)
    instrument_version = Column(Integer)
    ruleset_version = Column(String)
    #: Tier before deterioration and overrides, so the cascade is auditable
    #: step by step rather than only at its end.
    scored_tier = Column(String)
    override_fired = Column(Integer, default=0, server_default=text("0"))
    #: Codes of the safety rules that fired, comma-separated. Stored because
    #: "the rule fired" and "the rule never matched" are different audit
    #: stories.
    override_rule_codes = Column(Text)
    deterioration_changed = Column(Integer, default=0, server_default=text("0"))
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    session = relationship("ScreeningSession", back_populates="results")

    __table_args__ = (
        CheckConstraint("tier IN ('GREEN','YELLOW','ORANGE','RED')", name="ck_results_tier"),
        CheckConstraint(
            "scored_tier IS NULL OR scored_tier IN ('GREEN','YELLOW','ORANGE','RED')",
            name="ck_results_scored_tier",
        ),
    )


class ConsentText(Base):
    """The exact wording a person was shown, versioned.

    Consent cannot be applied retrospectively, and an ethics committee will
    ask what was said (§8.5, §14.2). The words themselves live in the content
    store, referenced by `message_code`, so one review and translation
    pipeline covers consent text like every other patient-facing string
    (§8.4).
    """

    __tablename__ = "consent_texts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String, nullable=False, index=True)
    version = Column(Integer, nullable=False, default=1, server_default=text("1"))
    message_code = Column(String, nullable=False)
    status = Column(String, default="draft", server_default=text("'draft'"))
    approved_by = Column(String)
    approved_at = Column(DateTime)
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    __table_args__ = (
        # Added in `0008`. A consent record names the text version the person
        # was shown, so two rows claiming to be the same version make every
        # record referencing it ambiguous -- which is the one thing a consent
        # record must never be.
        #
        # A unique INDEX rather than a UniqueConstraint, because this one
        # arrives by ALTER on an existing table and SQLite cannot add a
        # constraint that way -- it can create a unique index. The guarantee
        # is identical on both engines; the DDL that gets there is not. Same
        # reasoning as `persons.provisional_reason` having no CHECK (§16.2).
        Index("uq_consent_texts_code_version", "code", "version", unique=True),
    )


class ConsentRecord(Base):
    """One row per permission per person: consent is layered and recorded as
    data, never bundled or assumed (§14.2).

    The six permissions are screening_and_referral, longitudinal_record,
    contact_by_message, education_broadcast, research_and_statistics and
    employer_disclosure. The last is future-phase, separate, specific and
    refusable — building that boundary now, before any commercial pressure
    exists, is what makes the formal-sector module defensible to a union, a
    ministry and an ethics committee (§14.4).
    """

    __tablename__ = "consent_records"

    id = Column(Integer, primary_key=True, autoincrement=True)
    person_id = Column(Integer, ForeignKey("persons.id"), nullable=False)
    permission = Column(String, nullable=False)
    granted = Column(Integer, nullable=False)
    consent_text_id = Column(Integer, ForeignKey("consent_texts.id"))
    channel = Column(String)
    session_id = Column(Integer, ForeignKey("screening_sessions.id"))
    recorded_at = Column(DateTime, default=_utcnow, server_default=_NOW)
    recorded_by = Column(String)
    #: Set when a permission is later withdrawn. The original row is kept:
    #: the retention and withdrawal mechanism must be demonstrable (§14.3).
    withdrawn_at = Column(DateTime)
    #: The phone's own identifier for this decision, so replaying a queued
    #: consent after a lost response is idempotent instead of writing a second
    #: row. Nullable: USSD and the dashboard do not queue, and every row
    #: written before `0014` has none.
    client_consent_uuid = Column(String, index=True)
    #: **When the worker decided, as against when the server recorded it.**
    #: These are the same thing online and are not offline, and the difference
    #: is the whole of the replay defect: a consent queued before a withdrawal
    #: and replayed after it arrives with `recorded_at` later than the
    #: withdrawal, so by server time alone it looks like the newer decision.
    #: It is not. **Stored for the record only, and never used to order a
    #: grant against a withdrawal the server already holds** -- a phone
    #: running fast stamps a queued decision with a time later than the
    #: withdrawal it predates, so trusting it to permit a grant reintroduces
    #: the very defect this column was added for. See `services/consent.py`.
    decided_at = Column(DateTime)
    #: **The device's own statement that this submission replays work it
    #: queued earlier.** The only thing that distinguishes a replay from a
    #: worker granting again in person, which must still be allowed -- a clock
    #: cannot distinguish them.
    is_replay = Column(Integer, default=0, server_default=text("0"))

    person = relationship("Person")

    __table_args__ = (
        CheckConstraint(
            "permission IN ('screening_and_referral','longitudinal_record',"
            "'contact_by_message','education_broadcast','research_and_statistics',"
            "'employer_disclosure')",
            name="ck_consent_permission",
        ),
        #: One row per client decision. A unique INDEX rather than a
        #: constraint, for the reason `consent_texts` gives: it arrives by
        #: ALTER and SQLite cannot add a constraint that way, so a
        #: database-level constraint would exist on PostgreSQL only (§16.2).
        Index(
            "uq_consent_records_client_uuid",
            "client_consent_uuid",
            unique=True,
            sqlite_where=text("client_consent_uuid IS NOT NULL"),
            postgresql_where=text("client_consent_uuid IS NOT NULL"),
        ),
    )


class PersonMatchQueue(Base):
    """Probable identity matches awaiting a human decision.

    Never merged automatically (§8.2). Duplicates are an annoyance that can
    be fixed later; a false merge is a clinical safety event that mixes two
    histories with no way to detect it by inspection. A deterministic match
    on a hashed identity number is applied directly; everything else lands
    here.
    """

    __tablename__ = "person_match_queue"

    id = Column(Integer, primary_key=True, autoincrement=True)
    incoming_person_id = Column(Integer, ForeignKey("persons.id"), nullable=False)
    candidate_person_id = Column(Integer, ForeignKey("persons.id"), nullable=False)
    score = Column(Float)
    evidence = Column(Text)
    status = Column(String, default="pending", server_default=text("'pending'"))
    resolved_by = Column(String)
    resolved_at = Column(DateTime)
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    __table_args__ = (
        CheckConstraint(
            "status IN ('pending','merged','rejected')",
            name="ck_match_queue_status",
        ),
    )


class PersonMerge(Base):
    """An applied merge, and the evidence it rested on.

    Reversible from the first day (§8.2): the losing person row is kept and
    flagged via Person.merged_into_id rather than deleted, so an incorrect
    merge can be undone with both histories intact.
    """

    __tablename__ = "person_merges"

    id = Column(Integer, primary_key=True, autoincrement=True)
    winner_person_id = Column(Integer, ForeignKey("persons.id"), nullable=False)
    loser_person_id = Column(Integer, ForeignKey("persons.id"), nullable=False)
    evidence = Column(Text)
    merged_by = Column(String)
    merged_at = Column(DateTime, default=_utcnow, server_default=_NOW)
    reversed_by = Column(String)
    reversed_at = Column(DateTime)


# ─────────────────────────────────────────────────────────────────────────
#  INSTRUMENT AND RULES AS VERSIONED DATA — Master Reference v1.0 §8.3
#
#  The third irreversible decision. At present the questions live in a source
#  file, the scoring lives in code, the USSD thresholds are numeric literals
#  and the safety overrides are hardcoded — every one of them a deployment
#  away from silently changing, and none recorded against the result it
#  produced. That is fatal for validation: to claim any sensitivity or
#  specificity the system must be able to say which instrument version and
#  which ruleset produced which tier for which person.
#
#  These tables mirror `clinical/instrument.schema.json` one-for-one, so a
#  reviewed YAML file maps to rows without interpretation. `services/
#  instrument_store.py` loads a file into them and reads it back into exactly
#  the dict shape `services/rules_engine.py` already consumes — the round
#  trip is tested, which is what proves the tables model the format
#  faithfully rather than approximately.
#
#  Two properties make this safe rather than fragile (§8.3):
#    * An APPROVED version is immutable. A change creates a new version and
#      never edits an approved row, because a result whose rules were edited
#      afterwards is uninterpretable.
#    * Every screening result stores the instrument and ruleset version that
#      produced it — already true, on ScreeningResult above.
#
#  Predicates are stored as JSON text rather than a native JSON column, for
#  the same reason every timestamp here is a plain TIMESTAMP: the schema must
#  behave identically on SQLite (local, tests) and PostgreSQL (production),
#  and §16.2 flags exactly this class of divergence. They are parsed on load
#  and evaluated by the closed grammar in `services/predicates.py`; nothing
#  is ever eval'd.
# ─────────────────────────────────────────────────────────────────────────


class Instrument(Base):
    """One version of the clinical screening instrument.

    `status` drives the loader: `approved` is immutable and selectable;
    `example` is refused outright, so the synthetic format illustration in
    `clinical/examples/` can never reach a database (§8.3, clinical/README).
    """

    __tablename__ = "instruments"

    id = Column(Integer, primary_key=True, autoincrement=True)
    code = Column(String, nullable=False)
    version = Column(Integer, nullable=False)
    status = Column(String, nullable=False, default="draft", server_default=text("'draft'"))
    approved_by = Column(String)
    approved_at = Column(DateTime)
    supersedes = Column(Integer)
    #: §12.2 item 10. An unanswered red-flag question must never default to a
    #: negative, so the treatment of unknown and refused is part of the
    #: version rather than a convention in code.
    unknown_score = Column(Integer, default=0, server_default=text("0"))
    refused_score = Column(Integer, default=0, server_default=text("0"))
    #: §13.1: a partially answered instrument must never produce a tier.
    partial_session_may_produce_tier = Column(Integer, default=0, server_default=text("0"))
    #: §12.5's honest statement of what the instrument does not detect,
    #: including the asymptomatic early-disease limitation. JSON array of
    #: strings: documentation that forms part of the ethics submission, never
    #: queried, so it is stored whole rather than split into rows.
    limitations = Column(Text)
    notes = Column(Text)
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    __table_args__ = (
        UniqueConstraint("code", "version", name="uq_instruments_code_version"),
        CheckConstraint(
            "status IN ('draft','review','approved','retired','example')",
            name="ck_instruments_status",
        ),
    )


class InstrumentCondition(Base):
    """Which conditions a version assesses. A row, never a column — adding
    tuberculosis is an insert (§8.1)."""

    __tablename__ = "instrument_conditions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instrument_id = Column(Integer, ForeignKey("instruments.id"), nullable=False)
    condition_code = Column(String, nullable=False)
    ordinal = Column(Integer, default=0, server_default=text("0"))

    __table_args__ = (
        UniqueConstraint("instrument_id", "condition_code", name="uq_instrument_condition"),
    )


class InstrumentBlock(Base):
    """Identity, exposure, lifestyle, symptom core, history (§12.1). The
    symptom core is shared across conditions; the exposure block is what
    changes for a new sector."""

    __tablename__ = "instrument_blocks"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instrument_id = Column(Integer, ForeignKey("instruments.id"), nullable=False)
    code = Column(String, nullable=False)
    title_message_code = Column(String, nullable=False)
    ordinal = Column(Integer, default=0, server_default=text("0"))
    notes = Column(Text)

    __table_args__ = (
        UniqueConstraint("instrument_id", "code", name="uq_instrument_block"),
    )


class InstrumentQuestion(Base):
    """A question belonging to one instrument version.

    The wording a worker reads is NOT here: `label_message_code` points at
    the content store, so one review, translation and GSM-7 pipeline covers
    every patient-facing string (§8.4). `clinical_label` is the internal
    clinical name and is never shown to a worker.
    """

    __tablename__ = "instrument_questions"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instrument_id = Column(Integer, ForeignKey("instruments.id"), nullable=False)
    code = Column(String, nullable=False)
    block_code = Column(String, nullable=False)
    clinical_label = Column(String, nullable=False)
    response_type = Column(String, nullable=False)
    label_message_code = Column(String, nullable=False)
    ordinal = Column(Integer, default=0, server_default=text("0"))
    #: Whether a worsening answer counts as deterioration against the
    #: worker's previous session. The Clinical Lead's decision, recorded as
    #: data, replacing the hardcoded set in the v1 services/deterioration.py.
    tracked_for_trajectory = Column(Integer, default=0, server_default=text("0"))
    #: Predicate deciding whether the question is asked at all. JSON text.
    branching = Column(Text)
    #: §12.1 requires a citation for every question and every threshold. The
    #: current draft has none, and this is what an ethics committee asks for.
    citation = Column(Text, nullable=False)
    notes = Column(Text)

    __table_args__ = (
        UniqueConstraint("instrument_id", "code", name="uq_instrument_question"),
        CheckConstraint(
            "response_type IN ('single_select','multi_select','integer_banded','boolean')",
            name="ck_question_response_type",
        ),
    )


class AnswerOption(Base):
    """A selectable answer. `is_unknown` marks the explicit unknown or
    refused option, which is what makes the `unknown` predicate meaningful
    rather than an inference from absence (§12.2 item 10)."""

    __tablename__ = "answer_options"

    id = Column(Integer, primary_key=True, autoincrement=True)
    question_id = Column(Integer, ForeignKey("instrument_questions.id"), nullable=False)
    value = Column(String, nullable=False)
    label_message_code = Column(String, nullable=False)
    ordinal = Column(Integer, default=0, server_default=text("0"))
    is_unknown = Column(Integer, default=0, server_default=text("0"))

    __table_args__ = (
        UniqueConstraint("question_id", "value", name="uq_answer_option_value"),
    )


class AnswerBand(Base):
    """For an `integer_banded` question: a number is recorded, a band is
    scored. Banding rather than a free integer improves recall accuracy and
    usability (§12.4)."""

    __tablename__ = "answer_bands"

    id = Column(Integer, primary_key=True, autoincrement=True)
    question_id = Column(Integer, ForeignKey("instrument_questions.id"), nullable=False)
    #: Inclusive lower bound.
    from_value = Column(Integer, nullable=False)
    value = Column(String, nullable=False)
    label_message_code = Column(String, nullable=False)
    ordinal = Column(Integer, default=0, server_default=text("0"))

    __table_args__ = (
        UniqueConstraint("question_id", "value", name="uq_answer_band_value"),
    )


class InstrumentChannel(Base):
    """Which channels ask a question.

    §13.1: a long instrument plus consent does not fit a 180-second USSD
    session. The Clinical Lead defines any shorter USSD subset deliberately,
    as data, rather than the channel truncating silently. No rows for a
    question means every channel asks it.
    """

    __tablename__ = "instrument_channels"

    id = Column(Integer, primary_key=True, autoincrement=True)
    question_id = Column(Integer, ForeignKey("instrument_questions.id"), nullable=False)
    channel = Column(String, nullable=False)

    __table_args__ = (
        UniqueConstraint("question_id", "channel", name="uq_instrument_channel"),
        CheckConstraint("channel IN ('app','ussd')", name="ck_instrument_channel"),
    )


class ScoringRule(Base):
    """What one answer contributes to one condition.

    Keyed by condition because the same answer can weigh differently for
    silicosis than for tuberculosis (§8.3) — which is precisely what lets a
    second condition be rows rather than a second score column.
    """

    __tablename__ = "scoring_rules"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instrument_id = Column(Integer, ForeignKey("instruments.id"), nullable=False)
    question_id = Column(Integer, ForeignKey("instrument_questions.id"), nullable=False)
    condition_code = Column(String, nullable=False)
    answer_value = Column(String, nullable=False)
    score = Column(Integer, nullable=False)

    __table_args__ = (
        UniqueConstraint("question_id", "condition_code", "answer_value", name="uq_scoring_rule"),
    )


class TierRule(Base):
    """One branch of the tier cascade, as a predicate.

    §9.2: the cascade is boolean logic over answer values, and §12.2 contains
    rules of the form (years > 10 AND any symptoms) OR (past TB AND any
    breathlessness) — which a (min_score, max_score) table cannot express. A
    plain score band is one predicate, so nothing is lost. Evaluated in
    descending priority; first match wins.
    """

    __tablename__ = "tier_rules"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instrument_id = Column(Integer, ForeignKey("instruments.id"), nullable=False)
    condition_code = Column(String, nullable=False)
    tier = Column(String, nullable=False)
    priority = Column(Integer, nullable=False, default=0, server_default=text("0"))
    predicate = Column(Text, nullable=False)
    label = Column(String)
    citation = Column(Text, nullable=False)

    __table_args__ = (
        CheckConstraint("tier IN ('GREEN','YELLOW','ORANGE','RED')", name="ck_tier_rule_tier"),
    )


class SafetyRule(Base):
    """A red flag. Runs LAST and may raise a tier, never lower one (§10.3
    step 7), so that no earlier step — and no model, if one is ever
    introduced upstream — can be the final word on it.

    Owned by the Clinical Lead rather than inherited from code: §12.2 item 1
    records that the deployed overrides and the draft tier rules currently
    disagree, and this table is where that is resolved once, visibly.
    """

    __tablename__ = "safety_rules"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instrument_id = Column(Integer, ForeignKey("instruments.id"), nullable=False)
    #: Recorded on every result this rule fires on, so a classification can
    #: be audited afterwards.
    code = Column(String, nullable=False)
    #: Null means the rule applies to every condition.
    condition_code = Column(String)
    forces_tier = Column(String, nullable=False)
    predicate = Column(Text, nullable=False)
    label = Column(String)
    citation = Column(Text, nullable=False)

    __table_args__ = (
        UniqueConstraint("instrument_id", "code", name="uq_safety_rule_code"),
        CheckConstraint("forces_tier IN ('GREEN','YELLOW','ORANGE','RED')", name="ck_safety_rule_tier"),
    )


class InstrumentInterval(Base):
    """Re-screen interval and referral window per condition and tier.

    §12.2 items 7 and 8: the tier-three referral window is unstated in the
    draft while the system uses 14 days, and the re-screen intervals conflict
    between drafts. Both must be stated explicitly by the Clinical Lead
    rather than implied by code, and this is where they are stated.
    """

    __tablename__ = "instrument_intervals"

    id = Column(Integer, primary_key=True, autoincrement=True)
    instrument_id = Column(Integer, ForeignKey("instruments.id"), nullable=False)
    condition_code = Column(String, nullable=False)
    tier = Column(String, nullable=False)
    #: Null where the interval is linked to a referral outcome rather than a
    #: fixed period.
    rescreen_days = Column(Integer)
    #: Required for tiers that generate a referral.
    referral_window_hours = Column(Integer)
    citation = Column(Text)

    __table_args__ = (
        UniqueConstraint("instrument_id", "condition_code", "tier", name="uq_instrument_interval"),
        CheckConstraint("tier IN ('GREEN','YELLOW','ORANGE','RED')", name="ck_interval_tier"),
    )


# ─────────────────────────────────────────────────────────────────────────
#  CONTENT STORE — Master Reference v1.0 §8.4, §13.1, §13.2
#
#  The fourth of the five irreversible decisions. Every string a worker
#  reads or hears is human-authored, clinically reviewed, versioned, and
#  stored here against a message code with one row per language. There is no
#  runtime machine translation of anything patient-facing, and no
#  model-generated free text on any patient-facing surface.
#
#  The reason is not only quality. Text that does not exist until the moment
#  it is sent cannot be clinically reviewed before it is used, cannot be
#  shown to an ethics committee, and cannot be reproduced afterwards to
#  explain what a worker was told. A model drafting a translation at request
#  time fails all three. Four things follow from storing it instead: the
#  Clinical Lead reviews the exact words that reach a person; the team can
#  demonstrate what was said; a new language is rows rather than a code
#  change; and the register problem disappears, because the text is
#  AUTHORED by a speaker of the language rather than translated into it by a
#  machine.
#
#  The reviewable source is `content/messages/*.yaml`, validated by
#  `content/schema.json` and `scripts/validate_content.py`, approved on a
#  pull request by the Clinical Lead; `services/content_store.py` writes the
#  rows. The split mirrors the instrument tables above: the versioned unit
#  (code, version) carries the review state, and the per-language text hangs
#  off it.
#
#  Two columns are worth explaining before they look redundant.
#  `message_texts.septets` is the GSM 03.38 cost of the string, computed at
#  load time, because a single character outside the seven-bit alphabet
#  drops a segment from 160 characters to 70 and permanently multiplies the
#  cost of every send that contains it — storing the number makes the
#  decision auditable rather than recomputed differently by each caller.
#  `messages.placeholders` is the declared substitution contract, so a
#  render that would leave `{name}` unresolved fails at the sender rather
#  than arriving at a worker.
# ─────────────────────────────────────────────────────────────────────────


class Message(Base):
    """One version of one patient-facing or clinician-facing string.

    `status` drives the renderer: only `approved` text may be sent to a
    person, which is what makes the filler in `content/messages/example.yaml`
    structurally unsendable rather than merely discouraged. An approved
    version is immutable — a consent text or a result message must be
    reproducible for any session that referenced it (§8.4 status lifecycle).
    """

    __tablename__ = "messages"

    id = Column(Integer, primary_key=True, autoincrement=True)
    #: Stable key, referenced by the instrument tables' `label_message_code`,
    #: by `consent_texts.message_code`, and by the services that send.
    code = Column(String, nullable=False, index=True)
    version = Column(Integer, nullable=False, default=1, server_default=text("1"))
    #: Determines the character budget. See CHANNEL_BUDGET in
    #: `services/content_format.py`, which is the single definition.
    channel = Column(String, nullable=False)
    status = Column(String, nullable=False, default="draft", server_default=text("'draft'"))
    #: What the message is for and when it is sent. Read by whoever reviews
    #: or translates it, and the only context a translator gets.
    purpose = Column(Text)
    #: Declared substitution contract, comma-separated. A render that does
    #: not supply exactly this set is refused (§8.4: a placeholder present in
    #: English and missing in Shona sends a broken message to the people
    #: least able to query it).
    placeholders = Column(Text)
    #: Raises or lowers the channel budget for this message only, with a
    #: reason in `notes`. Stored so that an exception is visible in the data.
    max_len_override = Column(Integer)
    approved_by = Column(String)
    approved_at = Column(DateTime)
    #: §8.4's quality method: the message was read aloud to miners who were
    #: asked to say back what it means. Three columns rather than JSON
    #: because this is the evidence an ethics committee asks about, and
    #: evidence that can be queried is evidence that gets checked.
    comprehension_tested_at = Column(DateTime)
    comprehension_participants = Column(Integer)
    comprehension_outcome = Column(Text)
    #: Grouping label from the file, e.g. results, consent, education.
    area = Column(String)
    notes = Column(Text)
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    texts = relationship("MessageText", back_populates="message")

    __table_args__ = (
        UniqueConstraint("code", "version", name="uq_messages_code_version"),
        CheckConstraint(
            "channel IN ('sms','ussd','app','clinician')",
            name="ck_messages_channel",
        ),
        CheckConstraint(
            "status IN ('draft','review','approved','retired')",
            name="ck_messages_status",
        ),
    )


class MessageText(Base):
    """The words, one row per language.

    A new language is rows here and nothing else — which is the whole point
    of the store (§8.4). English, Shona and Ndebele are all required before a
    message may be approved; Ndebele is not optional in this geography, since
    the Midlands is genuinely mixed and one of the country's only two
    dedicated occupational health clinics is at Gwanda.
    """

    __tablename__ = "message_texts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    message_id = Column(Integer, ForeignKey("messages.id"), nullable=False)
    language = Column(String, nullable=False)
    text_value = Column(Text, nullable=False)
    #: GSM 03.38 cost in septets, computed at load time. A string outside the
    #: seven-bit alphabet is rejected before it is stored, so this is the
    #: real segment arithmetic and not an estimate.
    septets = Column(Integer)
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)

    message = relationship("Message", back_populates="texts")

    __table_args__ = (
        UniqueConstraint("message_id", "language", name="uq_message_texts_language"),
        CheckConstraint("language IN ('en','sn','nd')", name="ck_message_texts_language"),
    )


# ─────────────────────────────────────────────────────────────────────────
#  USERS, ROLES AND THE AUDIT LOG — Master Reference v1.0 §16.3, §16.6
#
#  Two flat accounts from environment variables is the whole access model
#  today (`routers/auth.py`), and it gates only whether an authenticated
#  route answers at all. §16.3 names eight roles, each with an explicit
#  "cannot see" column, and §16.6 puts this in Phase One — before the first
#  real record, because retrofitting authorisation onto a system that has
#  already been read is how a breach is discovered after the fact.
#
#  The audit log is the half that matters most and is the easier half to
#  skip. "Administrative access is not a licence to read records; every read
#  audited" (§16.3) is only true if the read actually writes a row, and a
#  log that can be edited afterwards answers nothing. It is append-only:
#  there is no update and no delete anywhere in `services/audit.py`, and a
#  test asserts that. Enforcement is in the service layer rather than a
#  database trigger for the fourth time in this schema — triggers are
#  PostgreSQL-only and invisible to the SQLite unit suite (§16.2).
# ─────────────────────────────────────────────────────────────────────────


class User(Base):
    """A person who signs in. Replaces the two environment-variable accounts.

    The role is a single string from a closed set rather than a join to a
    permissions table. That is deliberate at this scale: eight roles with
    fixed capabilities, defined once in `services/authz.py`, are easier to
    reason about and to test negatively than a permission matrix nobody can
    hold in their head — and §16.3 defines roles, not permissions.

    The scope columns are what make a role answerable. "Facility user: can
    see referrals directed to their facility" is not a role, it is a role
    plus a facility, and without the second half the first is unenforceable.
    """

    __tablename__ = "users"

    id = Column(Integer, primary_key=True, autoincrement=True)
    email = Column(String, nullable=False, unique=True, index=True)
    #: scrypt, with a per-user salt, from the standard library. Chosen over
    #: bcrypt/passlib to avoid a dependency whose version handling has broken
    #: more builds than it has protected passwords — and `hashlib.scrypt` is
    #: a memory-hard KDF, which is the property that matters.
    password_hash = Column(String, nullable=False)
    #: One of `authz.ROLES`. Not a CHECK constraint: the table is created by
    #: migration and the vocabulary belongs with the capability definitions
    #: it drives, where a test covers it.
    role = Column(String, nullable=False)
    name = Column(String)

    # ── scope: the half that makes a role enforceable ────────────────────
    #: Facility user. Null for every other role.
    facility_id = Column(Integer, ForeignKey("facilities.id"))
    #: Village health worker. Comma-separated site ids — a worker covers a
    #: handful of workings, not one, and not all of them.
    site_ids = Column(Text)
    #: District coordinator.
    district = Column(String)
    #: Programme sponsor. Aggregate data for their own cohort only (§14.4).
    programme_id = Column(Integer, ForeignKey("programmes.id"))

    #: Deactivated rather than deleted: an audit row names a user id, and a
    #: deleted user makes every row referencing it unreadable.
    active = Column(Integer, nullable=False, default=1, server_default=text("1"))
    created_at = Column(DateTime, default=_utcnow, server_default=_NOW)
    last_login_at = Column(DateTime)


class AuditLog(Base):
    """Append-only record of who read or changed what.

    §16.3's audit row: "clinical reads and writes, consent changes, merges,
    exports and administrative actions, retained and reviewable."

    `actor_email` and `actor_role` are denormalised beside `actor_user_id` on
    purpose. A log that becomes unreadable when a user row changes or is
    deactivated is not a log — the row has to say who did it in terms that
    survive the user record it refers to.
    """

    __tablename__ = "audit_log"

    id = Column(Integer, primary_key=True, autoincrement=True)
    actor_user_id = Column(Integer, index=True)
    actor_email = Column(String)
    actor_role = Column(String, index=True)
    #: Verb from `audit.ACTIONS`, e.g. `person.read`, `consent.record`,
    #: `person.merge`. Closed so the log can be queried rather than grepped.
    action = Column(String, nullable=False, index=True)
    object_type = Column(String)
    object_id = Column(String)
    #: Which person the action concerned, where it concerned one. Indexed
    #: because "who has read this worker's record?" is a question the worker
    #: is entitled to an answer to.
    person_id = Column(Integer, index=True)
    at = Column(DateTime, default=_utcnow, server_default=_NOW, index=True)
    #: Correlates the rows written by one HTTP request.
    request_id = Column(String, index=True)
    #: Whether the attempt succeeded. **A refused access is the row that
    #: matters most**: a role boundary nobody can show being enforced is a
    #: role boundary nobody can show exists.
    allowed = Column(Integer, nullable=False, default=1, server_default=text("1"))
    #: JSON text, never a native JSON column — §16.2, the same portability
    #: rule as the instrument predicates.
    details = Column(Text)


class NotificationOutbox(Base):
    """One notification, written before any send is attempted.

    §10.3: **a messaging failure is recorded and retried, never a lost
    screening.** Before this, a referral notification was a fire-and-forget
    call in a background task — if the gateway was unreachable the failure
    reached a log line and nothing else, and the referral looked notified. On
    a mine site with no signal that is the normal case, not an edge case.

    `idempotency_key` is what makes a retry safe, and it is derived from what
    the notification *is* rather than from when it was created, so the same
    event enqueued twice is one row. `status` carries `sending` as a **lease**
    rather than a destination: a row left there by a crash is reclaimed once
    `claimed_at` goes stale, which is what makes the scheduler job safe to run
    twice and safe to resume after a restart.
    """

    __tablename__ = "notification_outbox"
    __table_args__ = (
        # The same closed-set CHECK the migration creates. Declared here too,
        # because the CI drift gate compares the models against the migrations
        # and a constraint on one side only is exactly the divergence it
        # exists to catch -- the same class of mismatch that took production
        # down on 2 November.
        CheckConstraint(
            "status IN ('queued','sending','sent','failed_permanent')",
            name="ck_outbox_status",
        ),
    )

    id = Column(Integer, primary_key=True, autoincrement=True)
    kind = Column(String, nullable=False)
    referral_id = Column(Integer, index=True)
    idempotency_key = Column(String, nullable=False, unique=True)
    recipient = Column(String, nullable=False)
    subject = Column(String)
    body = Column(Text, nullable=False)
    status = Column(String, nullable=False, default="queued", server_default=text("'queued'"), index=True)
    attempts = Column(Integer, nullable=False, default=0, server_default=text("0"))
    next_attempt_at = Column(DateTime, index=True)
    claimed_at = Column(DateTime)
    last_error = Column(Text)
    created_at = Column(DateTime, nullable=False, default=_utcnow, server_default=_NOW)
    sent_at = Column(DateTime)


class NotificationAttempt(Base):
    """One attempt at one notification, with its time and its error.

    "It failed" without "when, and saying what" is not something anybody can
    act on, and a referral that never arrived is the failure this whole
    system is judged on.
    """

    __tablename__ = "notification_attempts"

    id = Column(Integer, primary_key=True, autoincrement=True)
    outbox_id = Column(Integer, nullable=False, index=True)
    attempted_at = Column(DateTime, nullable=False, default=_utcnow, server_default=_NOW)
    succeeded = Column(Integer, nullable=False, default=0, server_default=text("0"))
    error = Column(Text)
    duration_ms = Column(Integer)


class UssdSession(Base):
    """One caller's progress through a USSD self-screen, in the database.

    Workplan item B1. It was a module-level dict in `services/ussd_v2.py`,
    which `docs/CHANNELS.md` and that module's own docstring both recorded as
    a known limitation: **it dies on restart, it does not survive the hosting
    tier spinning down, and it does not work with more than one worker.** On a
    free tier that sleeps after fifteen minutes of inactivity, a caller who
    dials during a wake loses every answer already given and sees a screen
    that has forgotten them.

    **This is working state, not the clinical record.** The authoritative
    answers are written by `services/screening_v2.screen()` into
    `screening_answers`, committed before scoring (§10.3). A row here exists
    only between the first keypress and the last, and `answers` is cleared the
    moment the screening is submitted -- there is no second copy of a clinical
    answer sitting in a session table after the session ends.

    **The telephone number is deliberately absent.** Africa's Talking supplies
    it on every turn, so there is nothing to store, and §8.2's decision 2 is
    that a telephone number is never an identity key. A session table keyed by
    the gateway's own `session_id` needs no identifier of its own.

    `answer_times` is kept after `answers` is cleared, on purpose: per-question
    timings are what make drop-off analysis possible -- *which* question a
    caller abandons and how long they spent on it -- and a timestamp is not
    clinical content.
    """

    __tablename__ = "ussd_sessions"

    id = Column(Integer, primary_key=True, autoincrement=True)

    #: Africa's Talking's session identifier, which is the natural key. Unique
    #: so a retried turn cannot create a second row for one conversation.
    session_id = Column(String, nullable=False, unique=True, index=True)

    #: What the handler is waiting for: code, consent, question, done.
    step = Column(String, nullable=False, default="code", server_default=text("'code'"))

    person_id = Column(Integer, ForeignKey("persons.id"))
    participant_code = Column(String)

    #: Which question of the active instrument comes next.
    question_index = Column(Integer, nullable=False, default=0, server_default=text("0"))

    #: JSON `{question_code: value}` while the session is running, `{}` after
    #: it submits. Text rather than JSON/JSONB because this schema targets both
    #: SQLite and Postgres through one engine URL.
    answers = Column(Text, nullable=False, default="{}", server_default=text("'{}'"))

    #: JSON `{question_code: iso8601}`. Survives submission, unlike `answers`.
    answer_times = Column(Text, nullable=False, default="{}", server_default=text("'{}'"))

    #: The `client_session_uuid` handed to `screening_v2.screen()`, which is
    #: what makes a duplicate submission safe.
    client_session_uuid = Column(String)

    #: THE IDEMPOTENCY PAIR. Africa's Talking re-POSTs a turn it believes
    #: timed out, and its `text` field accumulates every keypress of the
    #: session -- so an identical `text` is by definition the same turn, not a
    #: caller pressing the same key twice. Replaying `last_response` without
    #: advancing `step` is what stops a retry consuming an answer twice.
    last_text = Column(Text)
    last_response = Column(Text)

    created_at = Column(DateTime, nullable=False, default=_utcnow, server_default=_NOW)
    updated_at = Column(
        DateTime, nullable=False, default=_utcnow, onupdate=_utcnow, server_default=_NOW
    )
    completed_at = Column(DateTime)
