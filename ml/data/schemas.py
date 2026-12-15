"""Pydantic v2 schemas for the KAAVAL-AI D2 dataset."""

from __future__ import annotations

from datetime import datetime
from enum import Enum
import hashlib
from typing import Optional, Sequence

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    field_validator,
    model_validator,
)


class StrictModel(BaseModel):
    """Base model: reject unexpected fields and normalize strings."""

    model_config = ConfigDict(
        extra="forbid",
        str_strip_whitespace=True,
        validate_assignment=True,
    )


class GroomingStage(str, Enum):
    TRUST = "trust"
    ISOLATION = "isolation"
    SECRECY = "secrecy"
    SEXUALIZATION = "sexualization"
    COERCION = "coercion"


class AnnotationLabel(str, Enum):
    PRESENT = "present"
    ABSENT = "absent"
    UNKNOWN = "unknown"
    NOT_APPLICABLE = "not_applicable"


class UnknownReason(str, Enum):
    AMBIGUOUS_CONTEXT = "ambiguous_context"
    INSUFFICIENT_HISTORY = "insufficient_history"
    INCOMPLETE_EXPORT = "incomplete_export"
    NON_TARGET_SPEAKER_AMBIGUITY = "non_target_speaker_ambiguity"
    LANGUAGE_TRANSLATION_UNCERTAIN = "language_translation_uncertain"
    OTHER = "other"


class AnnotationSource(str, Enum):
    HUMAN_ANNOTATOR = "human_annotator"
    INDEPENDENT_HUMAN_ANNOTATOR = "independent_human_annotator"
    QUALIFIED_HUMAN_EXPERT = "qualified_human_expert"


class EvidenceRole(str, Enum):
    PRIMARY = "primary"
    CONTEXT = "context"


class ReviewOutcome(str, Enum):
    ACCEPTED = "accepted"
    REJECTED = "rejected"
    NEEDS_REVISION = "needs_revision"


def validate_identifier(value: str) -> str:
    """Normalize identifiers and reject empty values."""
    normalized = value.strip()
    if not normalized:
        raise ValueError("Identifier cannot be empty")
    return normalized


def compute_text_sha256(content: str) -> str:
    """Compute lowercase UTF-8 SHA-256 hex digest of exact message content."""
    return hashlib.sha256(content.encode("utf-8")).hexdigest()


def verify_text_sha256(content: str, expected_sha256: Optional[str]) -> bool:
    """Return True iff expected_sha256 is a valid 64-hex digest matching UTF-8 content."""
    if expected_sha256 is None:
        return False
    normalized = expected_sha256.strip().lower()
    if len(normalized) != 64 or any(c not in "0123456789abcdef" for c in normalized):
        return False
    return normalized == compute_text_sha256(content)


class MessageRecord(StrictModel):
    """One message from the original conversation export."""

    message_id: str
    speaker_id: Optional[str] = None
    content: str
    is_system: bool = False

    # Original evidence provenance, if supplied by the source.
    original_evidence_sha256: Optional[str] = None

    # Hash calculated from content by dataset tooling.
    # This must never be presented as an original evidence hash.
    dataset_text_sha256: Optional[str] = None

    @field_validator("message_id")
    @classmethod
    def validate_message_id(cls, value: str) -> str:
        return validate_identifier(value)

    @field_validator("speaker_id")
    @classmethod
    def validate_speaker_id(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return validate_identifier(value)

    @field_validator(
        "original_evidence_sha256",
        "dataset_text_sha256",
    )
    @classmethod
    def validate_hash(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        normalized = value.strip().lower()
        if len(normalized) != 64:
            raise ValueError("SHA-256 hash must contain 64 hexadecimal characters")
        if any(char not in "0123456789abcdef" for char in normalized):
            raise ValueError("SHA-256 hash contains invalid characters")
        return normalized

    @model_validator(mode="after")
    def validate_message(self) -> "MessageRecord":
        if not self.is_system and not self.speaker_id:
            raise ValueError("Non-system messages require a speaker_id")
        if self.dataset_text_sha256 is not None:
            expected = compute_text_sha256(self.content)
            if self.dataset_text_sha256 != expected:
                raise ValueError(
                    "dataset_text_sha256 does not match sha256(content.encode('utf-8'))"
                )
        return self


def with_dataset_text_hash(message: MessageRecord) -> MessageRecord:
    """Return a copy with dataset_text_sha256 computed, keeping original_evidence_sha256 intact."""
    return message.model_copy(
        update={"dataset_text_sha256": compute_text_sha256(message.content)}
    )


def build_message_windows(
    messages: Sequence[MessageRecord],
    *,
    window_size: int = 10,
    stride: int = 5,
    exclude_system_messages: bool = True,
) -> list[list[MessageRecord]]:
    """
    Build sliding conversation windows matching backend `_build_windows()` semantics:
    exclude system messages first, return [] if empty, return [eligible] if <= window_size,
    and preserve trailing partial windows at `stride` increments.
    """
    if window_size < 1 or stride < 1:
        raise ValueError("window_size and stride must be >= 1")
    if not exclude_system_messages:
        raise ValueError("System messages must be excluded before window generation")

    eligible = [msg for msg in messages if not msg.is_system]
    if not eligible:
        return []
    if len(eligible) <= window_size:
        return [list(eligible)]

    windows: list[list[MessageRecord]] = []
    idx = 0
    while idx < len(eligible):
        window = list(eligible[idx : idx + window_size])
        windows.append(window)
        if idx + window_size >= len(eligible):
            break
        idx += stride
    return windows


class ConversationRecord(StrictModel):
    """Conversation with exactly one declared target actor."""

    conversation_id: str
    target_actor_id: str
    messages: list[MessageRecord] = Field(min_length=1)

    template_family: Optional[str] = None
    root_conversation_id: Optional[str] = None

    @field_validator(
        "conversation_id",
        "target_actor_id",
        "template_family",
        "root_conversation_id",
    )
    @classmethod
    def normalize_identifiers(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return validate_identifier(value)

    @model_validator(mode="after")
    def validate_conversation(self) -> "ConversationRecord":
        message_ids = [message.message_id for message in self.messages]

        if len(message_ids) != len(set(message_ids)):
            raise ValueError(
                "Duplicate message IDs within conversation"
            )

        if self.root_conversation_id == self.conversation_id:
            raise ValueError(
                "A conversation cannot reference itself as its root"
            )

        return self


class MessageStageAnnotation(StrictModel):
    """Human label for one message and one behavioural stage."""

    message_id: str
    stage: GroomingStage
    label: AnnotationLabel
    unknown_reason: Optional[UnknownReason] = None

    @field_validator("message_id")
    @classmethod
    def validate_message_id(cls, value: str) -> str:
        return validate_identifier(value)

    @model_validator(mode="after")
    def validate_unknown_reason(self) -> "MessageStageAnnotation":
        if self.label == AnnotationLabel.UNKNOWN and self.unknown_reason is None:
            raise ValueError(
                "Unknown annotations require an unknown_reason"
            )

        if self.label != AnnotationLabel.UNKNOWN and self.unknown_reason is not None:
            raise ValueError(
                "unknown_reason is only permitted for unknown annotations"
            )

        return self


class AnnotatorSubmission(StrictModel):
    """One human annotator's complete submission for a conversation."""

    conversation_id: str
    annotator_id: str
    label_source: AnnotationSource
    guideline_version: str
    annotated_at: datetime
    annotations: list[MessageStageAnnotation] = Field(min_length=1)

    @field_validator(
        "conversation_id",
        "annotator_id",
        "guideline_version",
    )
    @classmethod
    def normalize_identifiers(cls, value: str) -> str:
        return validate_identifier(value)

    @field_validator("annotated_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("annotated_at must include a timezone")
        return value

    @model_validator(mode="after")
    def reject_duplicate_pairs(self) -> "AnnotatorSubmission":
        pairs = [
            (annotation.message_id, annotation.stage)
            for annotation in self.annotations
        ]

        if len(pairs) != len(set(pairs)):
            raise ValueError(
                "Duplicate message_id/stage annotation pairs"
            )

        return self


class AdjudicationRecord(StrictModel):
    """Third-party resolution of disputed annotation pairs."""

    conversation_id: str
    adjudicator_id: str
    guideline_version: str
    adjudicated_at: datetime
    annotations: list[MessageStageAnnotation] = Field(min_length=1)

    @field_validator(
        "conversation_id",
        "adjudicator_id",
        "guideline_version",
    )
    @classmethod
    def normalize_identifiers(cls, value: str) -> str:
        return validate_identifier(value)

    @field_validator("adjudicated_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("adjudicated_at must include a timezone")
        return value

    @model_validator(mode="after")
    def reject_duplicate_pairs(self) -> "AdjudicationRecord":
        pairs = [
            (annotation.message_id, annotation.stage)
            for annotation in self.annotations
        ]

        if len(pairs) != len(set(pairs)):
            raise ValueError(
                "Duplicate message_id/stage adjudication pairs"
            )

        return self


class ExpertReviewRecord(StrictModel):
    """Separate expert quality review; never replaces annotation."""

    conversation_id: str
    reviewer_id: str
    reviewed_at: datetime
    guideline_version: str
    outcome: ReviewOutcome
    notes: Optional[str] = None

    @field_validator(
        "conversation_id",
        "reviewer_id",
        "guideline_version",
    )
    @classmethod
    def normalize_identifiers(cls, value: str) -> str:
        return validate_identifier(value)

    @field_validator("reviewed_at")
    @classmethod
    def require_timezone(cls, value: datetime) -> datetime:
        if value.tzinfo is None or value.utcoffset() is None:
            raise ValueError("reviewed_at must include a timezone")
        return value


class EvidenceReference(StrictModel):
    """Reference to source evidence supporting a later finding."""

    message_id: str
    content_sha256: str
    role: EvidenceRole

    # Optional only when genuine source offsets are available.
    character_start: Optional[int] = Field(default=None, ge=0)
    character_end: Optional[int] = Field(default=None, ge=0)

    @field_validator("message_id")
    @classmethod
    def validate_message_id(cls, value: str) -> str:
        return validate_identifier(value)

    @field_validator("content_sha256")
    @classmethod
    def validate_content_hash(cls, value: str) -> str:
        normalized = value.strip().lower()
        if len(normalized) != 64 or any(
            char not in "0123456789abcdef" for char in normalized
        ):
            raise ValueError("Invalid SHA-256 content hash")
        return normalized

    @model_validator(mode="after")
    def validate_offsets(self) -> "EvidenceReference":
        if (
            self.character_start is not None
            and self.character_end is not None
            and self.character_end < self.character_start
        ):
            raise ValueError("character_end cannot precede character_start")
        return self
