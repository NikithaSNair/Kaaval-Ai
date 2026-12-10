import hashlib
import os
import shutil
import tempfile
from pathlib import Path
from typing import List, Optional, Tuple

from fastapi import HTTPException, UploadFile, status
from sqlmodel import Session, select

from app.core.config import settings
from app.models.database import EvidenceFile
from app.services.custody import audit
from app.services.filetypes import ExtractedZipMember, detect_file_type, safe_unzip

CHUNK_SIZE = 64 * 1024  # 64 KiB


def _hash_file(file_path: Path) -> Tuple[str, int]:
    sha256 = hashlib.sha256()
    total_bytes = 0
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(CHUNK_SIZE)
            if not chunk:
                break
            total_bytes += len(chunk)
            sha256.update(chunk)
    return sha256.hexdigest(), total_bytes


def _store_validated_file(
    *,
    session: Session,
    case_id: str,
    evidence_dir: Path,
    source_path: Path,
    sha256_hex: str,
    file_size: int,
    original_filename: str,
    file_type: str,
    mime_type: Optional[str],
    uploader_id: str,
    source_label: Optional[str],
    parent_evidence_id: Optional[str],
    kind: Optional[str],
) -> Tuple[EvidenceFile, bool]:
    """Store a validated temp file immutably at <case_id>/<sha256> and create an EvidenceFile row."""
    final_path = evidence_dir / sha256_hex
    existing = session.exec(
        select(EvidenceFile).where(
            EvidenceFile.case_id == case_id,
            EvidenceFile.sha256_hash == sha256_hex,
        )
    ).first()

    if final_path.exists():
        source_path.unlink(missing_ok=True)
    else:
        os.chmod(source_path, 0o444)
        os.replace(source_path, final_path)

    evidence = EvidenceFile(
        case_id=case_id,
        original_filename=original_filename,
        stored_path=str(final_path),
        file_type=file_type,
        mime_type=mime_type,
        file_size=file_size,
        sha256_hash=sha256_hex,
        source_label=source_label,
        uploader_id=uploader_id,
        parent_evidence_id=parent_evidence_id,
        kind=kind,
    )
    session.add(evidence)
    session.flush()
    return evidence, existing is not None


def _ingest_zip_members(
    *,
    session: Session,
    case_id: str,
    evidence_dir: Path,
    members: List[ExtractedZipMember],
    parent_evidence_id: str,
    uploader_id: str,
    source_label: Optional[str],
    kind: Optional[str],
) -> List[Tuple[EvidenceFile, bool]]:
    ingested: List[Tuple[EvidenceFile, bool]] = []
    for member in members:
        member_sha256, member_size = _hash_file(member.temp_path)
        child_ev, child_dedup = _store_validated_file(
            session=session,
            case_id=case_id,
            evidence_dir=evidence_dir,
            source_path=member.temp_path,
            sha256_hex=member_sha256,
            file_size=member_size,
            original_filename=member.original_filename,
            file_type=member.detected_type,
            mime_type=member.mime_type,
            uploader_id=uploader_id,
            source_label=source_label,
            parent_evidence_id=parent_evidence_id,
            kind=kind,
        )
        ingested.append((child_ev, child_dedup))
        if member.children:
            ingested.extend(
                _ingest_zip_members(
                    session=session,
                    case_id=case_id,
                    evidence_dir=evidence_dir,
                    members=member.children,
                    parent_evidence_id=child_ev.id,
                    uploader_id=uploader_id,
                    source_label=source_label,
                    kind=kind,
                )
            )
    return ingested


async def ingest_evidence_stream(
    *,
    session: Session,
    case_id: str,
    upload_file: UploadFile,
    uploader_id: str,
    source_label: Optional[str] = None,
    parent_evidence_id: Optional[str] = None,
    kind: Optional[str] = None,
    data_dir: Optional[str] = None,
    max_upload_mb: Optional[int] = None,
) -> Tuple[EvidenceFile, bool, List[Tuple[EvidenceFile, bool]]]:
    """Stream an upload in 64 KiB chunks, validate signature/ZIP safety, and store immutably."""
    base_data_dir = Path(data_dir if data_dir is not None else settings.DATA_DIR)
    max_mb = max_upload_mb if max_upload_mb is not None else settings.MAX_UPLOAD_MB
    max_bytes = max_mb * 1024 * 1024

    evidence_dir = base_data_dir / "evidence" / case_id
    evidence_dir.mkdir(parents=True, exist_ok=True)

    original_filename = upload_file.filename or "unnamed"
    sha256 = hashlib.sha256()
    total_bytes = 0
    tmp_path: Optional[Path] = None
    staging_root: Optional[Path] = None

    try:
        with tempfile.NamedTemporaryFile(
            dir=evidence_dir, prefix=".tmp_", delete=False
        ) as tmp_file:
            tmp_path = Path(tmp_file.name)
            while True:
                chunk = await upload_file.read(CHUNK_SIZE)
                if not chunk:
                    break
                total_bytes += len(chunk)
                if total_bytes > max_bytes:
                    raise HTTPException(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"Upload exceeds maximum allowed size of {max_mb} MB",
                    )
                sha256.update(chunk)
                tmp_file.write(chunk)

        sha256_hex = sha256.hexdigest()

        try:
            detected_type, detected_mime = detect_file_type(tmp_path)
        except HTTPException as exc:
            audit(
                session,
                actor_id=uploader_id,
                case_id=case_id,
                action="REJECT_UNSUPPORTED_TYPE",
                target_type="evidence_upload",
                target_id=sha256_hex,
                details={
                    "original_filename": original_filename,
                    "reason": exc.detail,
                },
                commit=True,
            )
            raise

        extracted_members = []
        if detected_type == "zip":
            try:
                extracted_members, staging_root = safe_unzip(
                    tmp_path, work_dir=evidence_dir
                )
            except HTTPException as exc:
                audit(
                    session,
                    actor_id=uploader_id,
                    case_id=case_id,
                    action="REJECT_UNSAFE_ZIP",
                    target_type="evidence_upload",
                    target_id=sha256_hex,
                    details={
                        "original_filename": original_filename,
                        "reason": exc.detail,
                    },
                    commit=True,
                )
                raise

        evidence, deduplicated = _store_validated_file(
            session=session,
            case_id=case_id,
            evidence_dir=evidence_dir,
            source_path=tmp_path,
            sha256_hex=sha256_hex,
            file_size=total_bytes,
            original_filename=original_filename,
            file_type=detected_type,
            mime_type=detected_mime or upload_file.content_type,
            uploader_id=uploader_id,
            source_label=source_label,
            parent_evidence_id=parent_evidence_id,
            kind=kind,
        )
        tmp_path = None

        children: List[Tuple[EvidenceFile, bool]] = []
        if extracted_members:
            children = _ingest_zip_members(
                session=session,
                case_id=case_id,
                evidence_dir=evidence_dir,
                members=extracted_members,
                parent_evidence_id=evidence.id,
                uploader_id=uploader_id,
                source_label=source_label,
                kind=kind,
            )

        session.commit()
        session.refresh(evidence)
        for child_ev, _ in children:
            session.refresh(child_ev)
        return evidence, deduplicated, children
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
    finally:
        if staging_root is not None:
            shutil.rmtree(staging_root, ignore_errors=True)
