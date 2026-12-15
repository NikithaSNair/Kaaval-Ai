import hashlib
import json
import time
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlalchemy.exc import IntegrityError, OperationalError
from sqlmodel import Session, select

from app.models.database import AuditLog, CustodyEvent, EvidenceFile

GENESIS_PREV_HASH = "0" * 64
_MAX_CUSTODY_RETRIES = 5


class CustodyConcurrencyError(RuntimeError):
    """Raised when a custody sequence conflict occurs inside a non-retriable transaction."""


def _is_custody_seq_conflict(exc: IntegrityError) -> bool:
    """Return True only when IntegrityError is from (evidence_id, seq) uniqueness."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name == "uq_custody_event_evidence_seq":
        return True
    msg = str(orig or exc).lower()
    if "uq_custody_event_evidence_seq" in msg:
        return True
    return (
        "unique constraint failed" in msg
        and "custody_events.evidence_id" in msg
        and "custody_events.seq" in msg
    )


def _can_retry_in_nested_transaction(session: Session) -> bool:
    """
    Only PostgreSQL READ COMMITTED refreshes read snapshots per statement after
    rolling back a nested savepoint inside an existing outer transaction.
    """
    bind = session.get_bind()
    if bind is None or bind.dialect.name != "postgresql":
        return False
    isolation = session.connection().get_isolation_level()
    return str(isolation).upper() == "READ COMMITTED"


def canonical_json(data: Optional[Dict[str, Any]]) -> str:
    """Serialize a dictionary deterministically for cryptographic hashing."""
    return json.dumps(data or {}, sort_keys=True, separators=(",", ":"), ensure_ascii=False)


def _normalize_timestamp(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def compute_custody_hash(
    prev_hash: str,
    evidence_id: str,
    action: str,
    actor_id: Optional[str],
    details: Optional[Dict[str, Any]],
    timestamp: datetime,
) -> str:
    """Compute SHA-256 hash over chained custody fields."""
    ts_str = _normalize_timestamp(timestamp).isoformat()
    payload = (
        f"{prev_hash}"
        f"{evidence_id}"
        f"{action}"
        f"{actor_id or ''}"
        f"{canonical_json(details)}"
        f"{ts_str}"
    )
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


def _lock_evidence_row(session: Session, evidence_id: str) -> None:
    """Serialize custody appends per evidence item on PostgreSQL."""
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        session.exec(
            select(EvidenceFile)
            .where(EvidenceFile.id == evidence_id)
            .with_for_update()
        ).first()


def append_custody(
    session: Session,
    *,
    evidence_id: str,
    action: str,
    actor_id: Optional[str],
    details: Optional[Dict[str, Any]] = None,
    timestamp: Optional[datetime] = None,
    commit: bool = True,
) -> CustodyEvent:
    """Append a hash-chained CustodyEvent for an EvidenceFile with concurrency protection."""
    details_dict = details or {}
    can_nested_retry = True if commit else _can_retry_in_nested_transaction(session)
    max_attempts = _MAX_CUSTODY_RETRIES if can_nested_retry else 1

    for attempt in range(max_attempts):
        _lock_evidence_row(session, evidence_id)

        last_event = session.exec(
            select(CustodyEvent)
            .where(CustodyEvent.evidence_id == evidence_id)
            .order_by(CustodyEvent.seq.desc())
        ).first()

        prev_hash = last_event.event_hash if last_event is not None else GENESIS_PREV_HASH
        next_seq = (last_event.seq + 1) if last_event is not None else 1
        ts = _normalize_timestamp(timestamp or datetime.now(timezone.utc))
        event_hash = compute_custody_hash(
            prev_hash=prev_hash,
            evidence_id=evidence_id,
            action=action,
            actor_id=actor_id,
            details=details_dict,
            timestamp=ts,
        )

        event = CustodyEvent(
            evidence_id=evidence_id,
            seq=next_seq,
            action=action,
            actor_id=actor_id,
            details=details_dict,
            prev_hash=prev_hash,
            event_hash=event_hash,
            timestamp=ts,
        )

        if commit:
            try:
                session.add(event)
                session.commit()
                session.refresh(event)
                return event
            except IntegrityError as exc:
                session.rollback()
                if not _is_custody_seq_conflict(exc) or attempt >= max_attempts - 1:
                    raise
            except OperationalError as exc:
                session.rollback()
                if "locked" not in str(exc).lower() or attempt >= max_attempts - 1:
                    raise
                time.sleep(0.02 * (attempt + 1))
        else:
            try:
                with session.begin_nested():
                    session.add(event)
                    session.flush()
                return event
            except IntegrityError as exc:
                if not _is_custody_seq_conflict(exc):
                    raise
                if not can_nested_retry:
                    raise CustodyConcurrencyError(
                        "Custody sequence conflict inside an existing non-READ-COMMITTED "
                        "transaction; rollback and retry the owning transaction."
                    ) from exc
                if attempt >= max_attempts - 1:
                    raise

    raise RuntimeError("append_custody exhausted retries unexpectedly")


def audit(
    session: Session,
    *,
    actor_id: Optional[str],
    case_id: Optional[str],
    action: str,
    target_type: str,
    target_id: str,
    details: Optional[Dict[str, Any]] = None,
    commit: bool = True,
) -> AuditLog:
    """Record an AuditLog entry."""
    entry = AuditLog(
        actor_id=actor_id,
        case_id=case_id,
        action=action,
        target_type=target_type,
        target_id=target_id,
        details=details or {},
    )
    session.add(entry)
    if commit:
        session.commit()
        session.refresh(entry)
    else:
        session.flush()
    return entry


def get_custody_events(session: Session, evidence_id: str) -> List[CustodyEvent]:
    """Return ordered custody events for an evidence item."""
    return list(
        session.exec(
            select(CustodyEvent)
            .where(CustodyEvent.evidence_id == evidence_id)
            .order_by(CustodyEvent.seq.asc())
        ).all()
    )


def verify_custody_chain(session: Session, evidence_id: str) -> Dict[str, Any]:
    """Verify hash linkage and per-event SHA-256 digests for an evidence item."""
    events = get_custody_events(session, evidence_id)
    expected_prev = GENESIS_PREV_HASH
    for event in events:
        if event.prev_hash != expected_prev:
            return {
                "valid": False,
                "evidence_id": evidence_id,
                "event_count": len(events),
                "failed_event_id": event.id,
                "failed_seq": event.seq,
            }
        expected_hash = compute_custody_hash(
            prev_hash=event.prev_hash,
            evidence_id=event.evidence_id,
            action=event.action,
            actor_id=event.actor_id,
            details=event.details,
            timestamp=event.timestamp,
        )
        if event.event_hash != expected_hash:
            return {
                "valid": False,
                "evidence_id": evidence_id,
                "event_count": len(events),
                "failed_event_id": event.id,
                "failed_seq": event.seq,
            }
        expected_prev = event.event_hash

    return {
        "valid": True,
        "evidence_id": evidence_id,
        "event_count": len(events),
        "head_hash": expected_prev if events else None,
    }
