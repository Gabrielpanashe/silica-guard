"""USSD session state in a table rather than in process memory

Revision ID: 0016_ussd_session_persistence
Revises: 0015_reconsent_and_replay_marker
Create Date: 2026-12-31

One new table, `ussd_sessions`. Nothing existing is touched and no data is
rewritten, so this is additive in both directions.

**What it replaces.** `services/ussd_v2.py` kept one caller's progress in a
module-level dict. Its own docstring and `docs/CHANNELS.md` both recorded the
consequence: state dies on restart, does not survive the hosting tier spinning
down, and does not work with more than one worker process. On a free tier that
sleeps after fifteen minutes, a caller who dials during a wake loses every
answer already given and sees a screen that has forgotten them -- after
reciting a participant code and consenting.

**Working state, not the clinical record.** The authoritative answers are
written by `services/screening_v2.screen()` into `screening_answers`, committed
before scoring (§10.3). A row here lives between the first keypress and the
last, and `answers` is emptied the moment the screening submits: there is no
second copy of a clinical answer left behind in a session table.

**No telephone number.** Africa's Talking supplies it on every turn, so there
is nothing to store, and §8.2 decision 2 is that a telephone number is never
an identity key. The gateway's own session identifier is the natural key and
needs no identifier of its own beside it.

`last_text` and `last_response` are the idempotency pair. The gateway re-POSTs
a turn it believes timed out, and its `text` field accumulates every keypress
of the session -- so identical `text` is by definition the same turn, and
replaying the stored screen without advancing `step` is what stops a retry
consuming an answer twice.

`answer_times` outlives `answers` on purpose: per-question timings are what
make drop-off analysis possible, and a timestamp is not clinical content.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0016_ussd_session_persistence'
down_revision: Union[str, Sequence[str], None] = '0015_reconsent_and_replay_marker'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "ussd_sessions",
        sa.Column("id", sa.Integer(), autoincrement=True, nullable=False),
        sa.Column("session_id", sa.String(), nullable=False),
        sa.Column("step", sa.String(), server_default=sa.text("'code'"), nullable=False),
        sa.Column("person_id", sa.Integer(), nullable=True),
        sa.Column("participant_code", sa.String(), nullable=True),
        sa.Column(
            "question_index", sa.Integer(), server_default=sa.text("0"), nullable=False
        ),
        sa.Column("answers", sa.Text(), server_default=sa.text("'{}'"), nullable=False),
        sa.Column(
            "answer_times", sa.Text(), server_default=sa.text("'{}'"), nullable=False
        ),
        sa.Column("client_session_uuid", sa.String(), nullable=True),
        sa.Column("last_text", sa.Text(), nullable=True),
        sa.Column("last_response", sa.Text(), nullable=True),
        sa.Column(
            "created_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column(
            "updated_at",
            sa.DateTime(),
            server_default=sa.text("CURRENT_TIMESTAMP"),
            nullable=False,
        ),
        sa.Column("completed_at", sa.DateTime(), nullable=True),
        sa.ForeignKeyConstraint(["person_id"], ["persons.id"]),
        sa.PrimaryKeyConstraint("id"),
    )
    # UNIQUE, and the name matches what SQLAlchemy emits for
    # `Column(..., unique=True, index=True)` -- `ix_ussd_sessions_session_id`.
    # A migration whose index name differs from the model's is the drift class
    # that bit the outbox tables on 10 December and `persons` on 30 December,
    # so it is asserted by a test rather than eyeballed.
    op.create_index(
        "ix_ussd_sessions_session_id", "ussd_sessions", ["session_id"], unique=True
    )


def downgrade() -> None:
    op.drop_index("ix_ussd_sessions_session_id", table_name="ussd_sessions")
    op.drop_table("ussd_sessions")
