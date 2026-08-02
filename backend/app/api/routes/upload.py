from fastapi import APIRouter, UploadFile, File, Depends, HTTPException
from sqlmodel import Session
import hashlib
import os
from app.core.database import get_session
from app.core.config import settings
from app.models.database import EvidenceFile

router = APIRouter(prefix="/evidence", tags=["Evidence Upload"])

@router.post("/upload/{case_id}")
async def upload_evidence(
    case_id: str, 
    file: UploadFile = File(...), 
    session: Session = Depends(get_session)
):
    os.makedirs(settings.UPLOAD_DIR, exist_ok=True)
    file_path = os.path.join(settings.UPLOAD_DIR, file.filename)
    
    sha256_hash = hashlib.sha256()
    
    with open(file_path, "wb") as f:
        contents = await file.read()
        sha256_hash.update(contents)
        f.write(contents)
        
    evidence = EvidenceFile(
        case_id=case_id,
        original_filename=file.filename,
        stored_path=file_path,
        file_type=file.filename.split(".")[-1],
        sha256_hash=sha256_hash.hexdigest(),
        file_size=len(contents)
    )
    
    session.add(evidence)
    session.commit()
    session.refresh(evidence)
    
    return {"status": "success", "evidence_id": evidence.id, "hash": evidence.sha256_hash}