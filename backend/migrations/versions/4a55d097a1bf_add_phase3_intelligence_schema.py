"""add_phase3_intelligence_schema

Revision ID: 4a55d097a1bf
Revises: fa9ae102da77
Create Date: 2026-12-13 16:20:40.577970

"""
from datetime import datetime, timezone
import hashlib
import json
from typing import Sequence, Union
import uuid

from alembic import op
import sqlalchemy as sa
from sqlalchemy.dialects import postgresql
import sqlmodel


# revision identifiers, used by Alembic.
revision: str = '4a55d097a1bf'
down_revision: Union[str, Sequence[str], None] = 'fa9ae102da77'
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None

_CHUNK_SIZE = 500


def _priority_enum_type() -> sa.Enum:
    """Reuse existing prioritylevel enum without recreating/dropping it on PostgreSQL."""
    return sa.Enum(
        "LOW", "MEDIUM", "HIGH", "CRITICAL", name="prioritylevel"
    ).with_variant(
        postgresql.ENUM(
            "LOW",
            "MEDIUM",
            "HIGH",
            "CRITICAL",
            name="prioritylevel",
            create_type=False,
        ),
        "postgresql",
    )


def upgrade() -> None:
    """Add Phase 3.1 intelligence, indicator_messages, finding_reviews, and timeline schema."""
    priority_enum = _priority_enum_type()
    now_utc = datetime.now(timezone.utc)

    # 1. Extend indicators (preserving existing rows & confidence values)
    with op.batch_alter_table("indicators") as batch_op:
        batch_op.alter_column(
            "confidence",
            new_column_name="detection_strength",
            existing_type=sa.Float(),
            existing_nullable=False,
        )
        batch_op.add_column(
            sa.Column("evidence_file_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True)
        )
        batch_op.add_column(
            sa.Column(
                "strength_band",
                sqlmodel.sql.sqltypes.AutoString(),
                server_default="low",
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "evidence_completeness",
                sa.Float(),
                server_default=sa.text("0.0"),
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "priority",
                priority_enum,
                server_default="LOW",
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "priority_overridden",
                sa.Boolean(),
                server_default=sa.false(),
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "detector_type",
                sqlmodel.sql.sqltypes.AutoString(),
                server_default="rule",
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "detector_meta",
                sa.JSON(),
                server_default="{}",
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column("dedup_key", sqlmodel.sql.sqltypes.AutoString(), nullable=True)
        )
        batch_op.add_column(
            sa.Column(
                "review_status",
                sqlmodel.sql.sqltypes.AutoString(),
                server_default="pending",
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column("reviewed_by", sqlmodel.sql.sqltypes.AutoString(), nullable=True)
        )
        batch_op.add_column(
            sa.Column("reviewed_at", sqlmodel.sql.sqltypes.UTCDateTime(), nullable=True)
        )
        batch_op.add_column(
            sa.Column(
                "evidence_stale",
                sa.Boolean(),
                server_default=sa.false(),
                nullable=False,
            )
        )
        batch_op.add_column(
            sa.Column(
                "evidence_stale_at", sqlmodel.sql.sqltypes.UTCDateTime(), nullable=True
            )
        )
        batch_op.add_column(sa.Column("evidence_snapshot", sa.JSON(), nullable=True))
        batch_op.add_column(
            sa.Column(
                "supersedes_indicator_id",
                sqlmodel.sql.sqltypes.AutoString(),
                nullable=True,
            )
        )
        batch_op.add_column(
            sa.Column("updated_at", sqlmodel.sql.sqltypes.UTCDateTime(), nullable=True)
        )
        batch_op.create_foreign_key(
            "fk_indicators_evidence_file_id",
            "evidence_files",
            ["evidence_file_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_indicators_reviewed_by",
            "users",
            ["reviewed_by"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_indicators_supersedes_indicator_id",
            "indicators",
            ["supersedes_indicator_id"],
            ["id"],
            ondelete="SET NULL",
        )

    bind = op.get_bind()
    bind.execute(
        sa.text(
            "UPDATE indicators SET updated_at = COALESCE(detected_at, :now_utc) "
            "WHERE updated_at IS NULL"
        ),
        {"now_utc": now_utc},
    )

    existing_indicators = bind.execute(
        sa.text(
            "SELECT id, case_id, evidence_message_ids, dedup_key FROM indicators"
        )
    ).fetchall()

    for ind_id, case_id, _raw_msg_ids, dedup_key in existing_indicators:
        if not dedup_key:
            digest = hashlib.sha256(f"{case_id}:{ind_id}".encode("utf-8")).hexdigest()
            legacy_key = f"legacy:{digest}"
            bind.execute(
                sa.text("UPDATE indicators SET dedup_key = :dk WHERE id = :ind_id"),
                {"dk": legacy_key, "ind_id": ind_id},
            )

    with op.batch_alter_table("indicators") as batch_op:
        batch_op.alter_column(
            "dedup_key",
            existing_type=sqlmodel.sql.sqltypes.AutoString(),
            nullable=False,
        )
        batch_op.alter_column(
            "updated_at",
            existing_type=sqlmodel.sql.sqltypes.UTCDateTime(),
            nullable=False,
        )
        batch_op.create_unique_constraint(
            "uq_indicator_case_dedup", ["case_id", "dedup_key"]
        )

    op.create_index(
        "ix_indicators_case_review_priority",
        "indicators",
        ["case_id", "review_status", "priority"],
        unique=False,
    )
    op.create_index(
        "ix_indicators_case_evidence",
        "indicators",
        ["case_id", "evidence_file_id"],
        unique=False,
    )

    # 2. Create indicator_messages join table and backfill valid legacy links
    op.create_table(
        "indicator_messages",
        sa.Column("id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("case_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("indicator_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("message_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column(
            "role",
            sqlmodel.sql.sqltypes.AutoString(),
            server_default="primary",
            nullable=False,
        ),
        sa.Column("created_at", sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["indicator_id"], ["indicators.id"], ondelete="CASCADE"),
        sa.ForeignKeyConstraint(["message_id"], ["messages.id"], ondelete="CASCADE"),
        sa.PrimaryKeyConstraint("id"),
        sa.UniqueConstraint(
            "indicator_id", "message_id", name="uq_indicator_message_ind_msg"
        ),
    )
    op.create_index(
        "ix_indicator_messages_case_message",
        "indicator_messages",
        ["case_id", "message_id"],
        unique=False,
    )
    op.create_index(
        op.f("ix_indicator_messages_message_id"),
        "indicator_messages",
        ["message_id"],
        unique=False,
    )

    candidate_pairs: list[tuple[str, str, str]] = []
    seen_pairs: set[tuple[str, str]] = set()
    all_msg_ids: set[str] = set()
    for ind_id, case_id, raw_ids, _dk in existing_indicators:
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
            pair = (ind_id, mid)
            if pair in seen_pairs:
                continue
            seen_pairs.add(pair)
            candidate_pairs.append((ind_id, case_id, mid))
            all_msg_ids.add(mid)

    if candidate_pairs and all_msg_ids:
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

        rows_to_insert = [
            {
                "id": str(uuid.uuid4()),
                "case_id": case_id,
                "indicator_id": ind_id,
                "message_id": msg_id,
                "role": "primary",
                "created_at": now_utc,
            }
            for ind_id, case_id, msg_id in candidate_pairs
            if msg_case_by_id.get(msg_id) == case_id
        ]
        if rows_to_insert:
            im_table = sa.table(
                "indicator_messages",
                sa.column("id", sa.String()),
                sa.column("case_id", sa.String()),
                sa.column("indicator_id", sa.String()),
                sa.column("message_id", sa.String()),
                sa.column("role", sa.String()),
                sa.column("created_at", sqlmodel.sql.sqltypes.UTCDateTime()),
            )
            for i in range(0, len(rows_to_insert), _CHUNK_SIZE):
                op.bulk_insert(im_table, rows_to_insert[i : i + _CHUNK_SIZE])

    # 3. Create append-only finding_reviews table (RESTRICT deletes)
    op.create_table(
        "finding_reviews",
        sa.Column("id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("case_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("indicator_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("reviewer_id", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("previous_status", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("new_status", sqlmodel.sql.sqltypes.AutoString(), nullable=False),
        sa.Column("previous_priority", priority_enum, nullable=False),
        sa.Column("new_priority", priority_enum, nullable=False),
        sa.Column("notes", sqlmodel.sql.sqltypes.AutoString(), nullable=True),
        sa.Column("created_at", sqlmodel.sql.sqltypes.UTCDateTime(), nullable=False),
        sa.ForeignKeyConstraint(["case_id"], ["cases.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["indicator_id"], ["indicators.id"], ondelete="RESTRICT"),
        sa.ForeignKeyConstraint(["reviewer_id"], ["users.id"], ondelete="RESTRICT"),
        sa.PrimaryKeyConstraint("id"),
    )
    op.create_index(
        "ix_finding_reviews_indicator_created",
        "finding_reviews",
        ["indicator_id", "created_at"],
        unique=False,
    )
    op.create_index(
        "ix_finding_reviews_case_created",
        "finding_reviews",
        ["case_id", "created_at"],
        unique=False,
    )

    # 4. Extend timeline_events (keeping dedup_key nullable for legacy/manual rows)
    with op.batch_alter_table("timeline_events") as batch_op:
        batch_op.add_column(
            sa.Column("evidence_file_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True)
        )
        batch_op.add_column(
            sa.Column("source_indicator_id", sqlmodel.sql.sqltypes.AutoString(), nullable=True)
        )
        batch_op.add_column(
            sa.Column("dedup_key", sqlmodel.sql.sqltypes.AutoString(), nullable=True)
        )
        batch_op.add_column(
            sa.Column("updated_at", sqlmodel.sql.sqltypes.UTCDateTime(), nullable=True)
        )
        batch_op.create_foreign_key(
            "fk_timeline_events_evidence_file_id",
            "evidence_files",
            ["evidence_file_id"],
            ["id"],
            ondelete="SET NULL",
        )
        batch_op.create_foreign_key(
            "fk_timeline_events_source_indicator_id",
            "indicators",
            ["source_indicator_id"],
            ["id"],
            ondelete="SET NULL",
        )

    bind.execute(
        sa.text(
            "UPDATE timeline_events SET updated_at = COALESCE(event_time, :now_utc) "
            "WHERE updated_at IS NULL"
        ),
        {"now_utc": now_utc},
    )

    with op.batch_alter_table("timeline_events") as batch_op:
        batch_op.alter_column(
            "updated_at",
            existing_type=sqlmodel.sql.sqltypes.UTCDateTime(),
            nullable=False,
        )
        batch_op.create_unique_constraint(
            "uq_timeline_event_case_dedup", ["case_id", "dedup_key"]
        )

    op.create_index(
        "ix_timeline_events_case_time",
        "timeline_events",
        ["case_id", "event_time"],
        unique=False,
    )


def downgrade() -> None:
    """Revert Phase 3.1 schema additions while preserving shared prioritylevel enum."""
    op.drop_index("ix_timeline_events_case_time", table_name="timeline_events")
    with op.batch_alter_table("timeline_events") as batch_op:
        batch_op.drop_constraint("uq_timeline_event_case_dedup", type_="unique")
        batch_op.drop_constraint("fk_timeline_events_source_indicator_id", type_="foreignkey")
        batch_op.drop_constraint("fk_timeline_events_evidence_file_id", type_="foreignkey")
        batch_op.drop_column("updated_at")
        batch_op.drop_column("dedup_key")
        batch_op.drop_column("source_indicator_id")
        batch_op.drop_column("evidence_file_id")

    op.drop_index("ix_finding_reviews_case_created", table_name="finding_reviews")
    op.drop_index("ix_finding_reviews_indicator_created", table_name="finding_reviews")
    op.drop_table("finding_reviews")

    op.drop_index(op.f("ix_indicator_messages_message_id"), table_name="indicator_messages")
    op.drop_index("ix_indicator_messages_case_message", table_name="indicator_messages")
    op.drop_table("indicator_messages")

    op.drop_index("ix_indicators_case_evidence", table_name="indicators")
    op.drop_index("ix_indicators_case_review_priority", table_name="indicators")
    with op.batch_alter_table("indicators") as batch_op:
        batch_op.drop_constraint("uq_indicator_case_dedup", type_="unique")
        batch_op.drop_constraint("fk_indicators_supersedes_indicator_id", type_="foreignkey")
        batch_op.drop_constraint("fk_indicators_reviewed_by", type_="foreignkey")
        batch_op.drop_constraint("fk_indicators_evidence_file_id", type_="foreignkey")
        batch_op.drop_column("updated_at")
        batch_op.drop_column("supersedes_indicator_id")
        batch_op.drop_column("evidence_snapshot")
        batch_op.drop_column("evidence_stale_at")
        batch_op.drop_column("evidence_stale")
        batch_op.drop_column("reviewed_at")
        batch_op.drop_column("reviewed_by")
        batch_op.drop_column("review_status")
        batch_op.drop_column("dedup_key")
        batch_op.drop_column("detector_meta")
        batch_op.drop_column("detector_type")
        batch_op.drop_column("priority_overridden")
        batch_op.drop_column("priority")
        batch_op.drop_column("evidence_completeness")
        batch_op.drop_column("strength_band")
        batch_op.drop_column("evidence_file_id")
        batch_op.alter_column(
            "detection_strength",
            new_column_name="confidence",
            existing_type=sa.Float(),
            existing_nullable=False,
        )
