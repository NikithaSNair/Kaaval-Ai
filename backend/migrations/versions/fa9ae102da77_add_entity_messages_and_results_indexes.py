"""add_entity_messages_and_results_indexes

Revision ID: fa9ae102da77
Revises: 0400cc221986
Create Date: 2026-12-13 15:58:57.712467

"""
from datetime import datetime, timezone
import json
from typing import Sequence, Union
import uuid

from alembic import op
import sqlalchemy as sa
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = 'fa9ae102da77'
down_revision: Union[str, Sequence[str], None] = '0400cc221986'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CHUNK_SIZE = 500


def upgrade() -> None:
    """Create entity_messages join table, results indexes, and backfill existing links."""
    op.create_table(
        'entity_messages',
        sa.Column('id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('case_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('entity_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('message_id', sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column('created_at', sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(['case_id'], ['cases.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['entity_id'], ['entities.id'], ondelete='CASCADE'),
        sa.ForeignKeyConstraint(['message_id'], ['messages.id'], ondelete='CASCADE'),
        sa.PrimaryKeyConstraint('id'),
        sa.UniqueConstraint('entity_id', 'message_id', name='uq_entity_message_entity_msg'),
    )
    op.create_index(
        'ix_entity_messages_case_message',
        'entity_messages',
        ['case_id', 'message_id'],
        unique=False,
    )
    op.create_index(
        op.f('ix_entity_messages_message_id'),
        'entity_messages',
        ['message_id'],
        unique=False,
    )

    op.create_index(
        'ix_messages_case_evidence',
        'messages',
        ['case_id', 'evidence_file_id'],
        unique=False,
    )
    op.create_index(
        'ix_messages_case_timestamp',
        'messages',
        ['case_id', 'timestamp'],
        unique=False,
    )
    op.create_index(
        'ix_entities_case_first_seen',
        'entities',
        ['case_id', 'first_seen_at'],
        unique=False,
    )

    bind = op.get_bind()
    entity_rows = bind.execute(
        sa.text(
            "SELECT id, case_id, source_message_ids FROM entities "
            "WHERE source_message_ids IS NOT NULL"
        )
    ).fetchall()

    candidate_pairs: list[tuple[str, str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    all_msg_ids: set[str] = set()

    for entity_id, case_id, raw_ids in entity_rows:
        if isinstance(raw_ids, str):
            try:
                parsed = json.loads(raw_ids)
            except ValueError:
                continue
        elif isinstance(raw_ids, list):
            parsed = raw_ids
        else:
            continue

        for mid in parsed:
            if not isinstance(mid, str) or not mid:
                continue
            pair = (entity_id, mid)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            candidate_pairs.append((entity_id, case_id, mid))
            all_msg_ids.add(mid)

    if not candidate_pairs:
        return

    msg_case_by_id: dict[str, str] = {}
    msg_id_list = sorted(all_msg_ids)
    msg_lookup_stmt = sa.text(
        "SELECT id, case_id FROM messages WHERE id IN :ids"
    ).bindparams(sa.bindparam("ids", expanding=True))
    for i in range(0, len(msg_id_list), _CHUNK_SIZE):
        for msg_id, msg_case_id in bind.execute(
            msg_lookup_stmt, {"ids": msg_id_list[i : i + _CHUNK_SIZE]}
        ):
            msg_case_by_id[msg_id] = msg_case_id

    now_utc = datetime.now(timezone.utc)
    rows_to_insert = [
        {
            "id": str(uuid.uuid4()),
            "case_id": case_id,
            "entity_id": entity_id,
            "message_id": msg_id,
            "created_at": now_utc,
        }
        for entity_id, case_id, msg_id in candidate_pairs
        if msg_case_by_id.get(msg_id) == case_id
    ]

    if rows_to_insert:
        em_table = sa.table(
            'entity_messages',
            sa.column('id', sa.String()),
            sa.column('case_id', sa.String()),
            sa.column('entity_id', sa.String()),
            sa.column('message_id', sa.String()),
            sa.column('created_at', sqlmodel.sql.sqltypes.UTCDateTime()),
        )
        for i in range(0, len(rows_to_insert), _CHUNK_SIZE):
            op.bulk_insert(em_table, rows_to_insert[i : i + _CHUNK_SIZE])


def downgrade() -> None:
    """Drop results indexes and normalized entity_messages table."""
    op.drop_index('ix_entities_case_first_seen', table_name='entities')
    op.drop_index('ix_messages_case_timestamp', table_name='messages')
    op.drop_index('ix_messages_case_evidence', table_name='messages')
    op.drop_index(op.f('ix_entity_messages_message_id'), table_name='entity_messages')
    op.drop_index('ix_entity_messages_case_message', table_name='entity_messages')
    op.drop_table('entity_messages')
