import hashlib
import json
from datetime import datetime, timezone
from typing import Any, Dict, List, Optional

from sqlmodel import Session, select

from app.models.database import AuditLog, CustodyEvent

GENESIS_PREV_HASH = "0" * 64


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
    """Append a hash-chained CustodyEvent for an EvidenceFile."""
    last_event = session.exec(
        select(CustodyEvent)
        .where(CustodyEvent.evidence_id == evidence_id)
        .order_by(CustodyEvent.seq.desc())
    ).first()

    prev_hash = last_event.event_hash if last_event is not None else GENESIS_PREV_HASH
    next_seq = (last_event.seq + 1) if last_event is not None else 1
    ts = _normalize_timestamp(timestamp or datetime.now(timezone.utc))
    details_dict = details or {}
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
    session.add(event)
    if commit:
        session.commit()
        session.refresh(event)
    else:
        session.flush()
    return event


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
