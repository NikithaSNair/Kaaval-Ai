from datetime import datetime, timezone
from typing import Any, Dict, List, Optional, Union

from sqlmodel import Session, select

from app.models.database import Job, JobStatus, JobType

MAX_ATTEMPTS = 3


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
