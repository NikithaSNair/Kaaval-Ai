import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, HTTPException, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import text
from sqlalchemy.exc import IntegrityError, OperationalError
from sqlmodel import Session, select

from app.core.database import get_session
from app.core.security import current_user, require_role
from app.models.database import (
    Case,
    CaseMember,
    DataClass,
    EvidenceFile,
    Job,
    JobStatus,
    JobType,
    User,
    UserRole,
    default_case_settings,
)
from app.services.jobs import enqueue, get_status_detail, list_case_jobs

router = APIRouter(prefix="/cases", tags=["Cases"])


class CaseSettings(BaseModel):
    dateOrder: str = "dd/mm"
    ocrLangs: str = "eng"
    audioMaxSec: int = 300
    windowN: int = 10
    windowStep: int = 5


class CaseCreate(BaseModel):
    title: Optional[str] = None
    description: Optional[str] = None
    data_class: DataClass = DataClass.UNKNOWN
    tz: str = "Asia/Kolkata"
    settings: CaseSettings = Field(default_factory=CaseSettings)


class CaseRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    case_number: str
    title: Optional[str] = None
    description: Optional[str] = None
    status: str
    data_class: DataClass
    tz: str
    settings: Dict[str, Any]
    created_at: datetime
    updated_at: datetime
    created_by: Optional[str] = None


class JobRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    type: str
    case_id: str
    payload: Dict[str, Any]
    status: JobStatus
    attempts: int
    created_at: datetime
    claimed_at: Optional[datetime] = None
    error: Optional[str] = None
    result_status: Optional[str] = None
    status_detail: Optional[Dict[str, str]] = None


def _to_job_read(session: Session, job: Job) -> JobRead:
    result_status = job.result_status
    if result_status is None and job.payload:
        evidence_id = job.payload.get("evidence_id")
        if evidence_id:
            ev = session.get(EvidenceFile, evidence_id)
            if ev is not None and ev.processing_status not in ("pending", "processing"):
                result_status = ev.processing_status
    return JobRead(
        id=job.id,
        type=job.type,
        case_id=job.case_id,
        payload=job.payload,
        status=job.status,
        attempts=job.attempts,
        created_at=job.created_at,
        claimed_at=job.claimed_at,
        error=job.error,
        result_status=result_status,
        status_detail=get_status_detail(result_status),
    )


_MAX_CASE_CREATE_RETRIES = 5


def _is_case_number_conflict(exc: IntegrityError) -> bool:
    """Return True only when IntegrityError is caused by Case.case_number uniqueness."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name in {"ix_cases_case_number", "cases_case_number_key"}:
        return True
    msg = str(orig or exc).lower()
    if "ix_cases_case_number" in msg or "cases_case_number_key" in msg:
        return True
    if "unique constraint failed" in msg and "cases.case_number" in msg:
        return True
    if "duplicate key value violates unique constraint" in msg and "case_number" in msg:
        return True
    return False


def _next_case_number(session: Session) -> str:
    year = datetime.now(timezone.utc).year
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        lock_key = 0x4B4141560000 + year
        session.execute(text("SELECT pg_advisory_xact_lock(:key)"), {"key": lock_key})

    prefix = f"KAAVAL-{year}-"
    existing = session.exec(
        select(Case.case_number).where(Case.case_number.like(f"{prefix}%"))
    ).all()
    max_seq = 0
    for case_num in existing:
        suffix = case_num[len(prefix) :]
        if suffix.isdigit():
            max_seq = max(max_seq, int(suffix))
    return f"{prefix}{max_seq + 1:03d}"


def require_case_member(
    case_id: str,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> Case:
    """Verify the case exists and the authenticated user is a member of it."""
    case = session.get(Case, case_id)
    if case is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Case not found",
        )
    membership = session.exec(
        select(CaseMember).where(
            CaseMember.case_id == case_id,
            CaseMember.user_id == user.id,
        )
    ).first()
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Case membership required",
        )
    return case


@router.post("/", response_model=CaseRead, status_code=status.HTTP_201_CREATED)
def create_case(
    payload: CaseCreate,
    user: User = Depends(require_role(UserRole.ADMIN, UserRole.INVESTIGATOR)),
    session: Session = Depends(get_session),
) -> CaseRead:
    user_id = user.id
    user_role = user.role
    merged_settings = {**default_case_settings(), **payload.settings.model_dump()}

    for attempt in range(_MAX_CASE_CREATE_RETRIES):
        case = Case(
            case_number=_next_case_number(session),
            title=payload.title,
            description=payload.description,
            data_class=payload.data_class,
            tz=payload.tz,
            settings=merged_settings,
            created_by=user_id,
        )
        try:
            session.add(case)
            session.flush()

            member = CaseMember(
                case_id=case.id,
                user_id=user_id,
                role=user_role,
            )
            session.add(member)
            session.commit()
            session.refresh(case)
            return CaseRead.model_validate(case)
        except IntegrityError as exc:
            session.rollback()
            if not _is_case_number_conflict(exc):
                raise
        except OperationalError as exc:
            session.rollback()
            if "locked" not in str(exc).lower() or attempt >= _MAX_CASE_CREATE_RETRIES - 1:
                raise
            time.sleep(0.02 * (attempt + 1))

    raise HTTPException(
        status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
        detail="Unable to allocate unique case number; please retry.",
    )


@router.get("/", response_model=List[CaseRead])
def list_cases(
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> List[CaseRead]:
    cases = session.exec(
        select(Case)
        .join(CaseMember, CaseMember.case_id == Case.id)
        .where(CaseMember.user_id == user.id)
    ).all()
    return [CaseRead.model_validate(case) for case in cases]


@router.get("/{case_id}", response_model=CaseRead)
def get_case(case: Case = Depends(require_case_member)) -> CaseRead:
    return CaseRead.model_validate(case)


def _require_case_investigator_or_admin(
    case_id: str,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> tuple[Case, User]:
    case = require_case_member(case_id=case_id, user=user, session=session)
    membership = session.exec(
        select(CaseMember).where(
            CaseMember.case_id == case_id,
            CaseMember.user_id == user.id,
        )
    ).one()
    role_val = (
        membership.role.value if isinstance(membership.role, UserRole) else str(membership.role)
    )
    if role_val not in {UserRole.ADMIN.value, UserRole.INVESTIGATOR.value}:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Investigator or admin membership required",
        )
    return case, user


@router.post("/{case_id}/analyze", response_model=JobRead, status_code=status.HTTP_202_ACCEPTED)
def analyze_case(
    case_and_user: tuple[Case, User] = Depends(_require_case_investigator_or_admin),
    session: Session = Depends(get_session),
) -> JobRead:
    case, user = case_and_user
    job = enqueue(
        session,
        job_type=JobType.ANALYZE_CASE,
        case_id=case.id,
        payload={"requested_by": user.id},
    )
    return _to_job_read(session, job)


@router.get("/{case_id}/jobs", response_model=List[JobRead])
def get_case_jobs(
    case: Case = Depends(require_case_member),
    session: Session = Depends(get_session),
) -> List[JobRead]:
    jobs = list_case_jobs(session, case.id)
    return [_to_job_read(session, job) for job in jobs]
