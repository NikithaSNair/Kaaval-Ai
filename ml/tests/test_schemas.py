"""Focused tests for ML-side windowing and UTF-8 SHA-256 provenance."""

import hashlib

import pytest
from pydantic import ValidationError

from ml.data.schemas import (
    ConversationRecord,
    MessageRecord,
    build_message_windows,
    compute_text_sha256,
    verify_text_sha256,
    with_dataset_text_hash,
)
from ml.data.validate import build_configured_windows, load_config


def _msg(
    message_id: str,
    content: str,
    *,
    speaker_id: str | None = "ACTOR_A",
    is_system: bool = False,
    original_evidence_sha256: str | None = None,
    dataset_text_sha256: str | None = None,
) -> MessageRecord:
    return MessageRecord(
        message_id=message_id,
        speaker_id=None if is_system else speaker_id,
        content=content,
        is_system=is_system,
        original_evidence_sha256=original_evidence_sha256,
        dataset_text_sha256=dataset_text_sha256,
    )


def test_empty_messages_returns_no_windows() -> None:
    assert build_message_windows([]) == []


def test_only_system_messages_returns_no_windows() -> None:
    messages = [
        _msg("SYS_1", "MSG_SYS_01", is_system=True),
        _msg("SYS_2", "MSG_SYS_02", is_system=True),
    ]
    assert build_message_windows(messages) == []


def test_mixed_system_and_non_system_excludes_system_without_mutation() -> None:
    messages = [
        _msg("SYS_1", "MSG_SYS_01", is_system=True),
        _msg("M1", "MSG_NEUTRAL_01", speaker_id="ACTOR_A"),
        _msg("SYS_2", "MSG_SYS_02", is_system=True),
        _msg("M2", "MSG_NEUTRAL_02", speaker_id="ACTOR_B"),
        _msg("M3", "MSG_NEUTRAL_03", speaker_id="ACTOR_A"),
        _msg("SYS_3", "MSG_SYS_03", is_system=True),
    ]
    snapshot_before = [m.model_dump() for m in messages]

    windows = build_message_windows(messages, window_size=10, stride=5)

    assert len(windows) == 1
    assert [m.message_id for m in windows[0]] == ["M1", "M2", "M3"]
    assert all(not m.is_system for m in windows[0])
    assert [m.model_dump() for m in messages] == snapshot_before


def test_ten_messages_produces_single_window() -> None:
    messages = [
        _msg(f"M{i}", f"MSG_NEUTRAL_{i:02d}", speaker_id="ACTOR_A")
        for i in range(1, 11)
    ]
    windows = build_message_windows(messages, window_size=10, stride=5)

    assert len(windows) == 1
    assert [m.message_id for m in windows[0]] == [f"M{i}" for i in range(1, 11)]


def test_eleven_messages_preserves_backend_final_partial_window() -> None:
    messages = [
        _msg(f"M{i}", f"MSG_NEUTRAL_{i:02d}", speaker_id="ACTOR_A")
        for i in range(1, 12)
    ]
    conv = ConversationRecord(
        conversation_id="CONV_WIN_11",
        target_actor_id="ACTOR_A",
        messages=messages,
    )

    windows = build_configured_windows(conv, config=load_config())

    assert [[m.message_id for m in w] for w in windows] == [
        [f"M{i}" for i in range(1, 11)],
        [f"M{i}" for i in range(6, 12)],
    ]


def test_longer_conversation_overlapping_windows_match_backend() -> None:
    # 16 non-system messages interleaved with system lines -> 3 overlapping windows
    messages: list[MessageRecord] = [_msg("SYS_0", "MSG_SYS_0", is_system=True)]
    for i in range(1, 17):
        messages.append(_msg(f"M{i}", f"MSG_NEUTRAL_{i:02d}", speaker_id="ACTOR_A"))
        if i % 4 == 0:
            messages.append(_msg(f"SYS_{i}", f"MSG_SYS_{i}", is_system=True))

    windows = build_message_windows(messages, window_size=10, stride=5)

    assert [[m.message_id for m in w] for w in windows] == [
        [f"M{i}" for i in range(1, 11)],
        [f"M{i}" for i in range(6, 16)],
        [f"M{i}" for i in range(11, 17)],
    ]


def test_correct_sha256_calculation_and_helper() -> None:
    content = "MSG_NEUTRAL_HELLO_01"
    expected = hashlib.sha256(content.encode("utf-8")).hexdigest()

    assert compute_text_sha256(content) == expected

    msg = _msg("M1", content)
    hashed = with_dataset_text_hash(msg)
    assert msg.dataset_text_sha256 is None
    assert hashed.dataset_text_sha256 == expected
    assert hashed.original_evidence_sha256 is None


def test_correct_hash_verification_and_normalization() -> None:
    content = "MSG_NEUTRAL_VERIFY_02"
    digest = hashlib.sha256(content.encode("utf-8")).hexdigest()

    assert verify_text_sha256(content, digest) is True
    assert verify_text_sha256(content, digest.upper()) is True
    assert verify_text_sha256(content, None) is False

    msg = _msg("M1", content, dataset_text_sha256=digest.upper())
    assert msg.dataset_text_sha256 == digest


def test_incorrect_or_malformed_hash_rejected() -> None:
    content = "MSG_NEUTRAL_REJECT_03"
    wrong_digest = "0" * 64

    assert verify_text_sha256(content, wrong_digest) is False
    assert verify_text_sha256(content, "not-a-sha256") is False

    with pytest.raises(ValidationError, match="dataset_text_sha256"):
        _msg("M1", content, dataset_text_sha256=wrong_digest)

    with pytest.raises(ValidationError, match="64 hexadecimal characters"):
        _msg("M1", content, dataset_text_sha256="abc123")


def test_unicode_and_malayalam_utf8_sha256() -> None:
    malayalam_text = "\u0d2e\u0d32\u0d2f\u0d3e\u0d33\u0d02 \u0d38\u0d28\u0d4d\u0d26\u0d47\u0d36\u0d02 01 \u2014 \u2705"
    expected = hashlib.sha256(malayalam_text.encode("utf-8")).hexdigest()

    assert compute_text_sha256(malayalam_text) == expected
    assert verify_text_sha256(malayalam_text, expected) is True

    msg = _msg("M_ML", malayalam_text, dataset_text_sha256=expected)
    assert msg.dataset_text_sha256 == expected


def test_original_evidence_sha256_preserved_and_separate() -> None:
    orig_file_hash = "a" * 64
    content = "MSG_NEUTRAL_EVIDENCE_04"
    text_hash = hashlib.sha256(content.encode("utf-8")).hexdigest()
    assert orig_file_hash != text_hash

    msg = _msg(
        "M1",
        content,
        original_evidence_sha256=orig_file_hash,
    )
    assert msg.original_evidence_sha256 == orig_file_hash
    assert msg.dataset_text_sha256 is None

    updated = with_dataset_text_hash(msg)
    assert updated.dataset_text_sha256 == text_hash
    assert updated.original_evidence_sha256 == orig_file_hash
    assert msg.dataset_text_sha256 is None
