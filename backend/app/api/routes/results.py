from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence

from fastapi import APIRouter, Depends, HTTPException, Query, status
from pydantic import BaseModel, Field
from sqlalchemy import func, or_
from sqlmodel import Session, select

from app.api.routes.cases import require_case_member
from app.core.database import get_session
from app.core.security import current_user
from app.models.database import (
    Case,
    Entity,
    EntityLink,
    EntityMessage,
    EvidenceFile,
    Message,
    User,
)

router = APIRouter(tags=["Results"])

MAX_ENTITY_SOURCE_MESSAGES = 50
_SQL_IN_CHUNK_SIZE = 500


def _normalize_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _escape_like(value: str) -> str:
    return value.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def _clean_optional_str(value: Optional[str]) -> Optional[str]:
    if value is None:
        return None
    stripped = value.strip()
    return stripped or None


def _chunked(values: Sequence[str], size: int = _SQL_IN_CHUNK_SIZE) -> Iterable[List[str]]:
    for idx in range(0, len(values), size):
        yield list(values[idx : idx + size])


def _sanitize_raw_metadata(raw: Any) -> Optional[Dict[str, Any]]:
    """Return only allowlisted, type-validated WhatsApp extraction metadata fields."""
    if not isinstance(raw, dict):
        return None

    sanitized: Dict[str, Any] = {}
    line_start = raw.get("line_start")
    if isinstance(line_start, int) and not isinstance(line_start, bool) and line_start >= 1:
        sanitized["line_start"] = line_start

    line_end = raw.get("line_end")
    if isinstance(line_end, int) and not isinstance(line_end, bool) and line_end >= 1:
        sanitized["line_end"] = line_end

    ts_raw = raw.get("ts_raw")
    if isinstance(ts_raw, str):
        sanitized["ts_raw"] = ts_raw

    tz_val = raw.get("tz")
    if isinstance(tz_val, str):
        sanitized["tz"] = tz_val

    is_system = raw.get("is_system")
    if isinstance(is_system, bool):
        sanitized["is_system"] = is_system

    return sanitized or None


class ProvenanceEvidence(BaseModel):
    evidence_id: str
    original_filename: str
    file_type: str
    source_label: Optional[str] = None
    sha256_hash: str
    uploaded_at: datetime


class MessageProvenance(BaseModel):
    case_id: str
    evidence_id: Optional[str] = None
    evidence: Optional[ProvenanceEvidence] = None
    line_start: Optional[int] = None
    line_end: Optional[int] = None
    ts_raw: Optional[str] = None
    tz: Optional[str] = None
    timestamp: Optional[datetime] = None


class MessageRead(BaseModel):
    id: str
    case_id: str
    evidence_file_id: Optional[str] = None
    source: str
    message_id_original: Optional[str] = None
    sender: Optional[str] = None
    receiver: Optional[str] = None
    timestamp: Optional[datetime] = None
    content: str
    is_media: bool
    raw_metadata: Optional[Dict[str, Any]] = None
    provenance: MessageProvenance


class MessageListResponse(BaseModel):
    case_id: str
    total: int
    limit: int
    offset: int
    items: List[MessageRead]


class EntitySourceMessageRef(BaseModel):
    message_id: str
    evidence_file_id: Optional[str] = None
    evidence_filename: Optional[str] = None
    source: str
    sender: Optional[str] = None
    timestamp: Optional[datetime] = None


class EntityLinkRead(BaseModel):
    id: str
    source_entity_id: str
    target_entity_id: str
    relation_type: str
    confidence: Optional[float] = None
    evidence: Optional[str] = None


class EntityProvenance(BaseModel):
    case_id: str
    first_seen_at: Optional[datetime] = None
    source_messages: List[EntitySourceMessageRef] = Field(default_factory=list)
    source_messages_total: int = 0
    source_messages_truncated: bool = False
    evidence_files: List[ProvenanceEvidence] = Field(default_factory=list)
    links: List[EntityLinkRead] = Field(default_factory=list)


class EntityRead(BaseModel):
    id: str
    case_id: str
    entity_type: str
    value: str
    normalized_value: Optional[str] = None
    confidence: Optional[float] = None
    first_seen_at: Optional[datetime] = None
    source_message_ids: List[str] = Field(default_factory=list)
    provenance: EntityProvenance


class EntityListResponse(BaseModel):
    case_id: str
    total: int
    limit: int
    offset: int
    items: List[EntityRead]


def _to_provenance_evidence(ev: EvidenceFile) -> ProvenanceEvidence:
    return ProvenanceEvidence(
        evidence_id=ev.id,
        original_filename=ev.original_filename,
        file_type=ev.file_type,
        source_label=ev.source_label,
        sha256_hash=ev.sha256_hash,
        uploaded_at=ev.uploaded_at,
    )


def _to_message_read(
    message: Message,
    evidence_by_id: Dict[str, EvidenceFile],
) -> MessageRead:
    raw = _sanitize_raw_metadata(message.raw_metadata)
    ev = (
        evidence_by_id.get(message.evidence_file_id)
        if message.evidence_file_id
        else None
    )
    if ev is not None and ev.case_id != message.case_id:
        ev = None

    verified_evidence_id = ev.id if ev is not None else None
    line_start = raw.get("line_start") if raw else None
    line_end = raw.get("line_end") if raw else None
    ts_raw = raw.get("ts_raw") if raw else None
    tz_val = raw.get("tz") if raw else None

    provenance = MessageProvenance(
        case_id=message.case_id,
        evidence_id=verified_evidence_id,
        evidence=_to_provenance_evidence(ev) if ev is not None else None,
        line_start=line_start,
        line_end=line_end,
        ts_raw=ts_raw,
        tz=tz_val,
        timestamp=message.timestamp,
    )

    return MessageRead(
        id=message.id,
        case_id=message.case_id,
        evidence_file_id=verified_evidence_id,
        source=message.source,
        message_id_original=message.message_id_original,
        sender=message.sender,
        receiver=message.receiver,
        timestamp=message.timestamp,
        content=message.content,
        is_media=message.is_media,
        raw_metadata=raw,
        provenance=provenance,
    )


def _load_evidence_map(
    session: Session,
    case_id: str,
    evidence_ids: set[str],
) -> Dict[str, EvidenceFile]:
    if not evidence_ids:
        return {}
    result: Dict[str, EvidenceFile] = {}
    for chunk in _chunked(sorted(evidence_ids)):
        rows = session.exec(
            select(EvidenceFile).where(
                EvidenceFile.case_id == case_id,
                EvidenceFile.id.in_(chunk),
            )
        ).all()
        for ev in rows:
            if ev.id:
                result[ev.id] = ev
    return result


def _hydrate_entities(
    session: Session,
    case_id: str,
    entities: List[Entity],
) -> List[EntityRead]:
    if not entities:
        return []

    entity_ids = [ent.id for ent in entities if ent.id]
    total_counts_by_entity: Dict[str, int] = {}
    sampled_msgs_by_entity: Dict[str, List[Message]] = {eid: [] for eid in entity_ids}
    evidence_ids_by_entity: Dict[str, set[str]] = {eid: set() for eid in entity_ids}
    all_evidence_ids: set[str] = set()

    # 1. Authoritative provenance from normalized entity_messages (O(1) bounded queries per page)
    for id_chunk in _chunked(entity_ids):
        count_rows = session.exec(
            select(
                EntityMessage.entity_id,
                func.count(func.distinct(EntityMessage.message_id)),
            )
            .join(Message, Message.id == EntityMessage.message_id)
            .where(
                EntityMessage.case_id == case_id,
                Message.case_id == case_id,
                EntityMessage.entity_id.in_(id_chunk),
            )
            .group_by(EntityMessage.entity_id)
        ).all()
        for eid, cnt in count_rows:
            total_counts_by_entity[eid] = int(cnt)

        ev_rows = session.exec(
            select(EntityMessage.entity_id, Message.evidence_file_id)
            .join(Message, Message.id == EntityMessage.message_id)
            .where(
                EntityMessage.case_id == case_id,
                Message.case_id == case_id,
                Message.evidence_file_id.is_not(None),
                EntityMessage.entity_id.in_(id_chunk),
            )
            .distinct()
        ).all()
        for eid, ev_id in ev_rows:
            if ev_id:
                evidence_ids_by_entity.setdefault(eid, set()).add(ev_id)
                all_evidence_ids.add(ev_id)

        rn = func.row_number().over(
            partition_by=EntityMessage.entity_id,
            order_by=(Message.timestamp.asc().nullslast(), Message.id.asc()),
        ).label("rn")
        ranked_sq = (
            select(
                EntityMessage.entity_id.label("entity_id"),
                Message.id.label("message_id"),
                rn,
            )
            .join(Message, Message.id == EntityMessage.message_id)
            .where(
                EntityMessage.case_id == case_id,
                Message.case_id == case_id,
                EntityMessage.entity_id.in_(id_chunk),
            )
            .subquery()
        )
        sampled_rows = session.exec(
            select(ranked_sq.c.entity_id, Message)
            .join(Message, Message.id == ranked_sq.c.message_id)
            .where(ranked_sq.c.rn <= MAX_ENTITY_SOURCE_MESSAGES)
            .order_by(
                ranked_sq.c.entity_id.asc(),
                Message.timestamp.asc().nullslast(),
                Message.id.asc(),
            )
        ).all()
        for eid, msg in sampled_rows:
            if msg.case_id == case_id:
                sampled_msgs_by_entity.setdefault(eid, []).append(msg)

    # 2. Transition compatibility fallback for legacy rows whose JSON source_message_ids
    #    have not yet been synced into entity_messages.
    legacy_msg_ids_by_entity: Dict[str, List[str]] = {}
    legacy_all_msg_ids: set[str] = set()
    for ent in entities:
        if not ent.id or total_counts_by_entity.get(ent.id, 0) > 0:
            continue
        deduped_ids = list(
            dict.fromkeys(
                mid for mid in (ent.source_message_ids or []) if isinstance(mid, str) and mid
            )
        )
        if deduped_ids:
            legacy_msg_ids_by_entity[ent.id] = deduped_ids
            legacy_all_msg_ids.update(deduped_ids)

    if legacy_all_msg_ids:
        legacy_msgs_by_id: Dict[str, Message] = {}
        for msg_chunk in _chunked(sorted(legacy_all_msg_ids)):
            rows = session.exec(
                select(Message).where(
                    Message.case_id == case_id,
                    Message.id.in_(msg_chunk),
                )
            ).all()
            for msg in rows:
                if msg.id and msg.case_id == case_id:
                    legacy_msgs_by_id[msg.id] = msg

        for eid, raw_ids in legacy_msg_ids_by_entity.items():
            resolved = [
                legacy_msgs_by_id[mid]
                for mid in raw_ids
                if mid in legacy_msgs_by_id
            ]
            resolved.sort(
                key=lambda m: (
                    m.timestamp is None,
                    _normalize_utc(m.timestamp)
                    if m.timestamp is not None
                    else datetime.max.replace(tzinfo=timezone.utc),
                    m.id or "",
                )
            )
            total_counts_by_entity[eid] = len(resolved)
            sampled_msgs_by_entity[eid] = resolved[:MAX_ENTITY_SOURCE_MESSAGES]
            for msg in resolved:
                if msg.evidence_file_id:
                    evidence_ids_by_entity.setdefault(eid, set()).add(msg.evidence_file_id)
                    all_evidence_ids.add(msg.evidence_file_id)

    evidence_by_id = _load_evidence_map(session, case_id, all_evidence_ids)

    # 3. Validate EntityLink rows so neither link.case_id nor endpoint entities cross cases
    candidate_links: List[EntityLink] = []
    endpoint_entity_ids: set[str] = set()
    for id_chunk in _chunked(entity_ids):
        link_rows = session.exec(
            select(EntityLink).where(
                EntityLink.case_id == case_id,
                or_(
                    EntityLink.source_entity_id.in_(id_chunk),
                    EntityLink.target_entity_id.in_(id_chunk),
                ),
            )
        ).all()
        for link in link_rows:
            candidate_links.append(link)
            if link.source_entity_id:
                endpoint_entity_ids.add(link.source_entity_id)
            if link.target_entity_id:
                endpoint_entity_ids.add(link.target_entity_id)

    valid_case_entity_ids: set[str] = set()
    if endpoint_entity_ids:
        for ent_chunk in _chunked(sorted(endpoint_entity_ids)):
            rows = session.exec(
                select(Entity.id).where(
                    Entity.case_id == case_id,
                    Entity.id.in_(ent_chunk),
                )
            ).all()
            valid_case_entity_ids.update(rid for rid in rows if rid)

    links_by_entity: Dict[str, List[EntityLink]] = {}
    seen_link_ids_by_entity: Dict[str, set[str]] = {}
    entity_id_set = set(entity_ids)
    for link in candidate_links:
        if (
            link.case_id != case_id
            or link.source_entity_id not in valid_case_entity_ids
            or link.target_entity_id not in valid_case_entity_ids
            or not link.id
        ):
            continue
        for target_eid in (link.source_entity_id, link.target_entity_id):
            if target_eid in entity_id_set:
                seen = seen_link_ids_by_entity.setdefault(target_eid, set())
                if link.id not in seen:
                    seen.add(link.id)
                    links_by_entity.setdefault(target_eid, []).append(link)

    results: List[EntityRead] = []
    for ent in entities:
        eid = ent.id or ""
        sampled_msgs = sampled_msgs_by_entity.get(eid, [])
        total_msgs = total_counts_by_entity.get(eid, 0)
        resolved_msg_ids = [msg.id for msg in sampled_msgs if msg.id]

        source_messages: List[EntitySourceMessageRef] = []
        for msg in sampled_msgs:
            ev = (
                evidence_by_id.get(msg.evidence_file_id)
                if msg.evidence_file_id
                else None
            )
            if ev is not None and ev.case_id != ent.case_id:
                ev = None
            verified_ev_id = ev.id if ev is not None else None
            source_messages.append(
                EntitySourceMessageRef(
                    message_id=msg.id,
                    evidence_file_id=verified_ev_id,
                    evidence_filename=ev.original_filename if ev is not None else None,
                    source=msg.source,
                    sender=msg.sender,
                    timestamp=msg.timestamp,
                )
            )

        ev_list = [
            evidence_by_id[ev_id]
            for ev_id in evidence_ids_by_entity.get(eid, set())
            if ev_id in evidence_by_id and evidence_by_id[ev_id].case_id == ent.case_id
        ]
        ev_list.sort(key=lambda e: (_normalize_utc(e.uploaded_at), e.id or ""))
        evidence_files = [_to_provenance_evidence(ev) for ev in ev_list]

        entity_links = [
            EntityLinkRead(
                id=link.id,
                source_entity_id=link.source_entity_id,
                target_entity_id=link.target_entity_id,
                relation_type=link.relation_type,
                confidence=link.confidence,
                evidence=link.evidence,
            )
            for link in links_by_entity.get(eid, [])
        ]

        results.append(
            EntityRead(
                id=eid,
                case_id=ent.case_id,
                entity_type=ent.entity_type,
                value=ent.value,
                normalized_value=ent.normalized_value,
                confidence=ent.confidence,
                first_seen_at=ent.first_seen_at,
                source_message_ids=resolved_msg_ids,
                provenance=EntityProvenance(
                    case_id=ent.case_id,
                    first_seen_at=ent.first_seen_at,
                    source_messages=source_messages,
                    source_messages_total=total_msgs,
                    source_messages_truncated=total_msgs > len(source_messages),
                    evidence_files=evidence_files,
                    links=entity_links,
                ),
            )
        )

    return results


@router.get("/cases/{case_id}/messages", response_model=MessageListResponse)
def list_case_messages(
    case: Case = Depends(require_case_member),
    session: Session = Depends(get_session),
    evidence_id: Optional[str] = Query(default=None, max_length=128),
    q: Optional[str] = Query(default=None, max_length=200),
    sender: Optional[str] = Query(default=None, max_length=200),
    source: Optional[str] = Query(default=None, max_length=64),
    date_from: Optional[datetime] = Query(default=None),
    date_to: Optional[datetime] = Query(default=None),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> MessageListResponse:
    """List extracted messages for an authorized case with filtering and pagination."""
    norm_from = _normalize_utc(date_from) if date_from is not None else None
    norm_to = _normalize_utc(date_to) if date_to is not None else None
    if norm_from is not None and norm_to is not None and norm_from > norm_to:
        raise HTTPException(
            status_code=status.HTTP_422_UNPROCESSABLE_CONTENT,
            detail="date_from must not be after date_to",
        )

    filters = [Message.case_id == case.id]
    cleaned_evidence_id = _clean_optional_str(evidence_id)
    if cleaned_evidence_id is not None:
        filters.append(Message.evidence_file_id == cleaned_evidence_id)

    cleaned_q = _clean_optional_str(q)
    if cleaned_q is not None:
        filters.append(Message.content.ilike(f"%{_escape_like(cleaned_q)}%", escape="\\"))

    cleaned_sender = _clean_optional_str(sender)
    if cleaned_sender is not None:
        filters.append(
            Message.sender.ilike(f"%{_escape_like(cleaned_sender)}%", escape="\\")
        )

    cleaned_source = _clean_optional_str(source)
    if cleaned_source is not None:
        filters.append(func.lower(Message.source) == cleaned_source.lower())

    if norm_from is not None:
        filters.append(Message.timestamp >= norm_from)
    if norm_to is not None:
        filters.append(Message.timestamp <= norm_to)

    total = session.exec(
        select(func.count()).select_from(Message).where(*filters)
    ).one()

    rows = list(
        session.exec(
            select(Message)
            .where(*filters)
            .order_by(Message.timestamp.asc().nullslast(), Message.id.asc())
            .offset(offset)
            .limit(limit)
        ).all()
    )

    ev_ids = {m.evidence_file_id for m in rows if m.evidence_file_id}
    evidence_by_id = _load_evidence_map(session, case.id, ev_ids)

    return MessageListResponse(
        case_id=case.id,
        total=int(total),
        limit=limit,
        offset=offset,
        items=[_to_message_read(msg, evidence_by_id) for msg in rows],
    )


@router.get("/cases/{case_id}/messages/{message_id}", response_model=MessageRead)
def get_case_message(
    message_id: str,
    case: Case = Depends(require_case_member),
    session: Session = Depends(get_session),
) -> MessageRead:
    """Retrieve a single message strictly within the authorized case."""
    message = session.exec(
        select(Message).where(
            Message.id == message_id,
            Message.case_id == case.id,
        )
    ).first()
    if message is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Message not found",
        )
    ev_ids = {message.evidence_file_id} if message.evidence_file_id else set()
    evidence_by_id = _load_evidence_map(session, case.id, ev_ids)
    return _to_message_read(message, evidence_by_id)


@router.get("/messages/{message_id}", response_model=MessageRead)
def get_message_by_id(
    message_id: str,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> MessageRead:
    """Retrieve an individual message while enforcing membership of its owning case."""
    message = session.get(Message, message_id)
    if message is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Message not found",
        )
    case = require_case_member(case_id=message.case_id, user=user, session=session)
    ev_ids = {message.evidence_file_id} if message.evidence_file_id else set()
    evidence_by_id = _load_evidence_map(session, case.id, ev_ids)
    return _to_message_read(message, evidence_by_id)


@router.get("/cases/{case_id}/entities", response_model=EntityListResponse)
def list_case_entities(
    case: Case = Depends(require_case_member),
    session: Session = Depends(get_session),
    entity_type: Optional[str] = Query(default=None, max_length=64),
    q: Optional[str] = Query(default=None, max_length=200),
    evidence_id: Optional[str] = Query(default=None, max_length=128),
    limit: int = Query(default=50, ge=1, le=200),
    offset: int = Query(default=0, ge=0),
) -> EntityListResponse:
    """List extracted entities for an authorized case using SQL filtering and bounded provenance."""
    filters = [Entity.case_id == case.id]
    cleaned_type = _clean_optional_str(entity_type)
    if cleaned_type is not None:
        filters.append(func.lower(Entity.entity_type) == cleaned_type.lower())

    cleaned_q = _clean_optional_str(q)
    if cleaned_q is not None:
        pattern = f"%{_escape_like(cleaned_q)}%"
        filters.append(
            or_(
                Entity.value.ilike(pattern, escape="\\"),
                Entity.normalized_value.ilike(pattern, escape="\\"),
            )
        )

    cleaned_evidence_id = _clean_optional_str(evidence_id)
    if cleaned_evidence_id is not None:
        filters.append(
            select(EntityMessage.id)
            .join(Message, Message.id == EntityMessage.message_id)
            .where(
                EntityMessage.entity_id == Entity.id,
                EntityMessage.case_id == case.id,
                Message.case_id == case.id,
                Message.evidence_file_id == cleaned_evidence_id,
            )
            .exists()
        )

    ordering = (
        Entity.first_seen_at.asc().nullslast(),
        Entity.entity_type.asc(),
        Entity.value.asc(),
        Entity.id.asc(),
    )

    total = int(
        session.exec(select(func.count()).select_from(Entity).where(*filters)).one()
    )
    page_rows = list(
        session.exec(
            select(Entity)
            .where(*filters)
            .order_by(*ordering)
            .offset(offset)
            .limit(limit)
        ).all()
    )

    items = _hydrate_entities(session, case.id, page_rows)
    return EntityListResponse(
        case_id=case.id,
        total=total,
        limit=limit,
        offset=offset,
        items=items,
    )


@router.get("/cases/{case_id}/entities/{entity_id}", response_model=EntityRead)
def get_case_entity(
    entity_id: str,
    case: Case = Depends(require_case_member),
    session: Session = Depends(get_session),
) -> EntityRead:
    """Retrieve a single entity strictly within the authorized case."""
    entity = session.exec(
        select(Entity).where(
            Entity.id == entity_id,
            Entity.case_id == case.id,
        )
    ).first()
    if entity is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Entity not found",
        )
    return _hydrate_entities(session, case.id, [entity])[0]


@router.get("/entities/{entity_id}", response_model=EntityRead)
def get_entity_by_id(
    entity_id: str,
    user: User = Depends(current_user),
    session: Session = Depends(get_session),
) -> EntityRead:
    """Retrieve an individual entity while enforcing membership of its owning case."""
    entity = session.get(Entity, entity_id)
    if entity is None:
        raise HTTPException(
            status_code=status.HTTP_404_NOT_FOUND,
            detail="Entity not found",
        )
    case = require_case_member(case_id=entity.case_id, user=user, session=session)
    return _hydrate_entities(session, case.id, [entity])[0]
