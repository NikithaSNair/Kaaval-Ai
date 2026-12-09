"""add_evidence_custody_fields

Revision ID: 887c454a0d60
Revises: 3d513ee68f8c
Create Date: 2026-12-09 21:39:47.062065

"""
from typing import Sequence, Union

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '887c454a0d60'
down_revision: Union[str, Sequence[str], None] = '3d513ee68f8c'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    """Upgrade schema."""
    op.add_column('evidence_files', sa.Column('source_label', sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    op.add_column('evidence_files', sa.Column('uploader_id', sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    op.add_column('evidence_files', sa.Column('parent_evidence_id', sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    op.add_column('evidence_files', sa.Column('kind', sqlmodel.sql.sqltypes.AutoString(), nullable=True))
    op.create_index(op.f('ix_evidence_files_parent_evidence_id'), 'evidence_files', ['parent_evidence_id'], unique=False)
    op.create_index(op.f('ix_evidence_files_uploader_id'), 'evidence_files', ['uploader_id'], unique=False)
    with op.batch_alter_table('evidence_files') as batch_op:
        batch_op.create_foreign_key('fk_evidence_files_uploader_id', 'users', ['uploader_id'], ['id'])
        batch_op.create_foreign_key('fk_evidence_files_parent_evidence_id', 'evidence_files', ['parent_evidence_id'], ['id'])


def downgrade() -> None:
    """Downgrade schema."""
    with op.batch_alter_table('evidence_files') as batch_op:
        batch_op.drop_constraint('fk_evidence_files_parent_evidence_id', type_='foreignkey')
        batch_op.drop_constraint('fk_evidence_files_uploader_id', type_='foreignkey')
    op.drop_index(op.f('ix_evidence_files_uploader_id'), table_name='evidence_files')
    op.drop_index(op.f('ix_evidence_files_parent_evidence_id'), table_name='evidence_files')
    op.drop_column('evidence_files', 'kind')
    op.drop_column('evidence_files', 'parent_evidence_id')
    op.drop_column('evidence_files', 'uploader_id')
    op.drop_column('evidence_files', 'source_label')
