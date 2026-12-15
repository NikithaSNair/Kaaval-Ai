import logging
import signal
import time
from pathlib import Path
from typing import Callable, Dict, Optional
from sqlmodel import Session

from app.core.database import engine
from app.models.database import Case, EvidenceFile, Job, JobStatus, JobType
from app.services.analysis import extract_case_entities
from app.services.custody import append_custody
from app.services.extract.audio import AUDIO_EXTENSIONS, extract_audio_file
from app.services.extract.whatsapp import extract_whatsapp_file
from app.services.intelligence import analyze_case_intelligence
from app.services.jobs import (
    EXTRACTION_STATUS_MAP,
    MAX_ATTEMPTS,
    claim_ready,
    complete_job,
    fail_job,
)

logger = logging.getLogger("kaaval.worker")

JobHandler = Callable[[Session, Job], None]


class TerminalExtractStatus(Exception):
    """Raised when extraction reaches a non-retryable terminal status."""

    def __init__(self, status_code: str, message: str) -> None:
        super().__init__(message)
        self.status_code = status_code
        self.message = message


def handle_extract(session: Session, job: Job) -> None:
    """Extract structured artifacts from an uploaded EvidenceFile."""
    evidence_id = (job.payload or {}).get("evidence_id")
    if not isinstance(evidence_id, str) or not evidence_id.strip():
        logger.warning("EXTRACT failed: missing evidence_id job=%s", job.id)
        raise TerminalExtractStatus(
            "missing_evidence",
            f"EXTRACT job missing valid evidence_id (job={job.id})",
        )
    evidence_id = evidence_id.strip()

    evidence = session.get(EvidenceFile, evidence_id)
    if evidence is None:
        logger.warning("EXTRACT failed: missing evidence_id=%s job=%s", evidence_id, job.id)
        raise TerminalExtractStatus(
            "missing_evidence",
            f"EvidenceFile not found for evidence_id={evidence_id}",
        )

    if not job.case_id or evidence.case_id != job.case_id:
        logger.warning(
            "EXTRACT failed: case mismatch job_case=%s evidence_case=%s evidence=%s",
            job.case_id,
            evidence.case_id,
            evidence.id,
        )
        raise TerminalExtractStatus(
            "invalid_evidence",
            f"EvidenceFile case mismatch for evidence_id={evidence.id}",
        )

    case = session.get(Case, evidence.case_id)
    if case is None:
        raise TerminalExtractStatus(
            "invalid_evidence",
            f"Missing case for evidence_id={evidence.id}",
        )

    stored_path = Path(evidence.stored_path) if evidence.stored_path else None
    if stored_path is None or not stored_path.is_file():
        logger.warning(
            "EXTRACT failed: missing stored file evidence=%s job=%s",
            evidence.id,
            job.id,
        )
        raise TerminalExtractStatus(
            "missing_evidence_file",
            f"Stored evidence file not found on disk for evidence_id={evidence.id}",
        )

    evidence.processing_status = "processing"
    session.add(evidence)
    session.flush()

    final_status = "completed"

    if evidence.file_type == "txt":
        date_order = (case.settings or {}).get("dateOrder", "dd/mm")
        tz_name = case.tz or "Asia/Kolkata"
        try:
            messages = extract_whatsapp_file(
                session,
                case_id=case.id,
                evidence_file_id=evidence.id,
                file_path=stored_path,
                date_order=date_order,
                tz_name=tz_name,
            )
        except (ValueError, UnicodeDecodeError) as exc:
            raise TerminalExtractStatus("parse_failed", str(exc)) from exc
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
    elif evidence.file_type in AUDIO_EXTENSIONS:
        audio_max_sec = int((case.settings or {}).get("audioMaxSec", 300))
        asr_status, artifacts = extract_audio_file(
            session,
            case_id=case.id,
            evidence_file_id=evidence.id,
            file_path=stored_path,
            file_type=evidence.file_type,
            audio_max_sec=audio_max_sec,
        )
        if asr_status == "needs_split_or_reject":
            append_custody(
                session,
                evidence_id=evidence.id,
                action="AUDIO_REJECTED_TOO_LONG",
                actor_id=None,
                details={"audio_max_sec": audio_max_sec},
                commit=False,
            )
            raise TerminalExtractStatus(
                "needs_split_or_reject",
                f"Audio duration exceeds audioMaxSec ({audio_max_sec}s)",
            )
        final_status = asr_status
        append_custody(
            session,
            evidence_id=evidence.id,
            action="EXTRACT_COMPLETE",
            actor_id=None,
            details={
                "parser": "faster_whisper",
                "segment_count": len(artifacts),
                "status": final_status,
            },
            commit=False,
        )
        logger.info(
            "Extracted audio segments count=%s status=%s evidence=%s case=%s",
            len(artifacts),
            final_status,
            evidence.id,
            case.id,
        )
    else:
        raise TerminalExtractStatus(
            "unsupported_file_type",
            f"No extractor available for file_type={evidence.file_type}",
        )

    evidence.processing_status = final_status
    job.result_status = final_status
    session.add(evidence)
    session.add(job)
    session.flush()


def handle_analyze_case(session: Session, job: Job) -> None:
    """Run deterministic entity extraction and behavioral intelligence for a case."""
    if not job.case_id:
        raise ValueError(f"ANALYZE_CASE job has no case_id: {job.id}")

    entity_count = extract_case_entities(session, job.case_id)
    session.commit()

    payload = job.payload or {}
    raw_ev_id = payload.get("evidence_id")
    target_evidence_id = (
        raw_ev_id.strip() if isinstance(raw_ev_id, str) and raw_ev_id.strip() else None
    )

    stats = analyze_case_intelligence(
        session,
        job.case_id,
        evidence_id=target_evidence_id,
        commit_per_evidence=True,
    )

    job.result_status = (
        "no_entities"
        if (entity_count == 0 and stats["findings_total"] == 0)
        else "completed"
    )
    session.add(job)

    logger.info(
        "Completed case analysis job=%s case=%s entities=%s evidence_units=%s findings=%s",
        job.id,
        job.case_id,
        entity_count,
        stats["evidence_units"],
        stats["findings_total"],
    )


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
    except TerminalExtractStatus as term_exc:
        evidence_id = (job.payload or {}).get("evidence_id")
        if isinstance(evidence_id, str) and evidence_id.strip():
            evidence = session.get(EvidenceFile, evidence_id.strip())
            if evidence is not None and bool(job.case_id) and evidence.case_id == job.case_id:
                evidence.processing_status = term_exc.status_code
                session.add(evidence)
        mapped = EXTRACTION_STATUS_MAP.get(term_exc.status_code, {})
        job.result_status = term_exc.status_code
        job.status = JobStatus(mapped.get("job_status", JobStatus.FAILED.value))
        job.error = term_exc.message[:1000]
        session.add(job)
        session.commit()
        session.refresh(job)
        logger.warning(
            "Job terminal status=%s job=%s case=%s",
            term_exc.status_code,
            job.id,
            job.case_id,
        )
        return job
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
        failed = fail_job(session, refreshed, error_summary, max_attempts=max_attempts)
        if (
            failed.status == JobStatus.FAILED
            and failed.type == JobType.EXTRACT.value
        ):
            evidence_id = (failed.payload or {}).get("evidence_id")
            if isinstance(evidence_id, str) and evidence_id.strip():
                evidence = session.get(EvidenceFile, evidence_id.strip())
                if (
                    evidence is not None
                    and bool(failed.case_id)
                    and evidence.case_id == failed.case_id
                ):
                    evidence.processing_status = "failed"
                    failed.result_status = "failed"
                    session.add(evidence)
                    session.add(failed)
                    session.commit()
                    session.refresh(failed)
        return failed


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
