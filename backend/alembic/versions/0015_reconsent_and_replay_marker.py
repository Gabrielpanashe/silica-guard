"""Re-consent flag on persons, and the device's replay marker on consent records

Revision ID: 0015_reconsent_and_replay_marker
Revises: 0014_consent_replay_idempotency
Create Date: 2026-12-30

Three columns, all nullable or defaulted, all additive.

`consent_records.is_replay` -- **the device's own statement that a submission
replays work it queued earlier.** `0014` added `decided_at` on the theory that
a timestamp could tell a replay from a worker granting again in person. It
cannot: a phone whose clock runs fast stamps a decision queued *before* a
withdrawal with a time *after* it, and the rule then honoured the grant --
reintroducing, through a client clock, the exact defect `0014` was written to
fix. `decided_at` is now recorded and never used to permit, and this column is
what actually distinguishes the two cases.

`persons.needs_reconsent` and `persons.reconsent_reason` -- set when a consent
decision could not be recorded and the person must be asked again. A refused
replay leaves the withdrawal standing, which is correct, and leaves the
worker's intent at the moment they pressed the button unknown, which is not
something to infer from a timestamp. §14.3 requires the withdrawal mechanism
to be demonstrable, and a refusal nobody is told about is not demonstrable.

No data is rewritten. Existing rows get `is_replay = 0` and
`needs_reconsent = 0`, which is correct: nothing before this migration was
submitted as a replay, and nobody was refused one.
"""
from typing import Sequence, Union

import sqlalchemy as sa
from alembic import op

revision: str = '0015_reconsent_and_replay_marker'
down_revision: Union[str, Sequence[str], None] = '0014_consent_replay_idempotency'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.add_column(
        "consent_records",
        sa.Column("is_replay", sa.Integer(), nullable=True, server_default=sa.text("0")),
    )
    op.add_column(
        "persons",
        sa.Column("needs_reconsent", sa.Integer(), nullable=True, server_default=sa.text("0")),
    )
    op.add_column("persons", sa.Column("reconsent_reason", sa.String(), nullable=True))
    op.create_index("ix_persons_needs_reconsent", "persons", ["needs_reconsent"])


def downgrade() -> None:
    op.drop_index("ix_persons_needs_reconsent", table_name="persons")
    op.drop_column("persons", "reconsent_reason")
    op.drop_column("persons", "needs_reconsent")
    op.drop_column("consent_records", "is_replay")
