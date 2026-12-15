import hashlib
import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence
from zoneinfo import ZoneInfo

from sqlmodel import Session, delete, select

from app.models.database import (
    AuditLog,
    EntityMessage,
    EvidenceFile,
    Indicator,
    IndicatorMessage,
    Message,
)
from app.services.custody import audit

_SQL_IN_CHUNK_SIZE = 500


def _chunked(values: Sequence[str], size: int = _SQL_IN_CHUNK_SIZE) -> Iterable[List[str]]:
    for idx in range(0, len(values), size):
        yield list(values[idx : idx + size])


def _normalize_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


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


def _build_evidence_file_snapshot(
    session: Session,
    *,
    case_id: str,
    evidence_file_id: str,
) -> Dict[str, Any]:
    ev = session.get(EvidenceFile, evidence_file_id)
    if ev is None or ev.case_id != case_id:
        return {"evidence_id": evidence_file_id, "missing": True}
    return {
        "evidence_id": ev.id,
        "original_filename": ev.original_filename,
        "sha256_hash": ev.sha256_hash,
        "file_type": ev.file_type,
        "source_label": ev.source_label,
        "uploaded_at": _normalize_utc(ev.uploaded_at).isoformat(),
    }


def _extract_legacy_single_snapshot(snapshot: Dict[str, Any]) -> Dict[str, Any]:
    """Return a clean single-evidence snapshot dict from a legacy top-level snapshot."""
    return {
        key: snapshot[key]
        for key in (
            "captured_at",
            "reason",
            "evidence_file_id",
            "evidence_file",
            "message_ids",
            "messages",
        )
        if key in snapshot
    }


def _preserve_reviewed_indicator_snapshots(
    session: Session,
    *,
    case_id: str,
    evidence_file_id: str,
    old_messages: Sequence[Message],
) -> None:
    """
    Freeze write-once immutable per-evidence snapshots on reviewed Indicators before
    their supporting Message rows for `evidence_file_id` are deleted/replaced during
    WhatsApp re-extraction.

    Snapshot layout:
    - Top-level keys (`captured_at`, `reason`, `evidence_file_id`, `evidence_file`,
      `message_ids`, `messages`) retain the first captured evidence snapshot for
      backward compatibility and are never overwritten.
    - `by_evidence[evidence_file_id]` holds write-once per-evidence snapshots so
      subsequent re-extraction of another evidence file linked to the same indicator
      preserves its own snapshot independently without altering prior entries.

    Runs strictly within the caller's transaction (flush-only, never commits).
    """
    old_msgs_by_id = {
        m.id: m
        for m in old_messages
        if m.id and m.case_id == case_id and m.evidence_file_id == evidence_file_id
    }
    if not old_msgs_by_id:
        return

    old_msg_ids = sorted(old_msgs_by_id.keys())
    candidate_indicator_ids: set[str] = set()

    for msg_chunk in _chunked(old_msg_ids):
        linked_ind_ids = session.exec(
            select(IndicatorMessage.indicator_id)
            .where(
                IndicatorMessage.case_id == case_id,
                IndicatorMessage.message_id.in_(msg_chunk),
            )
            .distinct()
        ).all()
        candidate_indicator_ids.update(iid for iid in linked_ind_ids if iid)

    # Legacy fallback applies ONLY to reviewed indicators in this case with zero
    # normalized IndicatorMessage rows.
    legacy_candidates = session.exec(
        select(Indicator.id, Indicator.evidence_file_id, Indicator.evidence_message_ids).where(
            Indicator.case_id == case_id,
            Indicator.review_status != "pending",
            ~select(IndicatorMessage.id)
            .where(IndicatorMessage.indicator_id == Indicator.id)
            .exists(),
        )
    ).all()
    for ind_id, ind_ev_id, raw_legacy_ids in legacy_candidates:
        if not ind_id:
            continue
        if isinstance(raw_legacy_ids, list) and any(
            isinstance(mid, str) and mid in old_msgs_by_id for mid in raw_legacy_ids
        ):
            candidate_indicator_ids.add(ind_id)
        elif ind_ev_id == evidence_file_id and not isinstance(raw_legacy_ids, list):
            candidate_indicator_ids.add(ind_id)

    if not candidate_indicator_ids:
        return

    reviewed_indicators: List[Indicator] = []
    for ind_chunk in _chunked(sorted(candidate_indicator_ids)):
        reviewed_indicators.extend(
            session.exec(
                select(Indicator).where(
                    Indicator.case_id == case_id,
                    Indicator.id.in_(ind_chunk),
                    Indicator.review_status != "pending",
                )
            ).all()
        )
    if not reviewed_indicators:
        return

    evidence_info = _build_evidence_file_snapshot(
        session, case_id=case_id, evidence_file_id=evidence_file_id
    )
    now_utc = datetime.now(timezone.utc)
    now_iso = now_utc.isoformat()

    for indicator in sorted(reviewed_indicators, key=lambda item: item.id or ""):
        if not indicator.id:
            continue

        existing_snap = (
            dict(indicator.evidence_snapshot)
            if isinstance(indicator.evidence_snapshot, dict)
            else None
        )

        # Build current per-evidence map cleanly while preserving legacy snapshots
        existing_by_ev: Dict[str, Any] = {}
        if existing_snap is not None:
            raw_by_ev = existing_snap.get("by_evidence")
            if isinstance(raw_by_ev, dict):
                existing_by_ev = {
                    str(k): v for k, v in raw_by_ev.items() if isinstance(v, dict)
                }
            else:
                legacy_ev_id = existing_snap.get("evidence_file_id")
                if isinstance(legacy_ev_id, str) and legacy_ev_id:
                    existing_by_ev[legacy_ev_id] = _extract_legacy_single_snapshot(
                        existing_snap
                    )

        # Write-once guarantee per evidence_file_id
        if evidence_file_id in existing_by_ev:
            if not indicator.evidence_stale:
                indicator.evidence_stale = True
                indicator.evidence_stale_at = indicator.evidence_stale_at or now_utc
                indicator.updated_at = now_utc
                session.add(indicator)
            continue

        # Restrict normalized link resolution strictly to old_msg_ids of this evidence file
        im_rows: List[IndicatorMessage] = []
        for msg_chunk in _chunked(old_msg_ids):
            im_rows.extend(
                session.exec(
                    select(IndicatorMessage).where(
                        IndicatorMessage.case_id == case_id,
                        IndicatorMessage.indicator_id == indicator.id,
                        IndicatorMessage.message_id.in_(msg_chunk),
                    )
                ).all()
            )

        role_by_msg_id: Dict[str, str] = {}
        for im in im_rows:
            if not im.message_id or im.message_id not in old_msgs_by_id:
                continue
            prev_role = role_by_msg_id.get(im.message_id)
            if prev_role != "primary":
                role_by_msg_id[im.message_id] = (
                    "primary" if im.role == "primary" else "context"
                )

        if not role_by_msg_id:
            has_any_im_links = (
                session.exec(
                    select(IndicatorMessage.id).where(
                        IndicatorMessage.case_id == case_id,
                        IndicatorMessage.indicator_id == indicator.id,
                    )
                ).first()
                is not None
            )
            if not has_any_im_links and isinstance(indicator.evidence_message_ids, list):
                for raw_mid in indicator.evidence_message_ids:
                    if (
                        isinstance(raw_mid, str)
                        and raw_mid in old_msgs_by_id
                        and raw_mid not in role_by_msg_id
                    ):
                        role_by_msg_id[raw_mid] = "primary"

        # Every resolved message is guaranteed to belong strictly to (case_id, evidence_file_id)
        resolved_msgs = [
            old_msgs_by_id[mid] for mid in role_by_msg_id if mid in old_msgs_by_id
        ]
        resolved_msgs.sort(
            key=lambda m: (
                m.timestamp is None,
                _normalize_utc(m.timestamp)
                if m.timestamp is not None
                else datetime.max.replace(tzinfo=timezone.utc),
                m.id or "",
            )
        )

        snapshot_messages = [
            {
                "message_id": msg.id,
                "role": role_by_msg_id.get(msg.id, "primary"),
                "evidence_file_id": msg.evidence_file_id,
                "source": msg.source,
                "sender": msg.sender,
                "timestamp": (
                    _normalize_utc(msg.timestamp).isoformat()
                    if msg.timestamp is not None
                    else None
                ),
                "content": msg.content,
                "content_sha256": hashlib.sha256(
                    (msg.content or "").encode("utf-8")
                ).hexdigest(),
                "raw_metadata": _sanitize_raw_metadata(msg.raw_metadata),
            }
            for msg in resolved_msgs
        ]

        ev_entry = {
            "captured_at": now_iso,
            "reason": "whatsapp_reextracted",
            "evidence_file_id": evidence_file_id,
            "evidence_file": evidence_info,
            "message_ids": [item["message_id"] for item in snapshot_messages],
            "messages": snapshot_messages,
        }

        updated_by_ev = {**existing_by_ev, evidence_file_id: ev_entry}
        if existing_snap is None:
            new_snapshot: Dict[str, Any] = {
                **ev_entry,
                "by_evidence": updated_by_ev,
            }
        else:
            # Preserve existing top-level fields untouched; add only the new evidence entry
            new_snapshot = {
                **existing_snap,
                "by_evidence": updated_by_ev,
            }

        indicator.evidence_snapshot = new_snapshot
        indicator.evidence_stale = True
        if indicator.evidence_stale_at is None:
            indicator.evidence_stale_at = now_utc
        indicator.updated_at = now_utc
        session.add(indicator)

        existing_stale_audits = session.exec(
            select(AuditLog.details).where(
                AuditLog.case_id == case_id,
                AuditLog.action == "FINDING_EVIDENCE_STALE",
                AuditLog.target_type == "indicator",
                AuditLog.target_id == indicator.id,
            )
        ).all()
        already_audited_for_ev = any(
            isinstance(det, dict) and det.get("evidence_file_id") == evidence_file_id
            for det in existing_stale_audits
        )
        if not already_audited_for_ev:
            audit(
                session,
                actor_id=None,
                case_id=case_id,
                action="FINDING_EVIDENCE_STALE",
                target_type="indicator",
                target_id=indicator.id,
                details={
                    "evidence_file_id": evidence_file_id,
                    "snapshot_message_count": len(snapshot_messages),
                    "evidence_sha256": (
                        evidence_info.get("sha256_hash")
                        if not evidence_info.get("missing")
                        else None
                    ),
                },
                commit=False,
            )

    session.flush()

# Matches Android WhatsApp export header lines:
# e.g. "04/05/2026, 14:30 - Alice: Hello" or "4/5/2026, 2:30 pm - Messages are encrypted."
_HEADER_RE = re.compile(
    r"^(\d{1,2})/(\d{1,2})/(\d{2,4}),\s+"
    r"(\d{1,2}):(\d{2})(?:[\s\u202f\xa0]*([ap]m))?\s+-\s+(.*)$",
    re.IGNORECASE,
)


def _parse_whatsapp_timestamp(
    part1: str,
    part2: str,
    year_str: str,
    hour_str: str,
    minute_str: str,
    ampm: Optional[str],
    *,
    date_order: str,
    tz_name: str,
) -> datetime:
    year = int(year_str)
    if len(year_str) == 2:
        year += 2000

    first = int(part1)
    second = int(part2)
    if date_order == "mm/dd":
        month, day = first, second
    else:
        day, month = first, second

    hour = int(hour_str)
    minute = int(minute_str)
    if ampm is not None:
        meridiem = ampm.lower()
        if meridiem == "am":
            if hour == 12:
                hour = 0
        elif meridiem == "pm":
            if hour != 12:
                hour += 12

    local_dt = datetime(year, month, day, hour, minute, tzinfo=ZoneInfo(tz_name))
    return local_dt.astimezone(timezone.utc)


def parse_whatsapp_text(
    text: str,
    *,
    date_order: str = "dd/mm",
    tz_name: str = "Asia/Kolkata",
) -> List[Dict[str, Any]]:
    """Parse Android WhatsApp export text into structured message dicts with UTC timestamps."""
    if date_order not in ("dd/mm", "mm/dd"):
        raise ValueError(f"Unsupported dateOrder: {date_order}")

    # Strip optional UTF-8 BOM
    if text.startswith("\ufeff"):
        text = text[1:]

    records: List[Dict[str, Any]] = []
    lines = text.splitlines()

    for line_no, raw_line in enumerate(lines, start=1):
        match = _HEADER_RE.match(raw_line)
        if match:
            part1, part2, year_str, hour_str, minute_str, ampm, body = match.groups()
            ts_raw = raw_line.split(" - ", 1)[0]
            ts_utc = _parse_whatsapp_timestamp(
                part1,
                part2,
                year_str,
                hour_str,
                minute_str,
                ampm,
                date_order=date_order,
                tz_name=tz_name,
            )

            if ": " in body:
                sender, content = body.split(": ", 1)
                is_system = False
            else:
                sender = None
                content = body
                is_system = True

            records.append(
                {
                    "sender": sender,
                    "timestamp": ts_utc,
                    "content": content,
                    "is_media": content.strip() == "<Media omitted>",
                    "raw_metadata": {
                        "line_start": line_no,
                        "line_end": line_no,
                        "ts_raw": ts_raw,
                        "tz": tz_name,
                        "is_system": is_system,
                    },
                }
            )
        elif records:
            records[-1]["content"] = f"{records[-1]['content']}\n{raw_line}"
            records[-1]["raw_metadata"]["line_end"] = line_no

    return records


def extract_whatsapp_file(
    session: Session,
    *,
    case_id: str,
    evidence_file_id: str,
    file_path: Path,
    date_order: str = "dd/mm",
    tz_name: str = "Asia/Kolkata",
) -> List[Message]:
    """Read a WhatsApp .txt export and insert parsed Message rows into the database."""
    text = file_path.read_text(encoding="utf-8-sig")
    parsed = parse_whatsapp_text(text, date_order=date_order, tz_name=tz_name)

    old_messages = session.exec(
        select(Message).where(
            Message.case_id == case_id,
            Message.evidence_file_id == evidence_file_id,
        )
    ).all()
    if old_messages:
        _preserve_reviewed_indicator_snapshots(
            session,
            case_id=case_id,
            evidence_file_id=evidence_file_id,
            old_messages=old_messages,
        )
        old_msg_ids = [m.id for m in old_messages if m.id]
        for msg_chunk in _chunked(old_msg_ids):
            session.exec(
                delete(EntityMessage).where(EntityMessage.message_id.in_(msg_chunk))
            )
            session.exec(
                delete(IndicatorMessage).where(
                    IndicatorMessage.message_id.in_(msg_chunk)
                )
            )
        session.exec(
            delete(Message).where(
                Message.case_id == case_id,
                Message.evidence_file_id == evidence_file_id,
            )
        )

    messages: List[Message] = []
    for item in parsed:
        msg = Message(
            case_id=case_id,
            evidence_file_id=evidence_file_id,
            source="whatsapp",
            sender=item["sender"],
            timestamp=item["timestamp"],
            content=item["content"],
            is_media=item["is_media"],
            raw_metadata=item["raw_metadata"],
        )
        session.add(msg)
        messages.append(msg)

    session.flush()
    return messages
