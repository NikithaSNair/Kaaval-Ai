from typing import Optional

from fastapi import APIRouter, Depends, File, Form, HTTPException, UploadFile, status
from pydantic import BaseModel
from sqlmodel import Session, select

from app.core.database import get_session
from app.core.security import current_user
from app.models.database import Case, CaseMember, User, UserRole
from app.services.ingest import ingest_evidence_stream

router = APIRouter(prefix="/cases", tags=["Evidence Upload"])

_ALLOWED_UPLOAD_ROLES = {UserRole.INVESTIGATOR.value, UserRole.ADMIN.value}


class EvidenceUploadResponse(BaseModel):
    evidence_id: str
    case_id: str
    original_filename: str
    stored_path: str
    sha256_hash: str
    file_size: int
    deduplicated: bool
    source_label: Optional[str] = None
    uploader_id: Optional[str] = None
    parent_evidence_id: Optional[str] = None
    kind: Optional[str] = None
    processing_status: str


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


@router.post(
    "/{case_id}/evidence",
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
    evidence, deduplicated = await ingest_evidence_stream(
        session=session,
        case_id=case.id,
        upload_file=file,
        uploader_id=user.id,
        source_label=source_label,
        parent_evidence_id=parent_evidence_id,
        kind=kind,
    )
    return EvidenceUploadResponse(
        evidence_id=evidence.id,
        case_id=evidence.case_id,
        original_filename=evidence.original_filename,
        stored_path=evidence.stored_path,
        sha256_hash=evidence.sha256_hash,
        file_size=evidence.file_size or 0,
        deduplicated=deduplicated,
        source_label=evidence.source_label,
        uploader_id=evidence.uploader_id,
        parent_evidence_id=evidence.parent_evidence_id,
        kind=evidence.kind,
        processing_status=evidence.processing_status,
    )
