from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Union

from sqlmodel import Session, select

from app.models.database import Job, JobStatus, JobType

MAX_ATTEMPTS = 3

EXTRACTION_STATUS_MAP: Dict[str, Dict[str, str]] = {
    "parse_failed": {
        "code": "parse_failed",
        "job_status": JobStatus.FAILED.value,
        "evidence_status": "parse_failed",
        "label": "Parse failed",
        "severity": "error",
    },
    "extract_ocr_empty": {
        "code": "extract_ocr_empty",
        "job_status": JobStatus.DONE.value,
        "evidence_status": "extract_ocr_empty",
        "label": "OCR extracted no text",
        "severity": "warning",
    },
    "asr_low_conf": {
        "code": "asr_low_conf",
        "job_status": JobStatus.DONE.value,
        "evidence_status": "asr_low_conf",
        "label": "Low ASR confidence",
        "severity": "warning",
    },
    "needs_split_or_reject": {
        "code": "needs_split_or_reject",
        "job_status": JobStatus.FAILED.value,
        "evidence_status": "needs_split_or_reject",
        "label": "Audio exceeds audioMaxSec limit",
        "severity": "error",
    },
    "missing_evidence": {
        "code": "missing_evidence",
        "job_status": JobStatus.FAILED.value,
        "evidence_status": "missing_evidence",
        "label": "Referenced evidence missing",
        "severity": "error",
    },
    "missing_evidence_file": {
        "code": "missing_evidence_file",
        "job_status": JobStatus.FAILED.value,
        "evidence_status": "missing_evidence_file",
        "label": "Stored evidence file missing",
        "severity": "error",
    },
    "invalid_evidence": {
        "code": "invalid_evidence",
        "job_status": JobStatus.FAILED.value,
        "evidence_status": "invalid_evidence",
        "label": "Invalid evidence reference",
        "severity": "error",
    },
    "unsupported_file_type": {
        "code": "unsupported_file_type",
        "job_status": JobStatus.FAILED.value,
        "evidence_status": "unsupported_file_type",
        "label": "No extractor available for file type",
        "severity": "error",
    },
    "failed": {
        "code": "failed",
        "job_status": JobStatus.FAILED.value,
        "evidence_status": "failed",
        "label": "Extraction failed",
        "severity": "error",
    },
}


def get_status_detail(result_status: Optional[str]) -> Optional[Dict[str, str]]:
    """Return mapped status metadata for known extraction failure/warning codes."""
    if not result_status:
        return None
    return EXTRACTION_STATUS_MAP.get(result_status)


def enqueue(
    session: Session,
    *,
    job_type: Union[JobType, str],
    case_id: str,
    payload: Optional[Dict[str, Any]] = None,
    commit: bool = True,
) -> Job:
    """Enqueue a background job in queued state."""
    type_value = job_type.value if isinstance(job_type, JobType) else str(job_type)
    job = Job(
        type=type_value,
        case_id=case_id,
        payload=payload or {},
        status=JobStatus.QUEUED,
        attempts=0,
    )
    session.add(job)
    if commit:
        session.commit()
        session.refresh(job)
    else:
        session.flush()
    return job


def claim_ready(session: Session) -> Optional[Job]:
    """Claim the oldest queued or retryable job using SKIP LOCKED on PostgreSQL."""
    stmt = (
        select(Job)
        .where(Job.status.in_([JobStatus.QUEUED, JobStatus.RETRY]))
        .order_by(Job.created_at.asc(), Job.id.asc())
        .limit(1)
    )
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update(skip_locked=True)

    job = session.exec(stmt).first()
    if job is None:
        return None

    job.status = JobStatus.RUNNING
    job.attempts += 1
    job.claimed_at = datetime.now(timezone.utc)
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def complete_job(session: Session, job: Job) -> Job:
    """Mark a running job as done."""
    job.status = JobStatus.DONE
    job.error = None
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def fail_job(
    session: Session,
    job: Job,
    error_message: str,
    *,
    max_attempts: int = MAX_ATTEMPTS,
) -> Job:
    """Transition a job to retry or failed when max_attempts is reached."""
    job.status = JobStatus.FAILED if job.attempts >= max_attempts else JobStatus.RETRY
    job.error = error_message[:1000]
    session.add(job)
    session.commit()
    session.refresh(job)
    return job


def list_case_jobs(session: Session, case_id: str) -> List[Job]:
    """List jobs for a case ordered newest first."""
    return list(
        session.exec(
            select(Job)
            .where(Job.case_id == case_id)
            .order_by(Job.created_at.desc(), Job.id.desc())
        ).all()
    )
