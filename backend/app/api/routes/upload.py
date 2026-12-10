from datetime import datetime
from typing import Any, Dict, List, Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel, ConfigDict
from sqlmodel import Session, select

from app.core.database import get_session
from app.core.security import current_user
from app.models.database import Case, CaseMember, EvidenceFile, JobType, User, UserRole
from app.services.custody import (
    append_custody,
    audit,
    get_custody_events,
    verify_custody_chain,
)
from app.services.ingest import ingest_evidence_stream
from app.services.jobs import enqueue

router = APIRouter(tags=["Evidence Upload"])

_ALLOWED_UPLOAD_ROLES = {UserRole.INVESTIGATOR.value, UserRole.ADMIN.value}


class EvidenceUploadResponse(BaseModel):
    evidence_id: str
    case_id: str
    original_filename: str
    stored_path: str
    sha256_hash: str
    file_size: int
    deduplicated: bool
    file_type: Optional[str] = None
    source_label: Optional[str] = None
    uploader_id: Optional[str] = None
    parent_evidence_id: Optional[str] = None
    kind: Optional[str] = None
    processing_status: str
    children: List["EvidenceUploadResponse"] = []


EvidenceUploadResponse.model_rebuild()


class CustodyEventRead(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: str
    evidence_id: str
    seq: int
    action: str
    actor_id: Optional[str] = None
    details: Dict[str, Any]
    prev_hash: str
    event_hash: str
    timestamp: datetime


class CustodyVerifyResponse(BaseModel):
    valid: bool
    evidence_id: str
    event_count: int
    head_hash: Optional[str] = None
    failed_event_id: Optional[str] = None
    failed_seq: Optional[int] = None


def _require_upload_member(
    case_id: str,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> tuple[Case, User]:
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
    member_role = (
        membership.role.value if isinstance(membership.role, UserRole) else str(membership.role)
    )
    if member_role not in _ALLOWED_UPLOAD_ROLES:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Investigator or admin membership required",
        )
    return case, user


def _require_evidence_member(
    evidence_id: str,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> EvidenceFile:
    evidence = session.get(EvidenceFile, evidence_id)
    if evidence is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Evidence not found",
        )
    membership = session.exec(
        select(CaseMember).where(
            CaseMember.case_id == evidence.case_id,
            CaseMember.user_id == user.id,
        )
    ).first()
    if membership is None:
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail="Case membership required",
        )
    return evidence


def _record_custody_and_audit(
    session: Session,
    *,
    evidence: EvidenceFile,
    deduplicated: bool,
    actor_id: str,
    case_id: str,
) -> None:
    custody_action = "SUBMIT_DUPLICATE_LINK" if deduplicated else "SUBMIT_NEW"
    custody_details: Dict[str, Any] = {
        "sha256_hash": evidence.sha256_hash,
        "file_size": evidence.file_size or 0,
        "original_filename": evidence.original_filename,
        "deduplicated": deduplicated,
        "file_type": evidence.file_type,
        "kind": evidence.kind,
        "source_label": evidence.source_label,
    }
    append_custody(
        session,
        evidence_id=evidence.id,
        action=custody_action,
        actor_id=actor_id,
        details=custody_details,
        commit=False,
    )
    audit(
        session,
        actor_id=actor_id,
        case_id=case_id,
        action=custody_action,
        target_type="evidence_file",
        target_id=evidence.id,
        details=custody_details,
        commit=False,
    )


def _to_upload_response(
    evidence: EvidenceFile,
    deduplicated: bool,
    children: Optional[List[EvidenceUploadResponse]] = None,
) -> EvidenceUploadResponse:
    return EvidenceUploadResponse(
        evidence_id=evidence.id,
        case_id=evidence.case_id,
        original_filename=evidence.original_filename,
        stored_path=evidence.stored_path,
        sha256_hash=evidence.sha256_hash,
        file_size=evidence.file_size or 0,
        deduplicated=deduplicated,
        file_type=evidence.file_type,
        source_label=evidence.source_label,
        uploader_id=evidence.uploader_id,
        parent_evidence_id=evidence.parent_evidence_id,
        kind=evidence.kind,
        processing_status=evidence.processing_status,
        children=children or [],
    )


@router.post(
    "/cases/{case_id}/evidence",
    response_model=EvidenceUploadResponse,
    status_code=status.HTTP_201_CREATED,
)
async def upload_evidence(
    case_id: str,
    file: UploadFile = File(...),
    source_label: Optional[str] = Form(default=None),
    parent_evidence_id: Optional[str] = Form(default=None),
    kind: Optional[str] = Form(default=None),
    case_and_user: tuple[Case, User] = Depends(_require_upload_member),
    session: Session = Depends(get_session),
) -> EvidenceUploadResponse:
    case, user = case_and_user
    evidence, deduplicated, children = await ingest_evidence_stream(
        session=session,
        case_id=case.id,
        upload_file=file,
        uploader_id=user.id,
        source_label=source_label,
        parent_evidence_id=parent_evidence_id,
        kind=kind,
    )

    _record_custody_and_audit(
        session,
        evidence=evidence,
        deduplicated=deduplicated,
        actor_id=user.id,
        case_id=case.id,
    )
    if evidence.file_type != "zip":
        enqueue(
            session,
            job_type=JobType.EXTRACT,
            case_id=case.id,
            payload={"evidence_id": evidence.id, "file_type": evidence.file_type},
            commit=False,
        )

    child_responses: List[EvidenceUploadResponse] = []
    for child_ev, child_dedup in children:
        _record_custody_and_audit(
            session,
            evidence=child_ev,
            deduplicated=child_dedup,
            actor_id=user.id,
            case_id=case.id,
        )
        if child_ev.file_type != "zip":
            enqueue(
                session,
                job_type=JobType.EXTRACT,
                case_id=case.id,
                payload={"evidence_id": child_ev.id, "file_type": child_ev.file_type},
                commit=False,
            )
        child_responses.append(_to_upload_response(child_ev, child_dedup))

    session.commit()
    return _to_upload_response(evidence, deduplicated, child_responses)


@router.get("/evidence/{evidence_id}/custody", response_model=List[CustodyEventRead])
def list_evidence_custody(
    evidence: EvidenceFile = Depends(_require_evidence_member),
    session: Session = Depends(get_session),
) -> List[CustodyEventRead]:
    events = get_custody_events(session, evidence.id)
    return [CustodyEventRead.model_validate(event) for event in events]


@router.get("/evidence/{evidence_id}/custody/verify", response_model=CustodyVerifyResponse)
def verify_evidence_custody(
    evidence: EvidenceFile = Depends(_require_evidence_member),
    session: Session = Depends(get_session),
) -> CustodyVerifyResponse:
    result = verify_custody_chain(session, evidence.id)
    return CustodyVerifyResponse(**result)
