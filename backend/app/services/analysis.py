import re
from collections import defaultdict
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, delete, select

from app.models.database import Entity, EntityMessage, Message

_SQL_IN_CHUNK_SIZE = 500


def _chunked(values: Sequence[str], size: int = _SQL_IN_CHUNK_SIZE) -> Iterable[List[str]]:
    for idx in range(0, len(values), size):
        yield list(values[idx : idx + size])


def _is_entity_message_unique_conflict(exc: IntegrityError) -> bool:
    """Return True only for (entity_id, message_id) uniqueness conflicts."""
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    constraint_name = getattr(diag, "constraint_name", None)
    if constraint_name == "uq_entity_message_entity_msg":
        return True
    msg = str(orig or exc).lower()
    if "uq_entity_message_entity_msg" in msg:
        return True
    return (
        "unique constraint failed" in msg
        and "entity_messages.entity_id" in msg
        and "entity_messages.message_id" in msg
    )


EMAIL_RE = re.compile(
    r"\b[A-Za-z0-9._%+-]+@[A-Za-z0-9.-]+\.[A-Za-z]{2,}\b"
)

PHONE_RE = re.compile(
    r"(?<!\w)(?:\+?\d[\d\s().-]{7,}\d)(?!\w)"
)

URL_RE = re.compile(
    r"\b(?:https?://|www\.)[^\s<>\"]+",
    re.IGNORECASE,
)

USERNAME_RE = re.compile(
    r"(?<!\w)@[A-Za-z0-9_]{3,30}\b"
)


def _normalize_entity(entity_type: str, value: str) -> str:
    """Return a comparison-friendly representation of an entity."""
    cleaned = value.strip().strip(".,;:!?()[]{}<>")

    if entity_type in {"email", "username"}:
        return cleaned.lower()

    if entity_type == "phone":
        return re.sub(r"\D", "", cleaned)

    if entity_type == "url":
        return cleaned.rstrip(".,;:!?").lower()

    return cleaned.casefold()


def _extract_entities_from_message(message: Message) -> List[Tuple[str, str]]:
    """Extract conservative, directly observable entities from one message."""
    found: List[Tuple[str, str]] = []

    if message.sender and not (message.raw_metadata or {}).get("is_system"):
        sender = message.sender.strip()
        if sender:
            found.append(("person", sender))

    content = message.content or ""

    patterns = (
        ("email", EMAIL_RE),
        ("phone", PHONE_RE),
        ("url", URL_RE),
        ("username", USERNAME_RE),
    )

    for entity_type, pattern in patterns:
        for match in pattern.finditer(content):
            value = match.group(0).strip()
            normalized = _normalize_entity(entity_type, value)

            if normalized:
                found.append((entity_type, value))

    return found


def add_entity_message_link(
    session: Session,
    *,
    entity: Entity,
    message: Message,
) -> EntityMessage:
    """
    Create a normalized EntityMessage link after verifying same-case consistency.
    Idempotent under concurrent unique conflicts via nested savepoint recovery.
    """
    if not entity.id or not message.id:
        raise ValueError("Entity and Message must be persisted before linking")
    if entity.case_id != message.case_id:
        raise ValueError(
            f"Refusing cross-case EntityMessage link: entity_case={entity.case_id} message_case={message.case_id}"
        )
    existing = session.exec(
        select(EntityMessage).where(
            EntityMessage.entity_id == entity.id,
            EntityMessage.message_id == message.id,
        )
    ).first()
    if existing is not None:
        return existing

    link = EntityMessage(
        case_id=entity.case_id,
        entity_id=entity.id,
        message_id=message.id,
    )
    try:
        with session.begin_nested():
            session.add(link)
            session.flush()
        return link
    except IntegrityError as exc:
        if not _is_entity_message_unique_conflict(exc):
            raise
        winner = session.exec(
            select(EntityMessage).where(
                EntityMessage.entity_id == entity.id,
                EntityMessage.message_id == message.id,
            )
        ).first()
        if winner is not None:
            return winner
        raise


def _sync_entity_messages(
    session: Session,
    *,
    case_id: str,
    entity_message_pairs: Dict[str, List[str]],
    valid_messages_by_id: Dict[str, Message],
) -> None:
    """
    Synchronize normalized EntityMessage rows from extracted entity->message links.
    EntityMessage is the authoritative store; Entity.source_message_ids is kept synchronized
    during transition compatibility.
    """
    if not entity_message_pairs:
        return

    entity_ids = list(entity_message_pairs.keys())
    existing_links: List[EntityMessage] = []
    for entity_chunk in _chunked(entity_ids):
        existing_links.extend(
            session.exec(
                select(EntityMessage).where(
                    EntityMessage.case_id == case_id,
                    EntityMessage.entity_id.in_(entity_chunk),
                )
            ).all()
        )

    existing_by_pair: Dict[Tuple[str, str], EntityMessage] = {
        (row.entity_id, row.message_id): row for row in existing_links
    }
    desired_pairs: Set[Tuple[str, str]] = set()

    for entity_id, msg_ids in entity_message_pairs.items():
        for mid in msg_ids:
            msg = valid_messages_by_id.get(mid)
            if msg is None or msg.case_id != case_id:
                raise ValueError(
                    f"Refusing cross-case or missing message link: entity={entity_id} message={mid}"
                )
            desired_pairs.add((entity_id, mid))

    stale_ids = [
        link.id
        for pair, link in existing_by_pair.items()
        if pair not in desired_pairs and link.id is not None
    ]
    for stale_chunk in _chunked(stale_ids):
        session.exec(
            delete(EntityMessage).where(EntityMessage.id.in_(stale_chunk))
        )

    for entity_id, mid in sorted(desired_pairs):
        if (entity_id, mid) not in existing_by_pair:
            session.add(
                EntityMessage(
                    case_id=case_id,
                    entity_id=entity_id,
                    message_id=mid,
                )
            )


def extract_case_entities(
    session: Session,
    case_id: str,
) -> int:
    """Extract entities from messages and persist them without duplicates."""
    messages = session.exec(
        select(Message)
        .where(Message.case_id == case_id)
        .order_by(Message.timestamp, Message.id)
    ).all()
    messages_by_id = {m.id: m for m in messages if m.id}

    grouped: Dict[Tuple[str, str], Dict[str, object]] = defaultdict(
        lambda: {"value": "", "message_ids": [], "timestamps": []}
    )

    for message in messages:
        for entity_type, value in _extract_entities_from_message(message):
            normalized = _normalize_entity(entity_type, value)
            key = (entity_type, normalized)

            grouped[key]["value"] = value
            grouped[key]["message_ids"].append(message.id)

            if message.timestamp is not None:
                grouped[key]["timestamps"].append(message.timestamp)

    existing = session.exec(
        select(Entity).where(Entity.case_id == case_id)
    ).all()

    existing_by_key = {
        (entity.entity_type, entity.normalized_value or _normalize_entity(
            entity.entity_type, entity.value
        )): entity
        for entity in existing
    }

    persisted_entities: List[Tuple[Entity, List[str]]] = []
    for (entity_type, normalized), data in grouped.items():
        entity = existing_by_key.get((entity_type, normalized))
        message_ids = sorted(set(data["message_ids"]))
        timestamps = data["timestamps"]

        if entity is None:
            entity = Entity(
                case_id=case_id,
                entity_type=entity_type,
                value=str(data["value"]),
                normalized_value=normalized,
                confidence=0.95 if entity_type != "person" else 0.90,
                first_seen_at=min(timestamps) if timestamps else None,
                source_message_ids=message_ids,
            )
        else:
            entity.source_message_ids = message_ids
            entity.value = str(data["value"])
            entity.normalized_value = normalized

            if timestamps:
                current = entity.first_seen_at
                entity.first_seen_at = (
                    min([current, *timestamps]) if current else min(timestamps)
                )

        session.add(entity)
        persisted_entities.append((entity, message_ids))

    # Clear stale references for existing entities no longer mentioned in any message
    for key, entity in existing_by_key.items():
        if key not in grouped and entity.id:
            entity.source_message_ids = []
            session.add(entity)
            persisted_entities.append((entity, []))

    session.flush()
    entity_message_pairs = {
        entity.id: msg_ids for entity, msg_ids in persisted_entities if entity.id
    }
    _sync_entity_messages(
        session,
        case_id=case_id,
        entity_message_pairs=entity_message_pairs,
        valid_messages_by_id=messages_by_id,
    )
    session.flush()
    return len(grouped)
