from sqlmodel import SQLModel, Field, Relationship, Column, JSON
from sqlalchemy import Enum as SAEnum, UniqueConstraint, false as sa_false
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

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    
    entity_type: str                                           # person, phone, username, email, location, url, age, school...
    value: str = Field(index=True)
    normalized_value: Optional[str] = None                     # cleaned version
    confidence: Optional[float] = None
    first_seen_at: Optional[datetime] = None
    source_message_ids: Optional[List[str]] = Field(default=None, sa_column=Column(JSON))

    case: Optional[Case] = Relationship(back_populates="entities")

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

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    
    indicator_type: str                                        # asked_age, secrecy_request, photo_request, platform_migration, emotional_manipulation...
    description: Optional[str] = None
    confidence: float
    evidence_message_ids: List[str] = Field(sa_column=Column(JSON))
    detected_at: datetime = Field(default_factory=datetime.utcnow)
    model_version: Optional[str] = None

    case: Optional[Case] = Relationship(back_populates="indicators")

class TimelineEvent(SQLModel, table=True):
    __tablename__ = "timeline_events"

    id: Optional[str] = Field(default_factory=lambda: str(uuid.uuid4()), primary_key=True)
    case_id: str = Field(foreign_key="cases.id", index=True)
    
    event_time: datetime
    event_type: str                                            # first_contact, age_inquiry, secrecy_request, photo_request, meeting_planned...
    description: str
    related_message_ids: Optional[List[str]] = Field(default=None, sa_column=Column(JSON))
    related_entity_ids: Optional[List[str]] = Field(default=None, sa_column=Column(JSON))
    importance: int = Field(default=1)                         # 1–5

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