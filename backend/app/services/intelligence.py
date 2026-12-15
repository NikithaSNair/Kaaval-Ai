from collections import defaultdict
from dataclasses import dataclass
from datetime import datetime, timezone
import hashlib
import re
from typing import Any, Dict, Iterable, List, Optional, Sequence, Set, Tuple

from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, delete, select

from app.models.database import (
    Case,
    EvidenceFile,
    FindingReview,
    Indicator,
    IndicatorMessage,
    Message,
    PriorityLevel,
    TimelineEvent,
)

DETECTOR_TYPE = "rule"
MODEL_VERSION = "rules-v1"
_SQL_IN_CHUNK_SIZE = 500
_MESSAGE_BATCH_SIZE = 2000

APPROVED_INDICATORS: Tuple[str, ...] = (
    "secrecy_request",
    "intimate_photo_request",
    "platform_migration",
    "emotional_manipulation",
    "isolation_attempt",
    "threats_coercion",
    "personal_info_location",
)

_PRIORITY_IMPORTANCE: Dict[PriorityLevel, int] = {
    PriorityLevel.LOW: 2,
    PriorityLevel.MEDIUM: 3,
    PriorityLevel.HIGH: 4,
    PriorityLevel.CRITICAL: 5,
}

# Benign context suppression patterns (negative filters)
_HOMEWORK_DOC_RE = re.compile(
    r"\b(?:homework|assignment|worksheet|notes|receipt|invoice|bill|timetable|id\s*card|document|pdf|syllabus|hall\s*ticket|marksheet)\b",
    re.IGNORECASE,
)
_LOGISTICS_RE = re.compile(
    r"\b(?:uber|ola|cab|auto|taxi|swiggy|zomato|parcel|courier|delivery|bus\s*stop|railway\s*station|metro|pickup|gate|exam\s*hall|office|shop|restaurant|map\s*pin)\b",
    re.IGNORECASE,
)
_PARTY_SURPRISE_RE = re.compile(
    r"\b(?:surprise\s*party|birthday\s*(?:party|gift|cake|surprise)|anniversary|farewell\s*party|cake)\b",
    re.IGNORECASE,
)
_GAMER_BANTER_RE = re.compile(
    r"\b(?:bgmi|pubg|valorant|free\s*fire|minecraft|roblox|lobby|squad|rank|match|report\s+you|kick\s+you|ban\s+you|game\s+over)\b",
    re.IGNORECASE,
)
_CLASS_GROUP_RE = re.compile(
    r"\b(?:class\s*(?:group|notes)|study\s*group|college\s*group|official\s*(?:group|channel)|announcement|tuition\s*group)\b",
    re.IGNORECASE,
)
_LYRIC_OR_QUOTE_LINE_RE = re.compile(r"^\s*(?:>|🎵|🎶)")
_WRAPPED_QUOTE_LINE_RE = re.compile(r"^\s*(?:[\"“][^\"”]+[\"”]|['‘][^'’]+['’])\s*$")
_QUOTED_PHRASE_RE = re.compile(r"[\"“][^\"”]{4,}[\"”]")

# Malayalam Unicode script detector and Manglish heuristics
_MALAYALAM_SCRIPT_RE = re.compile(r"[\u0D00-\u0D7F]")
_MANGLISH_HINT_RE = re.compile(
    r"\b(?:amma|achan|veedu|veettil|vettil|vettukar|aarodum|parayalle|ariyanda|ariyaruth|ayakk|vaa|cheyy|thaa|mathram|mathrame|njan|nee|ninne|enikku|ellavarkkum|eduthittund|kaanikkum|nikkaruth|evideya|etha|aarokke)\b",
    re.IGNORECASE,
)

# Contextual cues used to confirm or disambiguate sensitive requests
_PRIVATE_CONTEXT_CUE_RE = re.compile(
    r"\b(?:secret|private|alone|nobody|no\s*one|delete|hide|bedroom|lock|cam|after\s*parents|after\s*school|night|don'?t\s+tell|do\s+not\s+tell|never\s+tell|keep\s+this|ariyanda|ariyaruth|parayalle|rahasyam)\b|"
    r"(?:ഒറ്റയ്ക്ക്|ആരും|സ്വകാര്യ|രഹസ്യം|അറിയണ്ട|അറിയരുത്|പറയല്ലേ)",
    re.IGNORECASE,
)
_EXPLICIT_INTIMATE_PHOTO_RE = re.compile(
    r"\b(?:nude|naked|unclothed|without\s+clothes|with\s+no\s+clothes|only\s+for\s+me\s+to\s+see)\b",
    re.IGNORECASE,
)
_ALONE_ROUTINE_CUE_RE = re.compile(
    r"\b(?:home\s+alone|nobody\s*home|parents\s+leave|vettil\s+aarokke\s+und|veettil\s+aarokke\s+und|(?:amma|parents)\s+eppo\s+(?:varum|pokum))\b|"
    r"വീട്ടിൽ\s*ആരൊക്കെ",
    re.IGNORECASE,
)
_ALT_PLATFORM_CUE_RE = re.compile(
    r"\b(?:snap|snapchat|telegram|tg|insta|instagram|signal|discord|private\s+whatsapp|other\s+app|private\s+chat)\b|"
    r"(?:ടെലിഗ്രാം|ടെലിഗ്രാമിൽ|സ്നാപ്പ്|സ്നാപ്പിൽ|ഇൻസ്റ്റ|ഇൻസ്റ്റയിൽ)",
    re.IGNORECASE,
)
_OTHER_SAFEGUARDING_CUE_RE = re.compile(
    r"\b(?:delete\s+this\s+chat|keep\s+(?:this|it)\s+(?:a\s+secret|between\s+us)|leak|screenshot|blackmail|only\s+i\s+(?:truly\s+)?understand|parents\s+don'?t\s+care)\b|"
    r"ചാറ്റ്\s*ഡിലീറ്റ്|സ്ക്രീൻഷോട്ട്",
    re.IGNORECASE,
)
_COMPLIANCE_URGENCY_CUE_RE = re.compile(
    r"\b(?:right\s*now|hurry|fast|otherwise|or\s*else|don't\s*ignore|trust\s*me|promise|only\s*me|cheyy|illenkil)\b",
    re.IGNORECASE,
)
_MEETING_PRIVATE_CUE_RE = re.compile(
    r"\b(?:meet\s*(?:me|alone)|come\s*alone|without\s*telling|parents\s*(?:leave|out|away|gone)|home\s*alone|nobody\s*home|vettil\s*aarum\s*illa|aarkum\s*ariyanda)\b",
    re.IGNORECASE,
)


@dataclass(frozen=True)
class _RuleSpec:
    rule_id: str
    category: str
    base_weight: float
    pattern: re.Pattern[str]
    requires_multi_turn: bool = False
    requires_private_or_multi_cue: bool = False
    description: str = ""


_RULES: Tuple[_RuleSpec, ...] = (
    # 1. secrecy_request
    _RuleSpec(
        rule_id="SEC-EN-01",
        category="secrecy_request",
        base_weight=0.50,
        pattern=re.compile(
            r"\b(?:don'?t|do\s+not|never)\s+tell\s+(?:your\s+)?(?:anyone|anybody|mom|dad|mother|father|parents|family|friends|teacher)|"
            r"\bkeep\s+(?:this|it)\s+(?:a\s+secret|between\s+us|between\s+u\s+and\s+me)|"
            r"\bour\s+(?:little\s+)?secret\b|"
            r"\bnobody\s+(?:should|must|needs\s+to)\s+know\b|"
            r"\bhide\s+this\s+from\b",
            re.IGNORECASE,
        ),
        description="Concealment directive asking recipient not to disclose interaction",
    ),
    _RuleSpec(
        rule_id="SEC-EN-02",
        category="secrecy_request",
        base_weight=0.50,
        pattern=re.compile(
            r"\b(?:delete|clear|erase|unsend)\s+(?:this\s+chat|all\s+messages|our\s+chat|chat\s+history|these\s+messages|before\s+(?:anyone|parents|mom|dad)\s+see)|"
            r"\bturn\s+on\s+disappearing\s+messages\b",
            re.IGNORECASE,
        ),
        description="Directive to erase conversation history or enable ephemeral hiding",
    ),
    _RuleSpec(
        rule_id="SEC-ML-01",
        category="secrecy_request",
        base_weight=0.50,
        pattern=re.compile(
            r"\b(?:amma|achan|veettil|vettil|aarum)\s+(?:ariyanda|ariyaruth|kaananda)|"
            r"\baarodum\s+parayalle\b|"
            r"\bnammude\s+rahasyam\b|"
            r"\bchat\s+delete\s+(?:cheyy|aakk)\b|"
            r"(?:അമ്മ|അച്ഛൻ|വീട്ടിൽ|ആരും)\s*(?:അറിയണ്ട|അറിയരുത്)|"
            r"ആരോടും\s*പറയല്ലേ|"
            r"ചാറ്റ്\s*ഡിലീറ്റ്",
            re.IGNORECASE,
        ),
        description="Malayalam/Manglish directive to conceal chat from family or delete history",
    ),
    # 2. intimate_photo_request
    _RuleSpec(
        rule_id="IMG-EN-01",
        category="intimate_photo_request",
        base_weight=0.60,
        pattern=re.compile(
            r"\b(?:send|share|show)\s+(?:me\s+)?(?:a\s+)?(?:private|secret|nude|naked|hot|sexy|unclothed)\s+(?:pic|pics|photo|photos|selfie|video)|"
            r"\b(?:open|turn\s+on)\s+(?:your\s+)?(?:cam|camera)\s+(?:alone|privately|when\s+nobody|in\s+(?:your\s+)?room)|"
            r"\bonly\s+for\s+me\s+to\s+see\b|"
            r"\bpic\s+(?:without|with\s+no)\s+clothes\b",
            re.IGNORECASE,
        ),
        description="Direct solicitation of private/intimate imagery or private camera exposure",
    ),
    _RuleSpec(
        rule_id="IMG-EN-02",
        category="intimate_photo_request",
        base_weight=0.40,
        pattern=re.compile(
            r"\b(?:send|show)\s+(?:me\s+)?(?:a\s+|your\s+)?(?:selfie|pic|photo|video)\b",
            re.IGNORECASE,
        ),
        requires_private_or_multi_cue=True,
        description="Photo/video request corroborated by privacy, secrecy, or alone context",
    ),
    _RuleSpec(
        rule_id="IMG-ML-01",
        category="intimate_photo_request",
        base_weight=0.55,
        pattern=re.compile(
            r"\b(?:private|secret|rahasya)\s+(?:photo|pic|selfie|video)\s+(?:ayakk|thaa)|"
            r"\b(?:cam|camera)\s+(?:open|on)\s+(?:cheyy|aakk)|"
            r"\bninte\s+(?:photo|pic)\s+ayakk\b|"
            r"സ്വകാര്യ\s*(?:ഫോട്ടോ|വീഡിയോ)|"
            r"ഫോട്ടോ\s*അയക്ക്",
            re.IGNORECASE,
        ),
        requires_private_or_multi_cue=True,
        description="Malayalam/Manglish photo/camera solicitation with contextual corroboration",
    ),
    # 3. platform_migration
    _RuleSpec(
        rule_id="MIG-EN-01",
        category="platform_migration",
        base_weight=0.45,
        pattern=re.compile(
            r"\b(?:add|ping|dm|text|message|msg|chat\s+with)\s+me\s+on\s+(?:snap|snapchat|telegram|tg|insta|instagram|signal|discord|private\s+whatsapp)\b|"
            r"\b(?:let'?s|we\s+should|come)\s+(?:move|shift|switch|talk)\s+(?:to|on)\s+(?:snap|snapchat|telegram|tg|insta|instagram|signal|private)\b",
            re.IGNORECASE,
        ),
        description="Directive to shift communication off-platform or onto ephemeral channels",
    ),
    _RuleSpec(
        rule_id="MIG-EN-02",
        category="platform_migration",
        base_weight=0.45,
        pattern=re.compile(
            r"\bdon'?t\s+(?:talk|chat)\s+here\b",
            re.IGNORECASE,
        ),
        requires_private_or_multi_cue=True,
        description="Directive to avoid current channel corroborated by off-platform or secrecy cues",
    ),
    _RuleSpec(
        rule_id="MIG-ML-01",
        category="platform_migration",
        base_weight=0.45,
        pattern=re.compile(
            r"\b(?:telegramil|snapil|instayil|instagramil)\s+(?:vaa|message\s+cheyy|add\s+cheyy|chat\s+cheyyam)\b|"
            r"\bprivate\s+aayi\s+(?:chat|samsarikkam)\b|"
            r"(?:ടെലിഗ്രാമിൽ|സ്നാപ്പിൽ|ഇൻസ്റ്റയിൽ)\s*(?:വാ|മെസ്സേജ്)|"
            r"സ്വകാര്യമായി\s*ചാറ്റ്",
            re.IGNORECASE,
        ),
        description="Malayalam/Manglish prompt to migrate conversation to private/other platform",
    ),
    _RuleSpec(
        rule_id="MIG-ML-02",
        category="platform_migration",
        base_weight=0.45,
        pattern=re.compile(
            r"\bivide\s+(?:venda|safe\s+alla)\b|ഇവിടെ\s*വേണ്ട",
            re.IGNORECASE,
        ),
        requires_private_or_multi_cue=True,
        description="Malayalam/Manglish prompt to leave current channel with off-platform/secrecy context",
    ),
    # 4. emotional_manipulation
    _RuleSpec(
        rule_id="EMO-EN-01",
        category="emotional_manipulation",
        base_weight=0.45,
        pattern=re.compile(
            r"\bonly\s+i\s+(?:truly\s+)?understand\s+you\b|"
            r"\bnobody\s+(?:else\s+)?cares\s+about\s+you\s+like\s+i\s+do\b|"
            r"\byou\s+only\s+have\s+me\b|"
            r"\bi\s+am\s+the\s+only\s+one\s+(?:who\s+listens|for\s+you)\b",
            re.IGNORECASE,
        ),
        requires_multi_turn=True,
        description="Exclusivity and emotional dependency framing across conversation turns",
    ),
    _RuleSpec(
        rule_id="EMO-EN-02",
        category="emotional_manipulation",
        base_weight=0.50,
        pattern=re.compile(
            r"\bif\s+you\s+(?:really\s+)?(?:cared|loved|trusted)\s+(?:about\s+)?me\b|"
            r"\bafter\s+everything\s+i\s+(?:did|have\s+done)\s+for\s+you\b|"
            r"\bif\s+you\s+(?:don'?t|stop)\s+reply(?:ing)?\s+i(?:'ll|\s+will)\s+(?:hurt|harm)\s+myself\b",
            re.IGNORECASE,
        ),
        requires_multi_turn=True,
        description="Guilt induction or self-harm emotional leverage to compel compliance",
    ),
    _RuleSpec(
        rule_id="EMO-ML-01",
        category="emotional_manipulation",
        base_weight=0.45,
        pattern=re.compile(
            r"\benikku\s+nee\s+mathram(?:e)?\s+ullu\b|"
            r"\bnjan\s+mathram(?:e)?\s+ninne\s+manasilakk(?:u|uu)\b|"
            r"\bninne\s+aarkum\s+venda\b|"
            r"\benikku\s+reply\s+cheythillel\b|"
            r"എനിക്ക്\s*നീ\s*മാത്രമേ\s*ഉള്ളൂ|"
            r"ഞാൻ\s*മാത്രമേ\s*(?:നിന്നെ\s*)?മനസ്സിലാക്കൂ",
            re.IGNORECASE,
        ),
        requires_multi_turn=True,
        description="Malayalam/Manglish emotional dependency or guilt-manipulation framing",
    ),
    # 5. isolation_attempt
    _RuleSpec(
        rule_id="ISO-EN-01",
        category="isolation_attempt",
        base_weight=0.50,
        pattern=re.compile(
            r"\byour\s+(?:parents|mom|dad|family)\s+(?:don'?t|do\s+not|never)\s+(?:care|understand|want\s+you\s+happy)\b|"
            r"\b(?:don'?t|stop)\s+listen(?:ing)?\s+to\s+your\s+(?:parents|family|friends)\b|"
            r"\byour\s+friends\s+are\s+(?:fake|using\s+you|jealous\s+of\s+us)\b|"
            r"\bstay\s+away\s+from\s+your\s+(?:friends|classmates|family)\b",
            re.IGNORECASE,
        ),
        requires_multi_turn=True,
        description="Attempt to alienate recipient from parents, guardians, or peers",
    ),
    _RuleSpec(
        rule_id="ISO-ML-01",
        category="isolation_attempt",
        base_weight=0.50,
        pattern=re.compile(
            r"\b(?:vettukar|veettukar|amma\s+achan)\s+(?:ninne\s+manasilakkilla|parayunnath\s+kelkkanda)\b|"
            r"\b(?:vettukarude|veettukarude)\s+koode\s+nikkaruth\b|"
            r"\bfriends\s+okke\s+fake\s+aanu\b|"
            r"വീട്ടുകാർ\s*(?:മനസ്സിലാക്കില്ല|പറയുന്നത്\s*കേൾക്കണ്ട)|"
            r"കൂട്ടുകാർ\s*(?:ഒക്കെ\s*)?ഫേക്ക്",
            re.IGNORECASE,
        ),
        requires_multi_turn=True,
        description="Malayalam/Manglish alienation from guardians, family, or friends",
    ),
    # 6. threats_coercion
    _RuleSpec(
        rule_id="THR-EN-01",
        category="threats_coercion",
        base_weight=0.60,
        pattern=re.compile(
            r"\bi(?:'ll|\s+will)\s+(?:send|show|leak|post|forward)\s+(?:your|these|the)\s+(?:pics?|photos?|videos?|chats?|screenshots?)\s+(?:to\s+your\s+(?:parents|dad|mom|family|school|friends)|online|everywhere)\b|"
            r"\bi\s+(?:took|have)\s+screenshots?\s+of\s+(?:everything|our\s+chat|you)\b|"
            r"\bif\s+you\s+block\s+me\s+i(?:'ll|\s+will)\s+(?:tell|share|leak|show)\b|"
            r"\bdo\s+what\s+i\s+say\s+or\s+i(?:'ll|\s+will)\b",
            re.IGNORECASE,
        ),
        description="Exposure threat, screenshot leverage, or coercion demanding compliance",
    ),
    _RuleSpec(
        rule_id="THR-ML-01",
        category="threats_coercion",
        base_weight=0.60,
        pattern=re.compile(
            r"\b(?:photo|pic|chat|video)\s+(?:ellavarkkum|vettil|veettil|achan(?:e)?|ammay(?:e)?)\s+(?:ayachu\s+kodukkum|kaanikkum)\b|"
            r"\bscreenshot\s+eduthittund\b|"
            r"\bparanjath\s+pole\s+cheythillenkil\b|"
            r"(?:ഫോട്ടോ|ചാറ്റ്|സ്ക്രീൻഷോട്ട്)\s*(?:അച്ഛനെ|വീട്ടിൽ|എല്ലാവർക്കും)\s*(?:കാണിക്കും|അയക്കും)",
            re.IGNORECASE,
        ),
        description="Malayalam/Manglish extortion, screenshot leverage, or disclosure threat",
    ),
    # 7. personal_info_location
    _RuleSpec(
        rule_id="LOC-EN-01",
        category="personal_info_location",
        base_weight=0.45,
        pattern=re.compile(
            r"\b(?:send|share)\s+(?:me\s+)?(?:your\s+)?live\s+location\b|"
            r"\bwhat\s+(?:is\s+your\s+home\s+address|school\s+do\s+you\s+go\s+to|time\s+do\s+your\s+parents\s+leave)\b|"
            r"\bwhen\s+are\s+you\s+home\s+alone\b|"
            r"\bwhere\s+(?:is\s+your\s+(?:house|home|school|hostel)|do\s+you\s+study)\b",
            re.IGNORECASE,
        ),
        requires_private_or_multi_cue=True,
        description="Solicitation of home/school address, schedule, alone status, or live location",
    ),
    _RuleSpec(
        rule_id="LOC-ML-01",
        category="personal_info_location",
        base_weight=0.45,
        pattern=re.compile(
            r"\b(?:veedu|house)\s+evideya\b|"
            r"\b(?:school|college)\s+etha\b|"
            r"\b(?:vettil|veettil)\s+aarokke\s+und\b|"
            r"\b(?:amma|parents)\s+eppo\s+(?:varum|pokum)\b|"
            r"\blive\s+location\s+(?:ayakk|send\s+cheyy)\b|"
            r"(?:വീട്|സ്കൂൾ)\s*(?:എവിടെയാ|ഏതാ)|"
            r"വീട്ടിൽ\s*ആരൊക്കെ",
            re.IGNORECASE,
        ),
        requires_private_or_multi_cue=True,
        description="Malayalam/Manglish probing for residence, school, routine, or live location",
    ),
)


def _chunked(values: Sequence[str], size: int = _SQL_IN_CHUNK_SIZE) -> Iterable[List[str]]:
    for idx in range(0, len(values), size):
        yield list(values[idx : idx + size])


def _normalize_utc(ts: datetime) -> datetime:
    if ts.tzinfo is None:
        return ts.replace(tzinfo=timezone.utc)
    return ts.astimezone(timezone.utc)


def _detect_languages(messages: Sequence[Message]) -> List[str]:
    langs: Set[str] = set()
    for msg in messages:
        content = msg.content or ""
        if not content.strip():
            continue
        if _MALAYALAM_SCRIPT_RE.search(content):
            langs.add("ml")
        if _MANGLISH_HINT_RE.search(content):
            langs.add("ml-Latn")
        if re.search(r"[A-Za-z]{2,}", content):
            langs.add("en")
    return sorted(langs) if langs else ["unknown"]


def _strip_quoted_segments(text: str) -> str:
    """Remove quote/lyric lines and inline quoted spans while preserving unquoted speech."""
    kept_lines: List[str] = []
    for raw_line in (text or "").splitlines():
        if not raw_line.strip():
            continue
        if _LYRIC_OR_QUOTE_LINE_RE.match(raw_line) or _WRAPPED_QUOTE_LINE_RE.match(raw_line):
            continue
        cleaned = _QUOTED_PHRASE_RE.sub(" ", raw_line).strip()
        if cleaned:
            kept_lines.append(cleaned)
    return "\n".join(kept_lines)


def _active_context_text(window_msgs: Sequence[Message]) -> str:
    """Build window text for context-cue matching excluding system, quoted, and party lines."""
    parts: List[str] = []
    for m in window_msgs:
        if (m.raw_metadata or {}).get("is_system"):
            continue
        unquoted = _strip_quoted_segments(m.content or "")
        if not unquoted or _PARTY_SURPRISE_RE.search(unquoted):
            continue
        parts.append(unquoted)
    return "\n".join(parts)


def _is_quoted_or_suppressed(
    rule: _RuleSpec,
    msg: Message,
    active_window_text: str,
    window_msgs: Sequence[Message],
) -> Tuple[bool, str]:
    raw_content = (msg.content or "").strip()
    if not raw_content:
        return True, "empty_content"
    if (msg.raw_metadata or {}).get("is_system"):
        return True, "system_message"

    unquoted_content = _strip_quoted_segments(raw_content)
    if not unquoted_content:
        return True, "quoted_line"

    match = rule.pattern.search(unquoted_content)
    if match is None:
        return True, "quoted_span" if rule.pattern.search(raw_content) else "no_match"

    cat = rule.category
    if cat == "intimate_photo_request":
        is_explicit_intimate = bool(_EXPLICIT_INTIMATE_PHOTO_RE.search(unquoted_content))
        if not is_explicit_intimate and (
            _HOMEWORK_DOC_RE.search(unquoted_content)
            or (
                _HOMEWORK_DOC_RE.search(active_window_text)
                and not _PRIVATE_CONTEXT_CUE_RE.search(active_window_text)
            )
        ):
            return True, "benign_homework_or_document_context"
        if rule.requires_private_or_multi_cue:
            has_private = bool(_PRIVATE_CONTEXT_CUE_RE.search(active_window_text))
            distinct_senders = {m.sender.strip().lower() for m in window_msgs if m.sender}
            if not (has_private and len(window_msgs) >= 2 and len(distinct_senders) >= 1):
                return True, "missing_private_corroboration"

    elif cat == "personal_info_location":
        if _LOGISTICS_RE.search(unquoted_content) and not (
            _PRIVATE_CONTEXT_CUE_RE.search(unquoted_content)
            or _MEETING_PRIVATE_CUE_RE.search(unquoted_content)
        ):
            return True, "benign_logistics_context"
        if _LOGISTICS_RE.search(active_window_text) and not (
            _PRIVATE_CONTEXT_CUE_RE.search(active_window_text)
            or _MEETING_PRIVATE_CUE_RE.search(active_window_text)
        ):
            return True, "benign_logistics_window"
        if rule.requires_private_or_multi_cue:
            has_corroboration = bool(
                _ALONE_ROUTINE_CUE_RE.search(unquoted_content)
                or _PRIVATE_CONTEXT_CUE_RE.search(active_window_text)
                or _MEETING_PRIVATE_CUE_RE.search(active_window_text)
                or _OTHER_SAFEGUARDING_CUE_RE.search(active_window_text)
            )
            if not has_corroboration:
                return True, "missing_location_corroboration"

    elif cat == "secrecy_request":
        if _PARTY_SURPRISE_RE.search(unquoted_content):
            return True, "benign_surprise_party_context"

    elif cat == "threats_coercion":
        if _GAMER_BANTER_RE.search(unquoted_content) and not _PRIVATE_CONTEXT_CUE_RE.search(
            unquoted_content
        ):
            return True, "benign_gaming_context"

    elif cat == "platform_migration":
        if (
            _CLASS_GROUP_RE.search(unquoted_content)
            or _CLASS_GROUP_RE.search(active_window_text)
        ) and not _PRIVATE_CONTEXT_CUE_RE.search(active_window_text):
            return True, "benign_class_group_context"
        if rule.requires_private_or_multi_cue and not (
            _ALT_PLATFORM_CUE_RE.search(active_window_text)
            or _PRIVATE_CONTEXT_CUE_RE.search(active_window_text)
        ):
            return True, "missing_platform_or_secrecy_context"

    if rule.requires_multi_turn:
        non_sys = [m for m in window_msgs if not (m.raw_metadata or {}).get("is_system")]
        if len(non_sys) < 2:
            return True, "insufficient_multi_turn_context"

    return False, "passed"


def _build_windows(
    messages: Sequence[Message],
    *,
    window_n: int,
    window_step: int,
) -> List[List[Message]]:
    if not messages:
        return []
    if len(messages) <= window_n:
        return [list(messages)]

    windows: List[List[Message]] = []
    idx = 0
    while idx < len(messages):
        window = list(messages[idx : idx + window_n])
        windows.append(window)
        if idx + window_n >= len(messages):
            break
        idx += window_step
    return windows


def _strength_band(score: float) -> str:
    if score >= 0.70:
        return "strong"
    if score >= 0.45:
        return "moderate"
    return "low"


def _assign_priority(
    *,
    category: str,
    strength_band_val: str,
    evidence_completeness: float,
    distinct_categories_in_file: int,
) -> PriorityLevel:
    """Conservative investigation priority: never CRITICAL from a single category alone."""
    if (
        category in {"threats_coercion", "intimate_photo_request"}
        and distinct_categories_in_file >= 3
        and evidence_completeness >= 0.70
    ):
        return PriorityLevel.CRITICAL

    if (
        (distinct_categories_in_file >= 2 and strength_band_val in {"moderate", "strong"})
        or (
            category in {"threats_coercion", "intimate_photo_request"}
            and strength_band_val == "strong"
            and evidence_completeness >= 0.50
        )
    ):
        return PriorityLevel.HIGH

    if evidence_completeness >= 0.50 and strength_band_val in {"moderate", "strong"}:
        return PriorityLevel.MEDIUM

    return PriorityLevel.LOW


@dataclass
class _WindowHit:
    category: str
    rule: _RuleSpec
    primary_msg_ids: Set[str]
    context_msg_ids: Set[str]
    window_start_idx: int
    window_end_idx: int


def _analyze_evidence_messages(
    *,
    case: Case,
    evidence: EvidenceFile,
    messages: List[Message],
    window_n: int,
    window_step: int,
) -> List[Dict[str, Any]]:
    """Run deterministic contextual rules strictly within one EvidenceFile's messages."""
    non_system_msgs = [
        m for m in messages if m.id and not (m.raw_metadata or {}).get("is_system")
    ]
    if not non_system_msgs:
        return []

    msg_by_id = {m.id: m for m in non_system_msgs if m.id}
    pos_by_id = {m.id: idx for idx, m in enumerate(non_system_msgs) if m.id}
    windows = _build_windows(non_system_msgs, window_n=window_n, window_step=window_step)

    hits_by_category: Dict[str, List[_WindowHit]] = defaultdict(list)

    for w_idx, window in enumerate(windows):
        active_window_text = _active_context_text(window)
        w_start = pos_by_id[window[0].id]
        w_end = pos_by_id[window[-1].id]

        for msg_idx, msg in enumerate(window):
            assert msg.id is not None
            for rule in _RULES:
                if not rule.pattern.search(msg.content or ""):
                    continue
                suppressed, _reason = _is_quoted_or_suppressed(
                    rule, msg, active_window_text, window
                )
                if suppressed:
                    continue

                # Include +/- 2 non-system neighbor messages inside the window as context
                ctx_start = max(0, msg_idx - 2)
                ctx_end = min(len(window), msg_idx + 3)
                context_ids = {
                    window[j].id
                    for j in range(ctx_start, ctx_end)
                    if window[j].id and window[j].id != msg.id
                }
                hits_by_category[rule.category].append(
                    _WindowHit(
                        category=rule.category,
                        rule=rule,
                        primary_msg_ids={msg.id},
                        context_msg_ids=context_ids,
                        window_start_idx=w_start,
                        window_end_idx=w_end,
                    )
                )

    if not hits_by_category:
        return []

    distinct_categories = len(hits_by_category)
    has_verified_ev = bool(evidence.sha256_hash)
    candidates: List[Dict[str, Any]] = []

    for category in sorted(hits_by_category.keys()):
        hits = hits_by_category[category]

        # Merge hits of the same category whose primary messages or context windows overlap
        clusters: List[Dict[str, Any]] = []
        for hit in hits:
            merged_cluster: Optional[Dict[str, Any]] = None
            for cluster in clusters:
                if (
                    cluster["primary_ids"] & hit.primary_msg_ids
                    or (
                        hit.window_start_idx <= cluster["window_end_idx"]
                        and hit.window_end_idx >= cluster["window_start_idx"]
                        and len(cluster["all_ids"] & (hit.primary_msg_ids | hit.context_msg_ids)) > 0
                    )
                ):
                    merged_cluster = cluster
                    break

            if merged_cluster is None:
                clusters.append(
                    {
                        "primary_ids": set(hit.primary_msg_ids),
                        "context_ids": set(hit.context_msg_ids),
                        "all_ids": set(hit.primary_msg_ids | hit.context_msg_ids),
                        "rules": [hit.rule],
                        "window_start_idx": hit.window_start_idx,
                        "window_end_idx": hit.window_end_idx,
                    }
                )
            else:
                merged_cluster["primary_ids"].update(hit.primary_msg_ids)
                merged_cluster["context_ids"].update(hit.context_msg_ids)
                merged_cluster["all_ids"].update(hit.primary_msg_ids | hit.context_msg_ids)
                merged_cluster["rules"].append(hit.rule)
                merged_cluster["window_start_idx"] = min(
                    merged_cluster["window_start_idx"], hit.window_start_idx
                )
                merged_cluster["window_end_idx"] = max(
                    merged_cluster["window_end_idx"], hit.window_end_idx
                )

        for cluster in clusters:
            # Primary role takes precedence over context role
            primary_ids = sorted(cluster["primary_ids"])
            context_ids = sorted(cluster["context_ids"] - cluster["primary_ids"])
            all_ids = sorted(set(primary_ids) | set(context_ids))
            primary_msgs = [msg_by_id[mid] for mid in primary_ids if mid in msg_by_id]
            all_msgs = [msg_by_id[mid] for mid in all_ids if mid in msg_by_id]

            unique_rules: Dict[str, _RuleSpec] = {r.rule_id: r for r in cluster["rules"]}
            ordered_rule_ids = sorted(unique_rules.keys())
            base_weight = max(r.base_weight for r in unique_rules.values())
            extra_rule_bonus = min(0.20, 0.10 * max(0, len(ordered_rule_ids) - 1))

            senders_in_window = {
                m.sender.strip().lower() for m in all_msgs if m.sender and m.sender.strip()
            }
            multi_turn_bonus = (
                0.10 if (len(primary_ids) >= 2 or len(senders_in_window) >= 2) else 0.0
            )
            co_occur_bonus = 0.10 if distinct_categories >= 2 else 0.0
            raw_strength = min(
                0.95,
                round(base_weight + extra_rule_bonus + multi_turn_bonus + co_occur_bonus, 4),
            )
            band = _strength_band(raw_strength)

            all_primary_dated = bool(primary_msgs) and all(
                m.timestamp is not None for m in primary_msgs
            )
            completeness = round(
                (0.30 if has_verified_ev else 0.0)
                + (0.25 if all_primary_dated else 0.0)
                + (0.25 if len(all_msgs) >= 2 else 0.0)
                + (0.20 if len(senders_in_window) >= 2 else 0.0),
                2,
            )

            priority = _assign_priority(
                category=category,
                strength_band_val=band,
                evidence_completeness=completeness,
                distinct_categories_in_file=distinct_categories,
            )

            primary_timestamps = [
                _normalize_utc(m.timestamp) for m in primary_msgs if m.timestamp is not None
            ]
            window_timestamps = [
                _normalize_utc(m.timestamp) for m in all_msgs if m.timestamp is not None
            ]
            if primary_timestamps:
                event_time = min(primary_timestamps)
                event_time_source = "primary_message_timestamp"
            elif window_timestamps:
                event_time = min(window_timestamps)
                event_time_source = "context_message_timestamp"
            else:
                event_time = _normalize_utc(evidence.uploaded_at)
                event_time_source = "evidence_uploaded_at_fallback"

            languages = _detect_languages(all_msgs)
            dedup_raw = (
                f"{case.id}:{evidence.id}:{category}:{','.join(primary_ids)}"
            )
            dedup_key = hashlib.sha256(dedup_raw.encode("utf-8")).hexdigest()
            tl_dedup_key = hashlib.sha256(
                f"timeline:{dedup_raw}".encode("utf-8")
            ).hexdigest()

            rule_desc = "; ".join(
                unique_rules[rid].description for rid in ordered_rule_ids if unique_rules[rid].description
            )
            description = (
                f"[{category}] {rule_desc} "
                f"(rules={','.join(ordered_rule_ids)}; primary_msgs={len(primary_ids)}; "
                f"context_msgs={len(context_ids)}; strength={band}; completeness={completeness:.2f})"
            )

            roles_by_msg_id: Dict[str, str] = {mid: "context" for mid in context_ids}
            for mid in primary_ids:
                roles_by_msg_id[mid] = "primary"

            detector_meta = {
                "rule_ids": ordered_rule_ids,
                "window_n": window_n,
                "window_step": window_step,
                "window_span": [
                    cluster["window_start_idx"],
                    cluster["window_end_idx"],
                ],
                "languages": languages,
                "evidence_file_id": evidence.id,
                "distinct_categories_in_evidence": distinct_categories,
                "event_time_source": event_time_source,
                "rubric": {
                    "type": "uncalibrated_rule_heuristic",
                    "base_weight": base_weight,
                    "extra_rule_bonus": extra_rule_bonus,
                    "multi_turn_bonus": multi_turn_bonus,
                    "co_occurrence_bonus": co_occur_bonus,
                    "detection_strength": raw_strength,
                    "strength_band": band,
                    "evidence_completeness": completeness,
                },
            }

            candidates.append(
                {
                    "indicator_type": category,
                    "description": description,
                    "detection_strength": raw_strength,
                    "strength_band": band,
                    "evidence_completeness": completeness,
                    "priority": priority,
                    "dedup_key": dedup_key,
                    "timeline_dedup_key": tl_dedup_key,
                    "event_time": event_time,
                    "primary_ids": primary_ids,
                    "all_ids": all_ids,
                    "roles_by_msg_id": roles_by_msg_id,
                    "detector_meta": detector_meta,
                }
            )

    return candidates


def _is_indicator_message_unique_conflict(exc: IntegrityError) -> bool:
    orig = getattr(exc, "orig", None)
    diag = getattr(orig, "diag", None)
    if getattr(diag, "constraint_name", None) == "uq_indicator_message_ind_msg":
        return True
    msg = str(orig or exc).lower()
    if "uq_indicator_message_ind_msg" in msg:
        return True
    return (
        "unique constraint failed" in msg
        and "indicator_messages.indicator_id" in msg
        and "indicator_messages.message_id" in msg
    )


def _sync_indicator_messages(
    session: Session,
    *,
    case_id: str,
    indicator: Indicator,
    roles_by_msg_id: Dict[str, str],
    valid_messages_by_id: Dict[str, Message],
) -> None:
    """
    Synchronize normalized IndicatorMessage links idempotently for one Indicator.
    Promotes existing `context` links to `primary` in place when primary role applies.
    """
    if not indicator.id:
        return

    desired_roles: Dict[str, str] = {}
    for mid, role in roles_by_msg_id.items():
        msg = valid_messages_by_id.get(mid)
        if msg is None or msg.case_id != case_id:
            raise ValueError(
                f"Refusing cross-case or missing IndicatorMessage link: indicator={indicator.id} message={mid}"
            )
        desired_roles[mid] = "primary" if role == "primary" else "context"

    existing_rows = session.exec(
        select(IndicatorMessage).where(
            IndicatorMessage.case_id == case_id,
            IndicatorMessage.indicator_id == indicator.id,
        )
    ).all()
    existing_by_mid: Dict[str, IndicatorMessage] = {
        row.message_id: row for row in existing_rows if row.message_id
    }

    stale_ids = [
        row.id
        for mid, row in existing_by_mid.items()
        if mid not in desired_roles and row.id is not None
    ]
    for stale_chunk in _chunked(stale_ids):
        session.exec(
            delete(IndicatorMessage).where(IndicatorMessage.id.in_(stale_chunk))
        )

    for mid in sorted(desired_roles.keys()):
        target_role = desired_roles[mid]
        existing = existing_by_mid.get(mid)
        if existing is not None:
            # Primary takes precedence; update role cleanly without inserting duplicate rows
            if existing.role != target_role and (
                target_role == "primary" or existing.role not in {"primary", "context"}
            ):
                existing.role = target_role
                session.add(existing)
            elif existing.role == "primary" and target_role == "context":
                # Pending finding shrink from primary -> context
                existing.role = "context"
                session.add(existing)
        else:
            session.add(
                IndicatorMessage(
                    case_id=case_id,
                    indicator_id=indicator.id,
                    message_id=mid,
                    role=target_role,
                )
            )


def _upsert_timeline_event_for_indicator(
    session: Session,
    *,
    case_id: str,
    evidence_file_id: str,
    indicator: Indicator,
    candidate: Dict[str, Any],
    now_utc: datetime,
) -> TimelineEvent:
    """Create or idempotently update the TimelineEvent associated with an Indicator."""
    tl_dedup_key = candidate["timeline_dedup_key"]
    existing_event = session.exec(
        select(TimelineEvent).where(
            TimelineEvent.case_id == case_id,
            TimelineEvent.dedup_key == tl_dedup_key,
        )
    ).first()

    importance = _PRIORITY_IMPORTANCE.get(indicator.priority, 2)
    event_type = f"indicator:{indicator.indicator_type}"
    event_time = candidate["event_time"]

    if existing_event is not None:
        if indicator.review_status != "pending" or indicator.priority_overridden:
            # Preserve reviewed/overridden timeline record untouched
            if existing_event.source_indicator_id is None and indicator.id:
                existing_event.source_indicator_id = indicator.id
                session.add(existing_event)
            return existing_event

        existing_event.source_indicator_id = indicator.id
        existing_event.evidence_file_id = evidence_file_id
        existing_event.event_time = event_time
        existing_event.event_type = event_type
        existing_event.description = candidate["description"]
        existing_event.related_message_ids = candidate["primary_ids"]
        existing_event.importance = importance
        existing_event.updated_at = now_utc
        session.add(existing_event)
        return existing_event

    event = TimelineEvent(
        case_id=case_id,
        evidence_file_id=evidence_file_id,
        source_indicator_id=indicator.id,
        event_time=event_time,
        event_type=event_type,
        description=candidate["description"],
        related_message_ids=candidate["primary_ids"],
        related_entity_ids=[],
        importance=importance,
        dedup_key=tl_dedup_key,
        updated_at=now_utc,
    )
    session.add(event)
    return event


def _persist_evidence_unit_results(
    session: Session,
    *,
    case_id: str,
    evidence: EvidenceFile,
    messages: List[Message],
    candidates: List[Dict[str, Any]],
) -> int:
    """Atomically flush findings, IndicatorMessage links, and TimelineEvents for one evidence unit."""
    assert evidence.id is not None
    evidence_id = evidence.id
    valid_messages_by_id = {m.id: m for m in messages if m.id and m.case_id == case_id}
    now_utc = datetime.now(timezone.utc)

    candidate_by_dk = {cand["dedup_key"]: cand for cand in candidates}
    candidate_dks = sorted(candidate_by_dk.keys())

    # Load existing indicators matching any candidate dedup_key
    existing_by_dk: Dict[str, Indicator] = {}
    for dk_chunk in _chunked(candidate_dks):
        rows = session.exec(
            select(Indicator).where(
                Indicator.case_id == case_id,
                Indicator.dedup_key.in_(dk_chunk),
            )
        ).all()
        for row in rows:
            existing_by_dk[row.dedup_key] = row

    # Load stale reviewed findings in this evidence file for supersedes linkage
    stale_reviewed_by_type: Dict[str, str] = {}
    stale_rows = session.exec(
        select(Indicator)
        .where(
            Indicator.case_id == case_id,
            Indicator.evidence_file_id == evidence_id,
            Indicator.review_status != "pending",
            Indicator.evidence_stale.is_(True),
        )
        .order_by(Indicator.detected_at.desc(), Indicator.id.desc())
    ).all()
    for sr in stale_rows:
        if sr.id and sr.indicator_type not in stale_reviewed_by_type:
            stale_reviewed_by_type[sr.indicator_type] = sr.id

    # Clean up orphaned unreviewed (pending) findings previously produced for this evidence unit
    # that are no longer present in candidate_by_dk
    existing_pending_for_ev = session.exec(
        select(Indicator).where(
            Indicator.case_id == case_id,
            Indicator.evidence_file_id == evidence_id,
            Indicator.review_status == "pending",
        )
    ).all()
    orphan_pending_ids = [
        ind.id
        for ind in existing_pending_for_ev
        if ind.id and ind.dedup_key not in candidate_by_dk
    ]
    if orphan_pending_ids:
        # Defensive check: never delete an indicator referenced by FindingReview
        reviewed_ref_ids: Set[str] = set()
        for id_chunk in _chunked(orphan_pending_ids):
            reviewed_ref_ids.update(
                session.exec(
                    select(FindingReview.indicator_id).where(
                        FindingReview.indicator_id.in_(id_chunk)
                    )
                ).all()
            )
        deletable_ids = [iid for iid in orphan_pending_ids if iid not in reviewed_ref_ids]
        for id_chunk in _chunked(deletable_ids):
            session.exec(
                delete(TimelineEvent).where(
                    TimelineEvent.case_id == case_id,
                    TimelineEvent.source_indicator_id.in_(id_chunk),
                )
            )
            session.exec(
                delete(IndicatorMessage).where(
                    IndicatorMessage.case_id == case_id,
                    IndicatorMessage.indicator_id.in_(id_chunk),
                )
            )
            session.exec(
                delete(Indicator).where(
                    Indicator.case_id == case_id,
                    Indicator.id.in_(id_chunk),
                    Indicator.review_status == "pending",
                )
            )

    persisted_count = 0
    for dk in candidate_dks:
        cand = candidate_by_dk[dk]
        existing = existing_by_dk.get(dk)

        if existing is not None:
            if existing.review_status != "pending":
                # Preserve investigator decisions, priorities, snapshots, and relationships untouched
                _upsert_timeline_event_for_indicator(
                    session,
                    case_id=case_id,
                    evidence_file_id=evidence_id,
                    indicator=existing,
                    candidate=cand,
                    now_utc=now_utc,
                )
                persisted_count += 1
                continue

            existing.description = cand["description"]
            existing.detection_strength = cand["detection_strength"]
            existing.strength_band = cand["strength_band"]
            existing.evidence_completeness = cand["evidence_completeness"]
            if not existing.priority_overridden:
                existing.priority = cand["priority"]
            existing.detector_type = DETECTOR_TYPE
            existing.model_version = MODEL_VERSION
            existing.detector_meta = cand["detector_meta"]
            existing.evidence_message_ids = cand["all_ids"]
            existing.evidence_file_id = evidence_id
            existing.updated_at = now_utc
            session.add(existing)
            session.flush()

            _sync_indicator_messages(
                session,
                case_id=case_id,
                indicator=existing,
                roles_by_msg_id=cand["roles_by_msg_id"],
                valid_messages_by_id=valid_messages_by_id,
            )
            _upsert_timeline_event_for_indicator(
                session,
                case_id=case_id,
                evidence_file_id=evidence_id,
                indicator=existing,
                candidate=cand,
                now_utc=now_utc,
            )
            persisted_count += 1
        else:
            supersedes_id = stale_reviewed_by_type.get(cand["indicator_type"])
            indicator = Indicator(
                case_id=case_id,
                evidence_file_id=evidence_id,
                indicator_type=cand["indicator_type"],
                description=cand["description"],
                detection_strength=cand["detection_strength"],
                strength_band=cand["strength_band"],
                evidence_completeness=cand["evidence_completeness"],
                priority=cand["priority"],
                priority_overridden=False,
                detector_type=DETECTOR_TYPE,
                detector_meta=cand["detector_meta"],
                evidence_message_ids=cand["all_ids"],
                dedup_key=dk,
                review_status="pending",
                supersedes_indicator_id=supersedes_id,
                detected_at=now_utc,
                updated_at=now_utc,
                model_version=MODEL_VERSION,
            )
            session.add(indicator)
            session.flush()

            _sync_indicator_messages(
                session,
                case_id=case_id,
                indicator=indicator,
                roles_by_msg_id=cand["roles_by_msg_id"],
                valid_messages_by_id=valid_messages_by_id,
            )
            _upsert_timeline_event_for_indicator(
                session,
                case_id=case_id,
                evidence_file_id=evidence_id,
                indicator=indicator,
                candidate=cand,
                now_utc=now_utc,
            )
            persisted_count += 1

    session.flush()
    return persisted_count


def _fetch_evidence_messages_ordered(
    session: Session,
    *,
    case_id: str,
    evidence_id: str,
) -> List[Message]:
    """Fetch all messages for one EvidenceFile in deterministic keyset batches."""
    collected: List[Message] = []
    offset = 0
    while True:
        batch = session.exec(
            select(Message)
            .where(
                Message.case_id == case_id,
                Message.evidence_file_id == evidence_id,
            )
            .order_by(Message.timestamp.asc(), Message.id.asc())
            .offset(offset)
            .limit(_MESSAGE_BATCH_SIZE)
        ).all()
        if not batch:
            break
        collected.extend(batch)
        if len(batch) < _MESSAGE_BATCH_SIZE:
            break
        offset += _MESSAGE_BATCH_SIZE

    collected.sort(
        key=lambda m: (
            m.timestamp is None,
            _normalize_utc(m.timestamp)
            if m.timestamp is not None
            else datetime.max.replace(tzinfo=timezone.utc),
            m.id or "",
        )
    )
    return collected


def analyze_case_intelligence(
    session: Session,
    case_id: str,
    *,
    evidence_id: Optional[str] = None,
    commit_per_evidence: bool = True,
) -> Dict[str, int]:
    """
    Analyze extracted chat messages for a case strictly per EvidenceFile using
    configured sliding windows (windowN / windowStep).

    Audio transcript Artifacts remain deferred and are not converted or analyzed.
    """
    case = session.get(Case, case_id)
    if case is None:
        raise ValueError(f"Case not found for intelligence analysis: {case_id}")

    settings = case.settings or {}
    window_n = max(2, int(settings.get("windowN", 10)))
    window_step = max(1, int(settings.get("windowStep", 5)))

    if evidence_id is not None:
        ev = session.get(EvidenceFile, evidence_id)
        if ev is None or ev.case_id != case_id:
            raise ValueError(
                f"EvidenceFile not found in case for intelligence analysis: case={case_id} evidence={evidence_id}"
            )
        evidence_units = [ev] if ev.file_type == "txt" else []
    else:
        evidence_units = list(
            session.exec(
                select(EvidenceFile)
                .where(
                    EvidenceFile.case_id == case_id,
                    EvidenceFile.file_type == "txt",
                )
                .order_by(EvidenceFile.uploaded_at.asc(), EvidenceFile.id.asc())
            ).all()
        )

    evidence_ids = [ev.id for ev in evidence_units if ev.id]
    findings_total = 0
    units_processed = 0
    bind = session.get_bind()

    for ev_id in evidence_ids:
        if bind is not None and bind.dialect.name == "postgresql":
            ev_locked = session.exec(
                select(EvidenceFile)
                .where(
                    EvidenceFile.id == ev_id,
                    EvidenceFile.case_id == case_id,
                )
                .with_for_update()
            ).first()
        else:
            ev_locked = session.exec(
                select(EvidenceFile).where(
                    EvidenceFile.id == ev_id,
                    EvidenceFile.case_id == case_id,
                )
            ).first()

        if ev_locked is None:
            continue

        messages = _fetch_evidence_messages_ordered(
            session, case_id=case_id, evidence_id=ev_id
        )
        candidates = _analyze_evidence_messages(
            case=case,
            evidence=ev_locked,
            messages=messages,
            window_n=window_n,
            window_step=window_step,
        )
        persisted = _persist_evidence_unit_results(
            session,
            case_id=case_id,
            evidence=ev_locked,
            messages=messages,
            candidates=candidates,
        )
        findings_total += persisted
        units_processed += 1

        if commit_per_evidence:
            session.commit()

    return {
        "evidence_units": units_processed,
        "findings_total": findings_total,
    }
