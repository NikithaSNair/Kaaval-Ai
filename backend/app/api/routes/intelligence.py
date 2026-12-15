from datetime import datetime, timezone
from enum import Enum
import hashlib
from typing import Any, Dict, List, Optional, Set
import uuid

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, ConfigDict, Field
from sqlalchemy import and_, cast, exists, func, literal, or_, update
from sqlalchemy.dialects.postgresql import JSONB
from sqlmodel import Session, select

from app.api.routes.cases import _require_case_investigator_or_admin, require_case_member
from app.api.routes.results import (
    ProvenanceEvidence,
    _chunked,
    _clean_optional_str,
    _load_evidence_map,
    _normalize_utc,
    _sanitize_raw_metadata,
    _to_provenance_evidence,
)
from app.core.database import get_session
from app.models.database import (
    Case,
    EvidenceFile,
    FindingReview,
    Indicator,
    IndicatorMessage,
    Message,
    PriorityLevel,
    TimelineEvent,
    User,
)
from app.services.custody import audit

router = APIRouter(tags=["Intelligence & Timeline"])

MAX_FINDING_SOURCE_MESSAGES = 50


class ApprovedIndicatorCategory(str, Enum):
    SECRECY_REQUEST = "secrecy_request"
    INTIMATE_PHOTO_REQUEST = "intimate_photo_request"
    PLATFORM_MIGRATION = "platform_migration"
    EMOTIONAL_MANIPULATION = "emotional_manipulation"
    ISOLATION_ATTEMPT = "isolation_attempt"
    THREATS_COERCION = "threats_coercion"
    PERSONAL_INFO_LOCATION = "personal_info_location"


class FindingReviewStatus(str, Enum):
    PENDING = "pending"
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    NEEDS_REVIEW = "needs_review"


class ReviewTargetStatus(str, Enum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    NEEDS_REVIEW = "needs_review"


ALLOWED_REVIEW_TRANSITIONS: Dict[str, Set[str]] = {
    FindingReviewStatus.PENDING.value: {
        ReviewTargetStatus.ACCEPTED.value,
        ReviewTargetStatus.REJECTED.value,
        ReviewTargetStatus.NEEDS_REVIEW.value,
    },
    FindingReviewStatus.NEEDS_REVIEW.value: {
        ReviewTargetStatus.ACCEPTED.value,
        ReviewTargetStatus.REJECTED.value,
    },
}

_ALLOWLISTED_META_KEYS = {
    "rule_ids",
    "window_n",
    "window_step",
    "window_span",
    "languages",
    "evidence_file_id",
    "distinct_categories_in_evidence",
    "event_time_source",
    "rubric",
}


def _parse_required_uuid(raw_value: str, field_name: str) -> str:
    try:
        return str(uuid.UUID(raw_value.strip()))
    except (ValueError, AttributeError):
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail=f"{field_name} must be a valid UUID",
        )


def _parse_optional_uuid(raw_value: Optional[str], field_name: str) -> Optional[str]:
    cleaned = _clean_optional_str(raw_value)
    if cleaned is None:
        return None
    return _parse_required_uuid(cleaned, field_name)


def _sanitize_detector_meta(raw: Any, case_evidence_ids: Set[str]) -> Dict[str, Any]:
    if not isinstance(raw, dict):
        return {}
    sanitized: Dict[str, Any] = {}
    for key in _ALLOWLISTED_META_KEYS:
        if key not in raw:
            continue
        val = raw[key]
        if key == "evidence_file_id":
            if isinstance(val, str) and val in case_evidence_ids:
                sanitized[key] = val
            continue
        sanitized[key] = val
    return sanitized


class FindingSourceMessageRef(BaseModel):
    message_id: str
    role: str
    evidence_file_id: Optional[str] = None
    evidence_filename: Optional[str] = None
    source: str
    sender: Optional[str] = None
    timestamp: Optional[datetime] = None
    content: str
    content_sha256: str
    raw_metadata: Optional[Dict[str, Any]] = None
    from_snapshot: bool = False


class SnapshotEvidenceInfo(BaseModel):
    evidence_id: str
    original_filename: Optional[str] = None
    sha256_hash: Optional[str] = None
    file_type: Optional[str] = None
    source_label: Optional[str] = None
    uploaded_at: Optional[str] = None
    missing: bool = False


class EvidenceSnapshotEntry(BaseModel):
    evidence_file_id: str
    captured_at: Optional[str] = None
    reason: Optional[str] = None
    evidence_file: Optional[SnapshotEvidenceInfo] = None
    message_ids: List[str] = Field(default_factory=list)
    messages: List[FindingSourceMessageRef] = Field(default_factory=list)


class FindingReviewRead(BaseModel):
    id: str
    case_id: str
    indicator_id: str
    reviewer_id: str
    previous_status: str
    new_status: str
    previous_priority: PriorityLevel
    new_priority: PriorityLevel
    notes: Optional[str] = None
    created_at: datetime


class FindingTimelineRef(BaseModel):
    id: str
    event_time: datetime
    event_type: str
    description: str
    importance: int
    evidence_file_id: Optional[str] = None


class FindingProvenance(BaseModel):
    case_id: str
    source_messages: List[FindingSourceMessageRef] = Field(default_factory=list)
    source_messages_total: int = 0
    source_messages_truncated: bool = False
    evidence_files: List[ProvenanceEvidence] = Field(default_factory=list)
    timeline_events: List[FindingTimelineRef] = Field(default_factory=list)
    evidence_snapshots: List[EvidenceSnapshotEntry] = Field(default_factory=list)


class FindingRead(BaseModel):
    id: str
    case_id: str
    evidence_file_id: Optional[str] = None
    indicator_type: str
    description: Optional[str] = None
    detection_strength: float
    strength_band: str
    evidence_completeness: float
    priority: PriorityLevel
    priority_overridden: bool
    detector_type: str
    model_version: Optional[str] = None
    detector_meta: Dict[str, Any] = Field(default_factory=dict)
    review_status: str
    reviewed_by: Optional[str] = None
    reviewed_at: Optional[datetime] = None
    evidence_stale: bool
    evidence_stale_at: Optional[datetime] = None
    supersedes_indicator_id: Optional[str] = None
    detected_at: datetime
    updated_at: datetime
    provenance: FindingProvenance
    review_history: List[FindingReviewRead] = Field(default_factory=list)


class FindingListResponse(BaseModel):
    case_id: str
    total: int
    limit: int
    offset: int
    items: List[FindingRead]


class FindingReviewRequest(BaseModel):
    model_config = ConfigDict(extra="forbid")

    status: ReviewTargetStatus
    priority: Optional[PriorityLevel] = None
    notes: Optional[str] = Field(default=None, max_length=2000)
    expected_status: Optional[FindingReviewStatus] = None
    expected_updated_at: Optional[datetime] = None


class TimelineFindingRef(BaseModel):
    id: str
    indicator_type: str
    priority: PriorityLevel
    review_status: str
    evidence_stale: bool
    strength_band: str
    detection_strength: float


class TimelineEventRead(BaseModel):
    id: str
    case_id: str
    evidence_file_id: Optional[str] = None
    source_indicator_id: Optional[str] = None
    event_time: datetime
    event_type: str
    description: str
    importance: int
    related_message_ids: List[str] = Field(default_factory=list)
    evidence: Optional[ProvenanceEvidence] = None
    finding: Optional[TimelineFindingRef] = None
    updated_at: datetime


class TimelineListResponse(BaseModel):
    case_id: str
    total: int
    limit: int
    offset: int
    items: List[TimelineEventRead]


def _extract_isolated_snapshots(
    indicator: Indicator,
    case_id: str,
    case_evidence_by_id: Dict[str, EvidenceFile],
    foreign_evidence_ids: Set[str],
) -> List[EvidenceSnapshotEntry]:
    """
    Parse `indicator.evidence_snapshot` supporting both `by_evidence` and legacy
    single-evidence top-level structures without combining snapshots across evidence files
    or leaking foreign-case data.
    """
    raw_snap = indicator.evidence_snapshot
    if not isinstance(raw_snap, dict):
        return []

    raw_entries: List[tuple[Optional[str], Dict[str, Any]]] = []
    seen_ev_keys: Set[str] = set()
    raw_by_ev = raw_snap.get("by_evidence")
    if isinstance(raw_by_ev, dict) and raw_by_ev:
        for ev_key in sorted(raw_by_ev.keys()):
            val = raw_by_ev[ev_key]
            if isinstance(val, dict):
                key_str = str(ev_key).strip()
                if key_str:
                    raw_entries.append((key_str, val))
                    seen_ev_keys.add(key_str)
    else:
        ev_key = raw_snap.get("evidence_file_id")
        if isinstance(ev_key, str) and ev_key.strip():
            raw_entries.append((ev_key.strip(), raw_snap))

    entries: List[EvidenceSnapshotEntry] = []
    for ev_key, entry in raw_entries:
        raw_entry_ev_id = entry.get("evidence_file_id")
        if raw_entry_ev_id is not None:
            if not isinstance(raw_entry_ev_id, str) or not raw_entry_ev_id.strip():
                continue
            entry_ev_id = raw_entry_ev_id.strip()
            # Reject mismatched bucket key vs entry evidence_file_id
            if ev_key is not None and entry_ev_id != ev_key:
                continue
            ev_id = entry_ev_id
        else:
            ev_id = ev_key

        if not isinstance(ev_id, str) or not ev_id.strip():
            continue
        ev_id = ev_id.strip()

        # Exclude snapshots referencing an EvidenceFile known to belong to another case
        if ev_id in foreign_evidence_ids:
            continue

        db_ev = case_evidence_by_id.get(ev_id)
        if db_ev is not None and db_ev.case_id != case_id:
            continue

        raw_ev_meta = entry.get("evidence_file")
        ev_info: Optional[SnapshotEvidenceInfo] = None
        if db_ev is not None:
            ev_info = SnapshotEvidenceInfo(
                evidence_id=db_ev.id or ev_id,
                original_filename=db_ev.original_filename,
                sha256_hash=db_ev.sha256_hash,
                file_type=db_ev.file_type,
                source_label=db_ev.source_label,
                uploaded_at=_normalize_utc(db_ev.uploaded_at).isoformat(),
                missing=False,
            )
        elif isinstance(raw_ev_meta, dict):
            raw_meta_ev_id = raw_ev_meta.get("evidence_id")
            safe_meta_ev_id = (
                raw_meta_ev_id.strip()
                if isinstance(raw_meta_ev_id, str) and raw_meta_ev_id.strip() == ev_id
                else ev_id
            )
            ev_info = SnapshotEvidenceInfo(
                evidence_id=safe_meta_ev_id,
                original_filename=(
                    raw_ev_meta.get("original_filename")
                    if isinstance(raw_ev_meta.get("original_filename"), str)
                    else None
                ),
                sha256_hash=(
                    raw_ev_meta.get("sha256_hash")
                    if isinstance(raw_ev_meta.get("sha256_hash"), str)
                    else None
                ),
                file_type=(
                    raw_ev_meta.get("file_type")
                    if isinstance(raw_ev_meta.get("file_type"), str)
                    else None
                ),
                source_label=(
                    raw_ev_meta.get("source_label")
                    if isinstance(raw_ev_meta.get("source_label"), str)
                    else None
                ),
                uploaded_at=(
                    raw_ev_meta.get("uploaded_at")
                    if isinstance(raw_ev_meta.get("uploaded_at"), str)
                    else None
                ),
                missing=bool(raw_ev_meta.get("missing", False)),
            )

        snap_msgs: List[FindingSourceMessageRef] = []
        raw_msgs = entry.get("messages")
        if isinstance(raw_msgs, list):
            for raw_m in raw_msgs:
                if not isinstance(raw_m, dict):
                    continue
                mid = raw_m.get("message_id")
                if not isinstance(mid, str) or not mid:
                    continue
                m_ev_id = raw_m.get("evidence_file_id")
                # Never merge messages from another evidence file into this file's snapshot entry
                if m_ev_id is not None and m_ev_id != ev_id:
                    continue
                content = raw_m.get("content") if isinstance(raw_m.get("content"), str) else ""
                c_sha = raw_m.get("content_sha256")
                if not isinstance(c_sha, str) or not c_sha:
                    c_sha = hashlib.sha256(content.encode("utf-8")).hexdigest()
                ts_val: Optional[datetime] = None
                raw_ts = raw_m.get("timestamp")
                if isinstance(raw_ts, str) and raw_ts:
                    try:
                        ts_val = _normalize_utc(datetime.fromisoformat(raw_ts))
                    except ValueError:
                        ts_val = None
                role_val = "primary" if raw_m.get("role") == "primary" else "context"
                snap_msgs.append(
                    FindingSourceMessageRef(
                        message_id=mid,
                        role=role_val,
                        evidence_file_id=ev_id if m_ev_id == ev_id else None,
                        evidence_filename=ev_info.original_filename if ev_info else None,
                        source=(
                            raw_m.get("source")
                            if isinstance(raw_m.get("source"), str)
                            else "whatsapp"
                        ),
                        sender=(
                            raw_m.get("sender")
                            if isinstance(raw_m.get("sender"), str)
                            else None
                        ),
                        timestamp=ts_val,
                        content=content,
                        content_sha256=c_sha,
                        raw_metadata=_sanitize_raw_metadata(raw_m.get("raw_metadata")),
                        from_snapshot=True,
                    )
                )

        entries.append(
            EvidenceSnapshotEntry(
                evidence_file_id=ev_id,
                captured_at=(
                    entry.get("captured_at")
                    if isinstance(entry.get("captured_at"), str)
                    else None
                ),
                reason=(
                    entry.get("reason") if isinstance(entry.get("reason"), str) else None
                ),
                evidence_file=ev_info,
                message_ids=[m.message_id for m in snap_msgs],
                messages=snap_msgs,
            )
        )

    return entries


def _hydrate_findings(
    session: Session,
    case_id: str,
    indicators: List[Indicator],
) -> List[FindingRead]:
    if not indicators:
        return []

    indicator_ids = [ind.id for ind in indicators if ind.id]
    live_links_by_ind: Dict[str, List[tuple[Message, str]]] = {
        iid: [] for iid in indicator_ids
    }
    all_evidence_ids: Set[str] = set()
    candidate_snapshot_ev_ids: Set[str] = set()

    for ind in indicators:
        if ind.evidence_file_id:
            all_evidence_ids.add(ind.evidence_file_id)
        if isinstance(ind.evidence_snapshot, dict):
            raw_by_ev = ind.evidence_snapshot.get("by_evidence")
            if isinstance(raw_by_ev, dict) and raw_by_ev:
                for k, v in raw_by_ev.items():
                    k_str = str(k).strip()
                    if k_str:
                        candidate_snapshot_ev_ids.add(k_str)
                    if isinstance(v, dict):
                        inner_ev = v.get("evidence_file_id")
                        if isinstance(inner_ev, str) and inner_ev.strip():
                            candidate_snapshot_ev_ids.add(inner_ev.strip())
            else:
                legacy_ev = ind.evidence_snapshot.get("evidence_file_id")
                if isinstance(legacy_ev, str) and legacy_ev.strip():
                    candidate_snapshot_ev_ids.add(legacy_ev.strip())

    all_evidence_ids.update(candidate_snapshot_ev_ids)

    # 1. Load live same-case IndicatorMessage + Message pairs
    for ind_chunk in _chunked(indicator_ids):
        im_msg_rows = session.exec(
            select(IndicatorMessage.indicator_id, IndicatorMessage.role, Message)
            .join(Message, Message.id == IndicatorMessage.message_id)
            .where(
                IndicatorMessage.case_id == case_id,
                Message.case_id == case_id,
                IndicatorMessage.indicator_id.in_(ind_chunk),
            )
            .order_by(
                IndicatorMessage.indicator_id.asc(),
                Message.timestamp.asc().nullslast(),
                Message.id.asc(),
            )
        ).all()
        for iid, role_val, msg in im_msg_rows:
            if msg.case_id == case_id:
                norm_role = "primary" if role_val == "primary" else "context"
                live_links_by_ind.setdefault(iid, []).append((msg, norm_role))
                if msg.evidence_file_id:
                    all_evidence_ids.add(msg.evidence_file_id)

    # 2. Load and classify referenced EvidenceFile rows strictly by case_id
    case_evidence_by_id = _load_evidence_map(session, case_id, all_evidence_ids)
    foreign_evidence_ids: Set[str] = set()
    unchecked_ev_ids = all_evidence_ids - set(case_evidence_by_id.keys())
    if unchecked_ev_ids:
        for ev_chunk in _chunked(sorted(unchecked_ev_ids)):
            foreign_rows = session.exec(
                select(EvidenceFile.id).where(
                    EvidenceFile.id.in_(ev_chunk),
                    EvidenceFile.case_id != case_id,
                )
            ).all()
            foreign_evidence_ids.update(rid for rid in foreign_rows if rid)

    # 3. Load valid same-case supersedes IDs, TimelineEvents, & FindingReviews
    raw_supersedes_ids = {
        ind.supersedes_indicator_id for ind in indicators if ind.supersedes_indicator_id
    }
    valid_supersedes_ids: Set[str] = set()
    if raw_supersedes_ids:
        for sup_chunk in _chunked(sorted(raw_supersedes_ids)):
            sup_rows = session.exec(
                select(Indicator.id).where(
                    Indicator.case_id == case_id,
                    Indicator.id.in_(sup_chunk),
                )
            ).all()
            valid_supersedes_ids.update(rid for rid in sup_rows if rid)

    timeline_by_ind: Dict[str, List[TimelineEvent]] = {iid: [] for iid in indicator_ids}
    reviews_by_ind: Dict[str, List[FindingReview]] = {iid: [] for iid in indicator_ids}
    for ind_chunk in _chunked(indicator_ids):
        tl_rows = session.exec(
            select(TimelineEvent)
            .where(
                TimelineEvent.case_id == case_id,
                TimelineEvent.source_indicator_id.in_(ind_chunk),
            )
            .order_by(TimelineEvent.event_time.asc(), TimelineEvent.id.asc())
        ).all()
        for tl in tl_rows:
            if tl.source_indicator_id:
                timeline_by_ind.setdefault(tl.source_indicator_id, []).append(tl)

        rev_rows = session.exec(
            select(FindingReview)
            .where(
                FindingReview.case_id == case_id,
                FindingReview.indicator_id.in_(ind_chunk),
            )
            .order_by(FindingReview.created_at.asc(), FindingReview.id.asc())
        ).all()
        for rev in rev_rows:
            reviews_by_ind.setdefault(rev.indicator_id, []).append(rev)

    case_ev_id_set = set(case_evidence_by_id.keys())
    results: List[FindingRead] = []

    for ind in indicators:
        iid = ind.id or ""
        snapshots = _extract_isolated_snapshots(
            ind, case_id, case_evidence_by_id, foreign_evidence_ids
        )

        # Combine live IndicatorMessage links and valid frozen snapshots without suppressing history
        live_pairs = live_links_by_ind.get(iid, [])
        all_source_refs: List[FindingSourceMessageRef] = []
        seen_ref_keys: Set[tuple[str, str]] = set()
        seen_msg_ids: Set[str] = set()
        ind_ev_ids: Set[str] = set()

        verified_top_ev = (
            case_evidence_by_id.get(ind.evidence_file_id)
            if ind.evidence_file_id
            else None
        )
        if verified_top_ev is not None and verified_top_ev.id:
            ind_ev_ids.add(verified_top_ev.id)

        for msg, role_val in live_pairs:
            ev = (
                case_evidence_by_id.get(msg.evidence_file_id)
                if msg.evidence_file_id
                else None
            )
            verified_ev_id = ev.id if ev is not None else None
            if verified_ev_id:
                ind_ev_ids.add(verified_ev_id)
            msg_id = msg.id or ""
            dedup_pair = (verified_ev_id or "", msg_id)
            if dedup_pair in seen_ref_keys or (msg_id and msg_id in seen_msg_ids):
                continue
            seen_ref_keys.add(dedup_pair)
            if msg_id:
                seen_msg_ids.add(msg_id)
            all_source_refs.append(
                FindingSourceMessageRef(
                    message_id=msg_id,
                    role=role_val,
                    evidence_file_id=verified_ev_id,
                    evidence_filename=ev.original_filename if ev else None,
                    source=msg.source,
                    sender=msg.sender,
                    timestamp=msg.timestamp,
                    content=msg.content,
                    content_sha256=hashlib.sha256(
                        (msg.content or "").encode("utf-8")
                    ).hexdigest(),
                    raw_metadata=_sanitize_raw_metadata(msg.raw_metadata),
                    from_snapshot=False,
                )
            )

        for snap in snapshots:
            if snap.evidence_file_id in case_evidence_by_id:
                ind_ev_ids.add(snap.evidence_file_id)
            for snap_msg in snap.messages:
                snap_ev_key = snap_msg.evidence_file_id or snap.evidence_file_id
                dedup_pair = (snap_ev_key, snap_msg.message_id)
                if dedup_pair in seen_ref_keys or (
                    snap_msg.message_id and snap_msg.message_id in seen_msg_ids
                ):
                    continue
                seen_ref_keys.add(dedup_pair)
                if snap_msg.message_id:
                    seen_msg_ids.add(snap_msg.message_id)
                all_source_refs.append(snap_msg)

        max_dt = datetime.max.replace(tzinfo=timezone.utc)
        all_source_refs.sort(
            key=lambda ref: (
                ref.timestamp is None,
                _normalize_utc(ref.timestamp) if ref.timestamp is not None else max_dt,
                ref.evidence_file_id or "",
                ref.from_snapshot,
                ref.message_id,
            )
        )

        total_msgs = len(all_source_refs)
        bounded_refs = all_source_refs[:MAX_FINDING_SOURCE_MESSAGES]

        ev_list = [
            case_evidence_by_id[eid]
            for eid in ind_ev_ids
            if eid in case_evidence_by_id and case_evidence_by_id[eid].case_id == case_id
        ]
        ev_list.sort(key=lambda e: (_normalize_utc(e.uploaded_at), e.id or ""))

        tl_refs = [
            FindingTimelineRef(
                id=tl.id or "",
                event_time=tl.event_time,
                event_type=tl.event_type,
                description=tl.description,
                importance=tl.importance,
                evidence_file_id=(
                    tl.evidence_file_id
                    if tl.evidence_file_id in case_ev_id_set
                    else None
                ),
            )
            for tl in timeline_by_ind.get(iid, [])
        ]

        rev_reads = [
            FindingReviewRead(
                id=rev.id or "",
                case_id=rev.case_id,
                indicator_id=rev.indicator_id,
                reviewer_id=rev.reviewer_id,
                previous_status=rev.previous_status,
                new_status=rev.new_status,
                previous_priority=rev.previous_priority,
                new_priority=rev.new_priority,
                notes=rev.notes,
                created_at=rev.created_at,
            )
            for rev in reviews_by_ind.get(iid, [])
        ]

        results.append(
            FindingRead(
                id=iid,
                case_id=ind.case_id,
                evidence_file_id=verified_top_ev.id if verified_top_ev else None,
                indicator_type=ind.indicator_type,
                description=ind.description,
                detection_strength=ind.detection_strength,
                strength_band=ind.strength_band,
                evidence_completeness=ind.evidence_completeness,
                priority=ind.priority,
                priority_overridden=ind.priority_overridden,
                detector_type=ind.detector_type,
                model_version=ind.model_version,
                detector_meta=_sanitize_detector_meta(ind.detector_meta, case_ev_id_set),
                review_status=ind.review_status,
                reviewed_by=ind.reviewed_by,
                reviewed_at=ind.reviewed_at,
                evidence_stale=ind.evidence_stale,
                evidence_stale_at=ind.evidence_stale_at,
                supersedes_indicator_id=(
                    ind.supersedes_indicator_id
                    if ind.supersedes_indicator_id in valid_supersedes_ids
                    else None
                ),
                detected_at=ind.detected_at,
                updated_at=ind.updated_at,
                provenance=FindingProvenance(
                    case_id=ind.case_id,
                    source_messages=bounded_refs,
                    source_messages_total=total_msgs,
                    source_messages_truncated=total_msgs > len(bounded_refs),
                    evidence_files=[_to_provenance_evidence(ev) for ev in ev_list],
                    timeline_events=tl_refs,
                    evidence_snapshots=snapshots,
                ),
                review_history=rev_reads,
            )
        )

    return results


def _snapshot_evidence_filter(session: Session, cleaned_evidence_id: str) -> Any:
    """
    Build a database-level SQL predicate matching `Indicator.evidence_snapshot`
    entries (both `by_evidence[evidence_id]` and legacy top-level single-evidence
    snapshots) on PostgreSQL (JSONB) and SQLite (JSON1) without loading snapshots
    into Python.
    """
    bind = session.get_bind()
    dialect_name = bind.dialect.name if bind is not None else ""

    if dialect_name == "postgresql":
        snap_jsonb = cast(Indicator.evidence_snapshot, JSONB)
        by_ev_obj = snap_jsonb["by_evidence"]
        by_ev_entry = by_ev_obj[cleaned_evidence_id]
        return and_(
            Indicator.evidence_snapshot.is_not(None),
            func.jsonb_typeof(snap_jsonb) == "object",
            or_(
                and_(
                    func.jsonb_typeof(by_ev_obj) == "object",
                    func.jsonb_typeof(by_ev_entry) == "object",
                    or_(
                        by_ev_entry["evidence_file_id"].astext.is_(None),
                        by_ev_entry["evidence_file_id"].astext == cleaned_evidence_id,
                    ),
                ),
                and_(
                    or_(
                        by_ev_obj.is_(None),
                        func.jsonb_typeof(by_ev_obj) != "object",
                        by_ev_obj == cast(literal("{}"), JSONB),
                    ),
                    func.jsonb_typeof(snap_jsonb["evidence_file_id"]) == "string",
                    snap_jsonb["evidence_file_id"].astext == cleaned_evidence_id,
                ),
            ),
        )

    if dialect_name == "sqlite":
        ev_path = f'$.by_evidence."{cleaned_evidence_id}"'
        ev_id_path = f'$.by_evidence."{cleaned_evidence_id}".evidence_file_id'
        return and_(
            Indicator.evidence_snapshot.is_not(None),
            func.json_valid(Indicator.evidence_snapshot) == 1,
            func.json_type(Indicator.evidence_snapshot) == "object",
            or_(
                and_(
                    func.json_type(Indicator.evidence_snapshot, "$.by_evidence") == "object",
                    func.json_type(Indicator.evidence_snapshot, ev_path) == "object",
                    or_(
                        func.json_extract(Indicator.evidence_snapshot, ev_id_path).is_(None),
                        func.json_extract(Indicator.evidence_snapshot, ev_id_path)
                        == cleaned_evidence_id,
                    ),
                ),
                and_(
                    or_(
                        func.json_type(Indicator.evidence_snapshot, "$.by_evidence").is_(None),
                        func.json_type(Indicator.evidence_snapshot, "$.by_evidence") != "object",
                        func.json(
                            func.json_extract(Indicator.evidence_snapshot, "$.by_evidence")
                        )
                        == "{}",
                    ),
                    func.json_type(Indicator.evidence_snapshot, "$.evidence_file_id") == "text",
                    func.json_extract(Indicator.evidence_snapshot, "$.evidence_file_id")
                    == cleaned_evidence_id,
                ),
            ),
        )

    return None


@router.get("/cases/{case_id}/findings", response_model=FindingListResponse)
def list_case_findings(
    case: Case = Depends(require_case_member),
    session: Session = Depends(get_session),
    indicator_type: Optional[ApprovedIndicatorCategory] = Query(default=None),
    priority: Optional[PriorityLevel] = Query(default=None),
    review_status: Optional[FindingReviewStatus] = Query(default=None),
    evidence_id: Optional[str] = Query(default=None, max_length=128),
    evidence_stale: Optional[bool] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> FindingListResponse:
    """List case-scoped findings with filtering, bounded pagination, and snapshot support."""
    cleaned_evidence_id = _parse_optional_uuid(evidence_id, "evidence_id")

    filters: List[Any] = [Indicator.case_id == case.id]
    if indicator_type is not None:
        filters.append(Indicator.indicator_type == indicator_type.value)
    if priority is not None:
        filters.append(Indicator.priority == priority)
    if review_status is not None:
        filters.append(Indicator.review_status == review_status.value)
    if evidence_stale is not None:
        filters.append(Indicator.evidence_stale.is_(evidence_stale))

    if cleaned_evidence_id is not None:
        ev_in_case = session.exec(
            select(EvidenceFile.id).where(
                EvidenceFile.id == cleaned_evidence_id,
                EvidenceFile.case_id == case.id,
            )
        ).first()
        if ev_in_case is None:
            return FindingListResponse(
                case_id=case.id or "",
                total=0,
                limit=limit,
                offset=offset,
                items=[],
            )
        im_exists = (
            select(IndicatorMessage.id)
            .join(Message, Message.id == IndicatorMessage.message_id)
            .where(
                IndicatorMessage.indicator_id == Indicator.id,
                IndicatorMessage.case_id == case.id,
                Message.case_id == case.id,
                Message.evidence_file_id == cleaned_evidence_id,
            )
            .exists()
        )
        ev_clauses: List[Any] = [
            Indicator.evidence_file_id == cleaned_evidence_id,
            im_exists,
        ]
        snapshot_sql_pred = _snapshot_evidence_filter(session, cleaned_evidence_id)
        if snapshot_sql_pred is not None:
            ev_clauses.append(snapshot_sql_pred)
        else:
            # Bounded batch scan fallback only for unsupported DB dialects
            cand_rows = session.exec(
                select(Indicator.id, Indicator.evidence_snapshot).where(
                    Indicator.case_id == case.id,
                    Indicator.evidence_snapshot.is_not(None),
                    ~or_(*ev_clauses),
                )
            ).all()
            ev_map = _load_evidence_map(session, case.id or "", {cleaned_evidence_id})
            matched_ids = [
                ind_id
                for ind_id, raw_snap in cand_rows
                if ind_id
                and any(
                    s.evidence_file_id == cleaned_evidence_id
                    for s in _extract_isolated_snapshots(
                        Indicator(case_id=case.id or "", evidence_snapshot=raw_snap, dedup_key="tmp"),
                        case.id or "",
                        ev_map,
                        set(),
                    )
                )
            ]
            if matched_ids:
                ev_clauses.append(
                    or_(*(Indicator.id.in_(c) for c in _chunked(matched_ids)))
                )
        filters.append(or_(*ev_clauses))

    total = int(
        session.exec(select(func.count()).select_from(Indicator).where(*filters)).one()
    )
    rows = list(
        session.exec(
            select(Indicator)
            .where(*filters)
            .order_by(Indicator.detected_at.desc(), Indicator.id.asc())
            .offset(offset)
            .limit(limit)
        ).all()
    )

    items = _hydrate_findings(session, case.id or "", rows)
    return FindingListResponse(
        case_id=case.id or "",
        total=total,
        limit=limit,
        offset=offset,
        items=items,
    )


@router.get("/cases/{case_id}/findings/{finding_id}", response_model=FindingRead)
def get_case_finding(
    finding_id: str,
    case: Case = Depends(require_case_member),
    session: Session = Depends(get_session),
) -> FindingRead:
    """Retrieve a single finding strictly scoped to the authorized case."""
    parsed_finding_id = _parse_required_uuid(finding_id, "finding_id")
    indicator = session.exec(
        select(Indicator).where(
            Indicator.id == parsed_finding_id,
            Indicator.case_id == case.id,
        )
    ).first()
    if indicator is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Finding not found",
        )
    return _hydrate_findings(session, case.id or "", [indicator])[0]


@router.post("/cases/{case_id}/findings/{finding_id}/review", response_model=FindingRead)
def review_case_finding(
    finding_id: str,
    payload: FindingReviewRequest,
    case_and_user: tuple[Case, User] = Depends(_require_case_investigator_or_admin),
    session: Session = Depends(get_session),
) -> FindingRead:
    """
    Record an investigator review decision and optional priority override atomically
    with concurrency protection and append-only FindingReview / AuditLog entries.
    """
    case, user = case_and_user
    parsed_finding_id = _parse_required_uuid(finding_id, "finding_id")
    cleaned_notes = payload.notes.strip() if payload.notes is not None else None
    if cleaned_notes == "":
        cleaned_notes = None

    stmt = select(Indicator).where(
        Indicator.id == parsed_finding_id,
        Indicator.case_id == case.id,
    )
    bind = session.get_bind()
    if bind is not None and bind.dialect.name == "postgresql":
        stmt = stmt.with_for_update()

    indicator = session.exec(stmt).first()
    if indicator is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Finding not found",
        )

    if (
        payload.expected_status is not None
        and indicator.review_status != payload.expected_status.value
    ):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=(
                f"Finding review_status changed concurrently: expected "
                f"'{payload.expected_status.value}', found '{indicator.review_status}'"
            ),
        )
    if payload.expected_updated_at is not None and _normalize_utc(
        indicator.updated_at
    ) != _normalize_utc(payload.expected_updated_at):
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Finding was modified concurrently; refresh before reviewing",
        )

    prev_status = indicator.review_status
    next_status = payload.status.value
    allowed_next = ALLOWED_REVIEW_TRANSITIONS.get(prev_status, set())
    if next_status not in allowed_next:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail=f"Review transition from '{prev_status}' to '{next_status}' is not allowed",
        )

    prev_priority = indicator.priority
    next_priority = payload.priority if payload.priority is not None else prev_priority
    priority_changed = next_priority != prev_priority

    if next_status == ReviewTargetStatus.REJECTED.value and cleaned_notes is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Review notes are required when rejecting a finding",
        )
    if priority_changed and cleaned_notes is None:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="Review notes are required when overriding finding priority",
        )

    now_utc = datetime.now(timezone.utc)
    next_priority_overridden = bool(indicator.priority_overridden or priority_changed)

    # Atomic conditional update prevents silent concurrent overwrites across both SQLite and PostgreSQL
    upd_stmt = (
        update(Indicator)
        .where(
            Indicator.id == parsed_finding_id,
            Indicator.case_id == case.id,
            Indicator.review_status == prev_status,
        )
        .values(
            review_status=next_status,
            reviewed_by=user.id,
            reviewed_at=now_utc,
            priority=next_priority,
            priority_overridden=next_priority_overridden,
            updated_at=now_utc,
        )
    )
    upd_result = session.execute(upd_stmt)
    if upd_result.rowcount != 1:
        session.rollback()
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="Concurrent review detected; refresh and retry",
        )

    review_row = FindingReview(
        case_id=case.id or "",
        indicator_id=parsed_finding_id,
        reviewer_id=user.id or "",
        previous_status=prev_status,
        new_status=next_status,
        previous_priority=prev_priority,
        new_priority=next_priority,
        notes=cleaned_notes,
        created_at=now_utc,
    )
    session.add(review_row)

    audit(
        session,
        actor_id=user.id,
        case_id=case.id,
        action="FINDING_REVIEW",
        target_type="indicator",
        target_id=parsed_finding_id,
        details={
            "previous_status": prev_status,
            "new_status": next_status,
            "previous_priority": prev_priority.value,
            "new_priority": next_priority.value,
            "priority_overridden": next_priority_overridden,
            "has_notes": cleaned_notes is not None,
        },
        commit=False,
    )
    session.commit()

    session.expire_all()
    refreshed = session.exec(
        select(Indicator).where(
            Indicator.id == parsed_finding_id,
            Indicator.case_id == case.id,
        )
    ).one()
    return _hydrate_findings(session, case.id or "", [refreshed])[0]


@router.get("/cases/{case_id}/timeline", response_model=TimelineListResponse)
def list_case_timeline(
    case: Case = Depends(require_case_member),
    session: Session = Depends(get_session),
    evidence_id: Optional[str] = Query(default=None, max_length=128),
    event_type: Optional[str] = Query(default=None, max_length=128),
    date_from: Optional[datetime] = Query(default=None),
    date_to: Optional[datetime] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> TimelineListResponse:
    """List case-scoped timeline events chronologically with finding & evidence provenance."""
    cleaned_evidence_id = _parse_optional_uuid(evidence_id, "evidence_id")
    norm_from = _normalize_utc(date_from) if date_from is not None else None
    norm_to = _normalize_utc(date_to) if date_to is not None else None
    if norm_from is not None and norm_to is not None and norm_from > norm_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="date_from must not be after date_to",
        )

    filters: List[Any] = [TimelineEvent.case_id == case.id]
    if cleaned_evidence_id is not None:
        ev_in_case = session.exec(
            select(EvidenceFile.id).where(
                EvidenceFile.id == cleaned_evidence_id,
                EvidenceFile.case_id == case.id,
            )
        ).first()
        if ev_in_case is None:
            return TimelineListResponse(
                case_id=case.id or "",
                total=0,
                limit=limit,
                offset=offset,
                items=[],
            )
        filters.append(TimelineEvent.evidence_file_id == cleaned_evidence_id)

    cleaned_type = _clean_optional_str(event_type)
    if cleaned_type is not None:
        filters.append(func.lower(TimelineEvent.event_type) == cleaned_type.lower())

    if norm_from is not None:
        filters.append(TimelineEvent.event_time >= norm_from)
    if norm_to is not None:
        filters.append(TimelineEvent.event_time <= norm_to)

    total = int(
        session.exec(
            select(func.count()).select_from(TimelineEvent).where(*filters)
        ).one()
    )
    rows = list(
        session.exec(
            select(TimelineEvent)
            .where(*filters)
            .order_by(TimelineEvent.event_time.asc(), TimelineEvent.id.asc())
            .offset(offset)
            .limit(limit)
        ).all()
    )

    ev_ids = {row.evidence_file_id for row in rows if row.evidence_file_id}
    evidence_by_id = _load_evidence_map(session, case.id or "", ev_ids)

    ind_ids = {row.source_indicator_id for row in rows if row.source_indicator_id}
    indicators_by_id: Dict[str, Indicator] = {}
    if ind_ids:
        for id_chunk in _chunked(sorted(ind_ids)):
            ind_rows = session.exec(
                select(Indicator).where(
                    Indicator.case_id == case.id,
                    Indicator.id.in_(id_chunk),
                )
            ).all()
            for ind in ind_rows:
                if ind.id:
                    indicators_by_id[ind.id] = ind

    all_rel_msg_ids: Set[str] = set()
    for row in rows:
        if isinstance(row.related_message_ids, list):
            for mid in row.related_message_ids:
                if isinstance(mid, str) and mid:
                    all_rel_msg_ids.add(mid)
    valid_case_msg_ids: Set[str] = set()
    if all_rel_msg_ids:
        for m_chunk in _chunked(sorted(all_rel_msg_ids)):
            valid_rows = session.exec(
                select(Message.id).where(
                    Message.case_id == case.id,
                    Message.id.in_(m_chunk),
                )
            ).all()
            valid_case_msg_ids.update(rid for rid in valid_rows if rid)

    items: List[TimelineEventRead] = []
    for row in rows:
        ev = (
            evidence_by_id.get(row.evidence_file_id)
            if row.evidence_file_id
            else None
        )
        ind = (
            indicators_by_id.get(row.source_indicator_id)
            if row.source_indicator_id
            else None
        )
        filtered_rel_msgs = (
            [
                mid
                for mid in row.related_message_ids
                if isinstance(mid, str) and mid in valid_case_msg_ids
            ]
            if isinstance(row.related_message_ids, list)
            else []
        )
        items.append(
            TimelineEventRead(
                id=row.id or "",
                case_id=row.case_id,
                evidence_file_id=ev.id if ev is not None else None,
                source_indicator_id=ind.id if ind is not None else None,
                event_time=row.event_time,
                event_type=row.event_type,
                description=row.description,
                importance=row.importance,
                related_message_ids=filtered_rel_msgs,
                evidence=_to_provenance_evidence(ev) if ev is not None else None,
                finding=(
                    TimelineFindingRef(
                        id=ind.id or "",
                        indicator_type=ind.indicator_type,
                        priority=ind.priority,
                        review_status=ind.review_status,
                        evidence_stale=ind.evidence_stale,
                        strength_band=ind.strength_band,
                        detection_strength=ind.detection_strength,
                    )
                    if ind is not None
                    else None
                ),
                updated_at=row.updated_at,
            )
        )

    return TimelineListResponse(
        case_id=case.id or "",
        total=total,
        limit=limit,
        offset=offset,
        items=items,
    )
