"""add_custody_event_unique_seq

Revision ID: 0400cc221986
Revises: 7151080deac2
Create Date: 2026-12-13 13:48:25.040207

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '0400cc221986'
down_revision: Union[str, Sequence[str], None] = '7151080deac2'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    with op.batch_alter_table("custody_events", schema=None) as batch_op:
        batch_op.create_unique_constraint(
            "uq_custody_event_evidence_seq",
            ["evidence_id", "seq"],
        )


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table("custody_events", schema=None) as batch_op:
        batch_op.drop_constraint("uq_custody_event_evidence_seq", type_="unique")
