import hashlib
import os
import tempfile
from pathlib import Path
from typing import Optional

from fastapi import HTTPException, UploadFile, status
from sqlmodel import Session, select

from app.core.config import settings
from app.models.database import EvidenceFile

CHUNK_SIZE = 64 * 1024  # 64 KiB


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
) -> tuple[EvidenceFile, bool]:
    """Stream an upload in 64 KiB chunks to a temp file, hash SHA-256, and store immutably."""
    base_data_dir = Path(data_dir if data_dir is not None else settings.DATA_DIR)
    max_mb = max_upload_mb if max_upload_mb is not None else settings.MAX_UPLOAD_MB
    max_bytes = max_mb * 1024 * 1024

    evidence_dir = base_data_dir / "evidence" / case_id
    evidence_dir.mkdir(parents=True, exist_ok=True)

    sha256 = hashlib.sha256()
    total_bytes = 0
    tmp_path: Optional[Path] = None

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
        final_path = evidence_dir / sha256_hex

        existing = session.exec(
            select(EvidenceFile).where(
                EvidenceFile.case_id == case_id,
                EvidenceFile.sha256_hash == sha256_hex,
            )
        ).first()

        if final_path.exists():
            # Blob already present on disk for this case; discard temp file without modifying 0444 blob.
            tmp_path.unlink(missing_ok=True)
            tmp_path = None
        else:
            os.chmod(tmp_path, 0o444)
            os.replace(tmp_path, final_path)
            tmp_path = None

        original_filename = upload_file.filename or "unnamed"
        suffix = Path(original_filename).suffix.lstrip(".").lower()
        file_type = suffix or "bin"

        evidence = EvidenceFile(
            case_id=case_id,
            original_filename=original_filename,
            stored_path=str(final_path),
            file_type=file_type,
            mime_type=upload_file.content_type,
            file_size=total_bytes,
            sha256_hash=sha256_hex,
            source_label=source_label,
            uploader_id=uploader_id,
            parent_evidence_id=parent_evidence_id,
            kind=kind,
        )
        session.add(evidence)
        session.commit()
        session.refresh(evidence)
        return evidence, existing is not None
    except Exception:
        if tmp_path is not None:
            tmp_path.unlink(missing_ok=True)
        raise
