import re
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, List, Optional
from zoneinfo import ZoneInfo

from sqlmodel import Session, delete

from app.models.database import Message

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

    session.exec(
        delete(Message).where(Message.evidence_file_id == evidence_file_id)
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
