"""Durable outbox for referral notifications

Revision ID: 0012_notification_outbox
Revises: 0011_load_silica_asm_v1
Create Date: 2026-12-10

Two tables, and the reason they exist is §10.3's rule that **a messaging
failure is recorded and retried, never a lost screening**. Until now a
referral notification was a fire-and-forget call inside a background task: if
the gateway was unreachable the failure reached a log line and nothing else,
and the referral sat there looking notified. On a mine site with no signal
that is not an edge case, it is the normal case.

`notification_outbox` holds one row per notification, written **before** any
send is attempted, with an idempotency key so a retry can never produce a
second message. `notification_attempts` holds one row per attempt, with its
time and its error, because "it failed" without "when, and saying what" is
not something anybody can act on.

No column on `referrals` changes. The outbox references a referral by id and
the dashboard joins to it, so a referral's notification history can grow
without the referral row being rewritten -- and a referral with no outbox row
reads as "nothing was ever queued", which is a different and visible state
from "queued and failing".
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

# revision identifiers, used by Alembic.
revision: str = '0012_notification_outbox'
down_revision: Union[str, Sequence[str], None] = '0011_load_silica_asm_v1'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.create_table(
        "notification_outbox",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),

        # What this is, e.g. "referral.facility.email". Not an enum: a new
        # notification kind is a string, not a schema change.
        sa.Column("kind", sa.String(), nullable=False),

        # The referral it belongs to, so the dashboard can show a status per
        # referral. Nullable because not every notification will be about a
        # referral forever.
        sa.Column("referral_id", sa.Integer(), nullable=True, index=True),

        # **The thing that makes a retry safe.** Unique, and derived from what
        # the notification IS rather than from when it was created, so the
        # same event enqueued twice is one row. A scheduler that runs twice,
        # a process that restarts mid-send, a caller that retries -- all of
        # them collide here instead of sending twice.
        sa.Column("idempotency_key", sa.String(), nullable=False),

        sa.Column("recipient", sa.String(), nullable=False),
        sa.Column("subject", sa.String(), nullable=True),
        sa.Column("body", sa.Text(), nullable=False),

        # queued | sending | sent | failed_permanent
        #
        # `sending` is a lease, not a destination: a row left in it by a
        # crash is reclaimed after `claimed_at` goes stale, which is what
        # makes the job safe to run twice and safe to restart.
        # index=True rather than a separate op.create_index, so the index
        # takes Alembic's generated name and matches what the ORM's own
        # index=True produces. Naming it by hand produced `ix_outbox_status`
        # against the model's `ix_notification_outbox_status`, and the CI
        # drift gate caught it -- which is the same class of mismatch between
        # models and migrations that took production down on 2 November.
        sa.Column("status", sa.String(), nullable=False, index=True,
                  server_default=sa.text("'queued'")),
        sa.Column("attempts", sa.Integer(), nullable=False,
                  server_default=sa.text("0")),
        sa.Column("next_attempt_at", sa.DateTime(), nullable=True, index=True),
        sa.Column("claimed_at", sa.DateTime(), nullable=True),
        sa.Column("last_error", sa.Text(), nullable=True),
        sa.Column("created_at", sa.DateTime(), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("sent_at", sa.DateTime(), nullable=True),
        sa.UniqueConstraint("idempotency_key", name="uq_outbox_idempotency_key"),
        sa.CheckConstraint(
            "status IN ('queued','sending','sent','failed_permanent')",
            name="ck_outbox_status",
        ),
    )
    op.create_table(
        "notification_attempts",
        sa.Column("id", sa.Integer(), primary_key=True, autoincrement=True),
        sa.Column("outbox_id", sa.Integer(), nullable=False, index=True),
        sa.Column("attempted_at", sa.DateTime(), nullable=False,
                  server_default=sa.func.now()),
        sa.Column("succeeded", sa.Integer(), nullable=False,
                  server_default=sa.text("0")),
        # The provider's error, verbatim and truncated by the service. No
        # personal data: `docs/SECURITY.md`, and the recipient is already a
        # column so it does not need repeating in here.
        sa.Column("error", sa.Text(), nullable=True),
        sa.Column("duration_ms", sa.Integer(), nullable=True),
    )


def downgrade() -> None:
    # Indexes created by `index=True` inside create_table are dropped with
    # the table, so there is nothing to drop by name here.
    op.drop_table("notification_attempts")
    op.drop_table("notification_outbox")
