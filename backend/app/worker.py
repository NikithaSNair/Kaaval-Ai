import logging
import signal
import time
from pathlib import Path
from typing import Callable, Dict, Optional

from sqlmodel import Session

from app.core.database import engine
from app.models.database import Case, EvidenceFile, Job, JobType
from app.services.custody import append_custody
from app.services.extract.whatsapp import extract_whatsapp_file
from app.services.jobs import MAX_ATTEMPTS, claim_ready, complete_job, fail_job

logger = logging.getLogger("kaaval.worker")

JobHandler = Callable[[Session, Job], None]


def handle_extract(session: Session, job: Job) -> None:
    """Extract structured artifacts from an uploaded EvidenceFile."""
    evidence_id = (job.payload or {}).get("evidence_id")
    if not evidence_id:
        return

    evidence = session.get(EvidenceFile, evidence_id)
    if evidence is None:
        logger.info("Skipping EXTRACT for missing evidence_id=%s job=%s", evidence_id, job.id)
        return

    case = session.get(Case, evidence.case_id)
    if case is None:
        raise ValueError(f"Missing case for evidence_id={evidence_id}")

    evidence.processing_status = "processing"
    session.add(evidence)
    session.flush()

    if evidence.file_type == "txt":
        date_order = (case.settings or {}).get("dateOrder", "dd/mm")
        tz_name = case.tz or "Asia/Kolkata"
        messages = extract_whatsapp_file(
            session,
            case_id=case.id,
            evidence_file_id=evidence.id,
            file_path=Path(evidence.stored_path),
            date_order=date_order,
            tz_name=tz_name,
        )
        append_custody(
            session,
            evidence_id=evidence.id,
            action="EXTRACT_COMPLETE",
            actor_id=None,
            details={"parser": "whatsapp", "message_count": len(messages)},
            commit=False,
        )
        logger.info(
            "Extracted WhatsApp messages count=%s evidence=%s case=%s",
            len(messages),
            evidence.id,
            case.id,
        )

    evidence.processing_status = "completed"
    session.add(evidence)
    session.flush()


def handle_analyze_case(session: Session, job: Job) -> None:
    """Stub handler for case analysis."""
    logger.info("Stub ANALYZE_CASE job=%s case=%s", job.id, job.case_id)


def handle_reanalyze_lead(session: Session, job: Job) -> None:
    """Stub handler for lead reanalysis."""
    logger.info("Stub REANALYZE_LEAD job=%s case=%s", job.id, job.case_id)


def handle_build_report(session: Session, job: Job) -> None:
    """Stub handler for report generation."""
    logger.info("Stub BUILD_REPORT job=%s case=%s", job.id, job.case_id)


HANDLERS: Dict[str, JobHandler] = {
    JobType.EXTRACT.value: handle_extract,
    JobType.ANALYZE_CASE.value: handle_analyze_case,
    JobType.REANALYZE_LEAD.value: handle_reanalyze_lead,
    JobType.BUILD_REPORT.value: handle_build_report,
}


def run_once(
    session: Session,
    *,
    handlers: Optional[Dict[str, JobHandler]] = None,
    max_attempts: int = MAX_ATTEMPTS,
) -> Optional[Job]:
    """Claim and execute a single ready job, updating status to done/retry/failed."""
    job = claim_ready(session)
    if job is None:
        return None

    job_id = job.id
    registry = handlers if handlers is not None else HANDLERS
    handler = registry.get(job.type)
    if handler is None:
        return fail_job(
            session,
            job,
            f"Unknown job type: {job.type}",
            max_attempts=max_attempts,
        )

    try:
        logger.info(
            "Running job=%s type=%s case=%s attempt=%s",
            job.id,
            job.type,
            job.case_id,
            job.attempts,
        )
        handler(session, job)
        return complete_job(session, job)
    except Exception as exc:
        session.rollback()
        refreshed = session.get(Job, job_id)
        if refreshed is None:
            return None
        error_summary = f"{type(exc).__name__}: {exc}"
        logger.warning(
            "Job failed job=%s type=%s case=%s attempt=%s error=%s",
            refreshed.id,
            refreshed.type,
            refreshed.case_id,
            refreshed.attempts,
            type(exc).__name__,
        )
        return fail_job(session, refreshed, error_summary, max_attempts=max_attempts)


def run_loop(
    *,
    poll_interval: float = 2.0,
    max_iterations: Optional[int] = None,
) -> None:
    """Poll the job queue and process jobs until stopped."""
    running = True

    def _stop_handler(signum: int, frame: object) -> None:
        nonlocal running
        running = False

    signal.signal(signal.SIGINT, _stop_handler)
    signal.signal(signal.SIGTERM, _stop_handler)

    iterations = 0
    while running:
        with Session(engine) as session:
            processed = run_once(session)
        iterations += 1
        if max_iterations is not None and iterations >= max_iterations:
            break
        if processed is None and running:
            time.sleep(poll_interval)


if __name__ == "__main__":
    logging.basicConfig(level=logging.INFO)
    run_loop()
