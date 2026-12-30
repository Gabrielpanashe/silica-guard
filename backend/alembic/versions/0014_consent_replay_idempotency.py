"""Consent replay idempotency, and a decision time distinct from a record time

Revision ID: 0014_consent_replay_idempotency
Revises: 0013_load_silica_asm_v2
Create Date: 2026-12-30

Two columns on `consent_records`, and the index that makes the first one mean
something.

`client_consent_uuid` — the phone's own identifier for a decision, so replaying
a queued consent after a lost response returns the row it already wrote instead
of writing a second one. Nullable, because USSD and the dashboard do not queue
and every row written before this migration has none.

`decided_at` — **when the worker decided, as against when the server recorded
it.** Online these are the same value and the column adds nothing. Offline they
are not, and the difference is the whole of the defect this migration exists
for: a consent queued before a withdrawal and replayed after it arrives with a
`recorded_at` later than the withdrawal, so judged on server time alone it looks
like the newer decision. It is not. `services/consent.py` refuses such a grant
and `_standing()` refuses to serve one.

The index is **partial** — `WHERE client_consent_uuid IS NOT NULL`. Without that
predicate every pre-existing row has NULL in a column with a unique index, and
on PostgreSQL that is permitted (NULLs do not collide) while the intent is
unclear to the next reader; the predicate states it. A unique INDEX rather than
a constraint for the reason `0008` gives: it arrives by ALTER, and SQLite cannot
add a constraint that way, so a database-level constraint would exist on
PostgreSQL only (§16.2).

Both columns are additive and nullable, so this is reversible with no data
loss: the downgrade drops the index and the columns and nothing else.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0014_consent_replay_idempotency'
down_revision: Union[str, Sequence[str], None] = '0013_load_silica_asm_v2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column("consent_records", sa.Column("client_consent_uuid", sa.String(), nullable=True))
    op.add_column("consent_records", sa.Column("decided_at", sa.DateTime(), nullable=True))
    op.create_index(
        "ix_consent_records_client_consent_uuid",
        "consent_records",
        ["client_consent_uuid"],
    )
    op.create_index(
        "uq_consent_records_client_uuid",
        "consent_records",
        ["client_consent_uuid"],
        unique=True,
        sqlite_where=sa.text("client_consent_uuid IS NOT NULL"),
        postgresql_where=sa.text("client_consent_uuid IS NOT NULL"),
    )


def downgrade() -> None:
    op.drop_index("uq_consent_records_client_uuid", table_name="consent_records")
    op.drop_index("ix_consent_records_client_consent_uuid", table_name="consent_records")
    op.drop_column("consent_records", "decided_at")
    op.drop_column("consent_records", "client_consent_uuid")
