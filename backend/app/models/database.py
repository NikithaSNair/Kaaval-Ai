from sqlmodel import SQLModel, Field, Relationship, Column, JSON
from sqlalchemy import Enum as SAEnum, Index, UniqueConstraint, false as sa_false
from typing import Optional, List, Dict, Any
from datetime import datetime, timezone
from enum import Enum
import uuid

class UserRole(str, Enum):
    ADMIN = "admin"
    INVESTIGATOR = "investigator"
    VIEWER = "viewer"

class User(SQLModel, table=True):
    __tablename__ = "users"

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    email: str = Field(index=True, unique=True)
    officer_id: Optional[str] = Field(default=None, index=True, unique=True)
    organisation: Optional[str] = None
    password_hash: str
    role: UserRole = Field(
        default=UserRole.VIEWER,
        sa_column=Column(
            SAEnum(
                UserRole,
                values_callable=lambda enum_cls: [member.value for member in enum_cls],
                name="userrole",
            ),
            nullable=False,
        ),
    )
    totp_secret: Optional[str] = None
    mfa_enabled: bool = Field(
        default=False,
        sa_column_kwargs={"server_default": sa_false()},
    )
    is_demo: bool = Field(
        default=False,
        sa_column_kwargs={"server_default": sa_false()},
    )
    active: bool = Field(default=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class DataClass(str, Enum):
    SYNTHETIC = "synthetic"
    REAL = "real"
    UNKNOWN = "unknown"

def default_case_settings() -> Dict[str, Any]:
    return {
        "dateOrder": "dd/mm",
        "ocrLangs": "eng",
        "audioMaxSec": 300,
        "windowN": 10,
        "windowStep": 5,
    }

class PriorityLevel(str, Enum):
    LOW = "LOW"
    MEDIUM = "MEDIUM"
    HIGH = "HIGH"
    CRITICAL = "CRITICAL"

class JobStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    DONE = "done"
    RETRY = "retry"
    FAILED = "failed"

class JobType(str, Enum):
    EXTRACT = "EXTRACT"
    ANALYZE_CASE = "ANALYZE_CASE"
    REANALYZE_LEAD = "REANALYZE_LEAD"
    BUILD_REPORT = "BUILD_REPORT"

class Case(SQLModel, table=True):
    __tablename__ = "cases"

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_number: str = Field(index=True, unique=True)          # e.g. KAAVAL-2026-001
    title: Optional[str] = None
    description: Optional[str] = None
    status: str = Field(default="open")                        # open / processing / closed
    data_class: DataClass = Field(
        default=DataClass.UNKNOWN,
        sa_column=Column(
            SAEnum(
                DataClass,
                values_callable=lambda enum_cls: [member.value for member in enum_cls],
                name="dataclass",
            ),
            nullable=False,
            server_default="unknown",
        ),
    )
    tz: str = Field(default="Asia/Kolkata", sa_column_kwargs={"server_default": "Asia/Kolkata"})
    settings: Dict[str, Any] = Field(
        default_factory=default_case_settings,
        sa_column=Column(JSON, nullable=False),
    )
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    created_by: Optional[str] = None                           # officer name / ID

    # Relationships
    members: List["CaseMember"] = Relationship(back_populates="case")
    evidence_files: List["EvidenceFile"] = Relationship(back_populates="case")
    artifacts: List["Artifact"] = Relationship(back_populates="case")
    messages: List["Message"] = Relationship(back_populates="case")
    entities: List["Entity"] = Relationship(back_populates="case")
    indicators: List["Indicator"] = Relationship(back_populates="case")
    timeline_events: List["TimelineEvent"] = Relationship(back_populates="case")
    reports: List["Report"] = Relationship(back_populates="case")
    jobs: List["Job"] = Relationship(back_populates="case")

class CaseMember(SQLModel, table=True):
    __tablename__ = "case_members"
    __table_args__ = (UniqueConstraint("case_id", "user_id", name="uq_case_member_case_user"),)

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    user_id: str = Field(foreign_key="users.id", index=True)
    role: UserRole = Field(
        default=UserRole.INVESTIGATOR,
        sa_column=Column(
            SAEnum(
                UserRole,
                values_callable=lambda enum_cls: [member.value for member in enum_cls],
                name="casememberrole",
            ),
            nullable=False,
        ),
    )
    added_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    case: Optional[Case] = Relationship(back_populates="members")

class EvidenceFile(SQLModel, table=True):
    __tablename__ = "evidence_files"

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    original_filename: str
    stored_path: str
    file_type: str                                             # whatsapp, telegram, image, audio, pdf, browser_history...
    mime_type: Optional[str] = None
    file_size: Optional[int] = None
    sha256_hash: str = Field(index=True)                       # Critical for integrity
    source_label: Optional[str] = None
    uploader_id: Optional[str] = Field(default=None, foreign_key="users.id", index=True)
    parent_evidence_id: Optional[str] = Field(
        default=None, foreign_key="evidence_files.id", index=True
    )
    kind: Optional[str] = None
    uploaded_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    processing_status: str = Field(default="pending")          # pending / processing / completed / failed

    case: Optional[Case] = Relationship(back_populates="evidence_files")
    custody_events: List["CustodyEvent"] = Relationship(back_populates="evidence_file")

class CustodyEvent(SQLModel, table=True):
    __tablename__ = "custody_events"
    __table_args__ = (
        UniqueConstraint("evidence_id", "seq", name="uq_custody_event_evidence_seq"),
    )

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    evidence_id: str = Field(foreign_key="evidence_files.id", index=True)
    seq: int = Field(default=1, index=True)
    action: str
    actor_id: Optional[str] = Field(default=None, foreign_key="users.id", index=True)
    details: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    prev_hash: str
    event_hash: str = Field(index=True)
    timestamp: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    evidence_file: Optional[EvidenceFile] = Relationship(back_populates="custody_events")

class AuditLog(SQLModel, table=True):
    __tablename__ = "audit_logs"

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    actor_id: Optional[str] = Field(default=None, foreign_key="users.id", index=True)
    case_id: Optional[str] = Field(default=None, foreign_key="cases.id", index=True)
    action: str = Field(index=True)
    target_type: str = Field(index=True)
    target_id: str = Field(index=True)
    details: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), index=True)

class Job(SQLModel, table=True):
    __tablename__ = "jobs"

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    type: str = Field(index=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    payload: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    status: JobStatus = Field(
        default=JobStatus.QUEUED,
        sa_column=Column(
            SAEnum(
                JobStatus,
                values_callable=lambda enum_cls: [member.value for member in enum_cls],
                name="jobstatus",
            ),
            nullable=False,
            server_default="queued",
            index=True,
        ),
    )
    attempts: int = Field(default=0)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc), index=True)
    claimed_at: Optional[datetime] = None
    error: Optional[str] = None
    result_status: Optional[str] = Field(default=None, index=True)

    case: Optional[Case] = Relationship(back_populates="jobs")

class Artifact(SQLModel, table=True):
    __tablename__ = "artifacts"

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    evidence_file_id: Optional[str] = Field(
        default=None, foreign_key="evidence_files.id", index=True
    )
    artifact_type: str = Field(index=True)
    content: str
    meta: Dict[str, Any] = Field(default_factory=dict, sa_column=Column(JSON, nullable=False))
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    case: Optional[Case] = Relationship(back_populates="artifacts")

class Message(SQLModel, table=True):
    __tablename__ = "messages"
    __table_args__ = (
        Index("ix_messages_case_evidence", "case_id", "evidence_file_id"),
        Index("ix_messages_case_timestamp", "case_id", "timestamp"),
    )

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    evidence_file_id: Optional[str] = Field(default=None, foreign_key="evidence_files.id")
    
    source: str                                                # whatsapp / telegram / sms / email
    message_id_original: Optional[str] = None                  # original ID from chat export
    sender: Optional[str] = None
    receiver: Optional[str] = None
    timestamp: Optional[datetime] = None
    content: str
    is_media: bool = Field(default=False)
    media_path: Optional[str] = None
    raw_metadata: Optional[Dict[str, Any]] = Field(default=None, sa_column=Column(JSON))

    case: Optional[Case] = Relationship(back_populates="messages")

class Entity(SQLModel, table=True):
    __tablename__ = "entities"
    __table_args__ = (
        Index("ix_entities_case_first_seen", "case_id", "first_seen_at"),
    )

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    
    entity_type: str                                           # person, phone, username, email, location, url, age, school...
    value: str = Field(index=True)
    normalized_value: Optional[str] = None                     # cleaned version
    confidence: Optional[float] = None
    first_seen_at: Optional[datetime] = None
    # Legacy JSON array kept synchronized for transition compatibility; entity_messages is authoritative.
    source_message_ids: Optional[List[str]] = Field(default=None, sa_column=Column(JSON))

    case: Optional[Case] = Relationship(back_populates="entities")


class EntityMessage(SQLModel, table=True):
    """Normalized join table linking entities to source messages within the same case."""
    __tablename__ = "entity_messages"
    __table_args__ = (
        UniqueConstraint("entity_id", "message_id", name="uq_entity_message_entity_msg"),
        Index("ix_entity_messages_case_message", "case_id", "message_id"),
    )

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", ondelete="CASCADE")
    entity_id: str = Field(foreign_key="entities.id", ondelete="CASCADE")
    message_id: str = Field(foreign_key="messages.id", ondelete="CASCADE", index=True)
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

class EntityLink(SQLModel, table=True):
    """Knowledge Graph edges"""
    __tablename__ = "entity_links"

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    
    source_entity_id: str = Field(foreign_key="entities.id")
    target_entity_id: str = Field(foreign_key="entities.id")
    relation_type: str                                         # uses_account, owns_phone, mentioned_in, located_at...
    confidence: Optional[float] = None
    evidence: Optional[str] = None

class Indicator(SQLModel, table=True):
    __tablename__ = "indicators"
    __table_args__ = (
        UniqueConstraint("case_id", "dedup_key", name="uq_indicator_case_dedup"),
        Index("ix_indicators_case_review_priority", "case_id", "review_status", "priority"),
        Index("ix_indicators_case_evidence", "case_id", "evidence_file_id"),
    )

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    evidence_file_id: Optional[str] = Field(
        default=None, foreign_key="evidence_files.id", ondelete="SET NULL"
    )

    indicator_type: str                                        # secrecy_request, intimate_photo_request, platform_migration...
    description: Optional[str] = None
    # Uncalibrated heuristic rule strength (not a statistical probability).
    detection_strength: float = Field(default=0.0)
    strength_band: str = Field(default="low", sa_column_kwargs={"server_default": "low"})
    evidence_completeness: float = Field(
        default=0.0, sa_column_kwargs={"server_default": "0.0"}
    )
    priority: PriorityLevel = Field(
        default=PriorityLevel.LOW,
        sa_column=Column(
            SAEnum(
                PriorityLevel,
                values_callable=lambda enum_cls: [member.value for member in enum_cls],
                name="prioritylevel",
            ),
            nullable=False,
            server_default=PriorityLevel.LOW.value,
        ),
    )
    priority_overridden: bool = Field(
        default=False, sa_column_kwargs={"server_default": sa_false()}
    )
    detector_type: str = Field(default="rule", sa_column_kwargs={"server_default": "rule"})
    detector_meta: Dict[str, Any] = Field(
        default_factory=dict,
        sa_column=Column(JSON, nullable=False, server_default="{}"),
    )
    # Summary/transition JSON list; indicator_messages (and evidence_snapshot when stale) are authoritative.
    evidence_message_ids: Optional[List[str]] = Field(default=None, sa_column=Column(JSON))
    dedup_key: str
    review_status: str = Field(
        default="pending", sa_column_kwargs={"server_default": "pending"}
    )
    reviewed_by: Optional[str] = Field(
        default=None, foreign_key="users.id", ondelete="SET NULL"
    )
    reviewed_at: Optional[datetime] = None
    evidence_stale: bool = Field(
        default=False, sa_column_kwargs={"server_default": sa_false()}
    )
    evidence_stale_at: Optional[datetime] = None
    evidence_snapshot: Optional[Dict[str, Any]] = Field(
        default=None, sa_column=Column(JSON)
    )
    supersedes_indicator_id: Optional[str] = Field(
        default=None, foreign_key="indicators.id", ondelete="SET NULL"
    )
    detected_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))
    model_version: Optional[str] = None

    case: Optional[Case] = Relationship(back_populates="indicators")


class IndicatorMessage(SQLModel, table=True):
    """Normalized join table linking indicators to supporting messages within the same case."""

    __tablename__ = "indicator_messages"
    __table_args__ = (
        UniqueConstraint("indicator_id", "message_id", name="uq_indicator_message_ind_msg"),
        Index("ix_indicator_messages_case_message", "case_id", "message_id"),
    )

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", ondelete="CASCADE")
    indicator_id: str = Field(foreign_key="indicators.id", ondelete="CASCADE")
    message_id: str = Field(foreign_key="messages.id", ondelete="CASCADE", index=True)
    role: str = Field(default="primary", sa_column_kwargs={"server_default": "primary"})
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class FindingReview(SQLModel, table=True):
    """Append-only audit trail of investigator review actions and priority overrides."""

    __tablename__ = "finding_reviews"
    __table_args__ = (
        Index("ix_finding_reviews_indicator_created", "indicator_id", "created_at"),
        Index("ix_finding_reviews_case_created", "case_id", "created_at"),
    )

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", ondelete="RESTRICT")
    indicator_id: str = Field(foreign_key="indicators.id", ondelete="RESTRICT")
    reviewer_id: str = Field(foreign_key="users.id", ondelete="RESTRICT")
    previous_status: str
    new_status: str
    previous_priority: PriorityLevel = Field(
        sa_column=Column(
            SAEnum(
                PriorityLevel,
                values_callable=lambda enum_cls: [member.value for member in enum_cls],
                name="prioritylevel",
            ),
            nullable=False,
        )
    )
    new_priority: PriorityLevel = Field(
        sa_column=Column(
            SAEnum(
                PriorityLevel,
                values_callable=lambda enum_cls: [member.value for member in enum_cls],
                name="prioritylevel",
            ),
            nullable=False,
        )
    )
    notes: Optional[str] = None
    created_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))


class TimelineEvent(SQLModel, table=True):
    __tablename__ = "timeline_events"
    __table_args__ = (
        UniqueConstraint("case_id", "dedup_key", name="uq_timeline_event_case_dedup"),
        Index("ix_timeline_events_case_time", "case_id", "event_time"),
    )

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    evidence_file_id: Optional[str] = Field(
        default=None, foreign_key="evidence_files.id", ondelete="SET NULL"
    )
    source_indicator_id: Optional[str] = Field(
        default=None, foreign_key="indicators.id", ondelete="SET NULL"
    )

    event_time: datetime
    event_type: str                                            # indicator:secrecy_request, ...
    description: str
    related_message_ids: Optional[List[str]] = Field(default=None, sa_column=Column(JSON))
    related_entity_ids: Optional[List[str]] = Field(default=None, sa_column=Column(JSON))
    importance: int = Field(default=1)                         # 1–5
    dedup_key: Optional[str] = None
    updated_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    case: Optional[Case] = Relationship(back_populates="timeline_events")

class Report(SQLModel, table=True):
    __tablename__ = "reports"

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    
    priority: PriorityLevel
    overall_confidence: float
    summary: Optional[str] = None
    indicators_summary: Optional[Dict[str, Any]] = Field(default=None, sa_column=Column(JSON))
    pdf_path: Optional[str] = None
    generated_at: datetime = Field(default_factory=datetime.utcnow)
    generated_by: str = Field(default="ACPIA Report Agent")

    case: Optional[Case] = Relationship(back_populates="reports")