"""Focused tests for KAAVAL-AI D2 cross-partition leakage detection."""

from ml.data.leakage import (
    LeakageSeverity,
    check_exact_leakage,
    check_near_duplicate_leakage,
    detect_leakage,
    normalize_for_lexical_similarity,
)
from ml.data.schemas import ConversationRecord, MessageRecord, compute_text_sha256
from ml.data.validate import load_config


def _msg(
    message_id: str,
    content: str,
    *,
    speaker_id: str | None = "ACTOR_A",
    is_system: bool = False,
    original_evidence_sha256: str | None = None,
) -> MessageRecord:
    return MessageRecord(
        message_id=message_id,
        speaker_id=None if is_system else speaker_id,
        content=content,
        is_system=is_system,
        original_evidence_sha256=original_evidence_sha256,
    )


def _conv(
    conversation_id: str,
    messages: list[MessageRecord],
    *,
    template_family: str | None = None,
    root_conversation_id: str | None = None,
) -> ConversationRecord:
    return ConversationRecord(
        conversation_id=conversation_id,
        target_actor_id="ACTOR_A",
        messages=messages,
        template_family=template_family,
        root_conversation_id=root_conversation_id,
    )


def test_long_exact_cross_partition_message_duplicate_is_error() -> None:
    text = "LONG_NEUTRAL_PLACEHOLDER_MESSAGE_FOR_SPLIT_LEAKAGE_TEST"
    c1 = _conv("C1", [_msg("M1_C1", text)])
    c2 = _conv("C2", [_msg("M1_C2", text)])
    c3 = _conv("C3", [_msg("M1_C3", "DIFFERENT_PLACEHOLDER_MESSAGE_0003")])

    report = detect_leakage([c1, c2, c3], {"C1": "train", "C2": "dev", "C3": "test"})

    assert report.passed is False
    assert report.error_count >= 1
    assert any(
        f.rule_id == "exact_shared_message_hash"
        and f.severity == LeakageSeverity.ERROR
        and f.partitions == ["dev", "train"]
        for f in report.findings
    )


def test_short_exact_cross_partition_message_duplicate_is_warning_only() -> None:
    # Fewer than 20 characters after whitespace stripping -> warning, not error.
    short_text = "  OK_ACK_01  "
    assert len(short_text.strip()) < 20
    c1 = _conv("C1", [_msg("M1_A", short_text), _msg("M2_A", "UNIQUE_TRAIN_LONG_MSG_ALPHA_01")])
    c2 = _conv("C2", [_msg("M1_B", short_text), _msg("M2_B", "UNIQUE_DEV_LONG_MSG_BETA_02")])
    c3 = _conv("C3", [_msg("M1_C", "UNIQUE_TEST_LONG_MSG_GAMMA_03")])

    report = detect_leakage([c1, c2, c3], {"C1": "train", "C2": "dev", "C3": "test"})

    assert report.passed is True
    assert report.error_count == 0
    assert any(
        f.rule_id == "exact_shared_short_message_hash"
        and f.severity == LeakageSeverity.WARNING
        for f in report.findings
    )


def test_same_raw_message_id_without_corroboration_is_not_leakage() -> None:
    c1 = _conv("C1", [_msg("M1", "SYNTHETIC_TRAIN_SAMPLE_UNIQUE_MESSAGE_ALPHA")])
    c2 = _conv("C2", [_msg("M1", "SYNTHETIC_DEV_SAMPLE_COMPLETELY_DIFFERENT_BETA")])
    c3 = _conv("C3", [_msg("M1", "SYNTHETIC_TEST_SAMPLE_ANOTHER_MESSAGE_GAMMA")])

    report = detect_leakage([c1, c2, c3], {"C1": "train", "C2": "dev", "C3": "test"})

    assert report.passed is True
    assert report.error_count == 0
    assert report.findings == []


def test_same_raw_message_id_with_provenance_corroboration_only_is_warning() -> None:
    ev_hash = "d" * 64
    c1 = _conv("C1", [_msg("M1", "ALPHA_ORIGINAL_VARIANT_TEXT_0001", original_evidence_sha256=ev_hash)])
    c2 = _conv("C2", [_msg("M1", "BETA_COMPLETELY_REWRITTEN_LINE_0002", original_evidence_sha256=ev_hash)])
    c3 = _conv("C3", [_msg("M1", "GAMMA_UNRELATED_TEST_LINE_0003")])

    report = detect_leakage([c1, c2, c3], {"C1": "train", "C2": "dev", "C3": "test"})

    assert report.passed is True
    assert report.error_count == 0
    assert any(
        f.rule_id == "shared_raw_message_id_partial_corroboration"
        and f.severity == LeakageSeverity.WARNING
        for f in report.findings
    )


def test_same_raw_message_id_with_exact_content_corroboration_is_error() -> None:
    text = "EXACT_CORROBORATED_MESSAGE_CONTENT_OVER_TWENTY_CHARS"
    c1 = _conv("C1", [_msg("M1", text)])
    c2 = _conv("C2", [_msg("M1", text)])
    c3 = _conv("C3", [_msg("M1", "UNRELATED_TEST_MESSAGE_OVER_TWENTY_CHARS")])

    report = detect_leakage([c1, c2, c3], {"C1": "train", "C2": "dev", "C3": "test"})

    assert report.passed is False
    assert any(
        f.rule_id == "shared_raw_message_id_corroborated"
        and f.severity == LeakageSeverity.ERROR
        and f.message_ids == ["C1:M1", "C2:M1"]
        for f in report.findings
    )


def test_exact_conversation_and_window_duplicates_are_errors() -> None:
    # 10 short (<20 char) messages individually, so individual messages alone are only warnings,
    # while matching window + conversation sequences MUST be hard errors.
    msgs_1 = [_msg(f"A{i}", f"SHORT_{i}") for i in range(10)]
    msgs_2 = [_msg(f"B{i}", f"SHORT_{i}") for i in range(10)]
    msgs_3 = [_msg(f"C{i}", f"OTHER_{i}") for i in range(10)]

    report = detect_leakage(
        [_conv("C1", msgs_1), _conv("C2", msgs_2), _conv("C3", msgs_3)],
        {"C1": "train", "C2": "dev", "C3": "test"},
    )

    assert report.passed is False
    rule_ids = {f.rule_id: f.severity for f in report.findings}
    assert rule_ids["exact_shared_conversation_hash"] == LeakageSeverity.ERROR
    assert rule_ids["exact_shared_window_hash"] == LeakageSeverity.ERROR


def test_template_family_and_root_group_cross_partition_violations() -> None:
    c1 = _conv("C1", [_msg("M1_1", "UNIQUE_TRAIN_ONE_LONG_ENOUGH_STRING")], template_family="FAM_X")
    c2 = _conv("C2", [_msg("M2_1", "UNIQUE_DEV_TWO_LONG_ENOUGH_STRING")], root_conversation_id="C1")
    c3 = _conv("C3", [_msg("M3_1", "UNIQUE_TEST_THREE_LONG_ENOUGH_STRING")])

    report = detect_leakage([c1, c2, c3], {"C1": "train", "C2": "dev", "C3": "test"})

    assert report.passed is False
    assert any(
        f.rule_id == "group_root_separation_violation"
        and f.severity == LeakageSeverity.ERROR
        for f in report.findings
    )


def test_shared_original_evidence_sha256_warns_by_default_and_supports_strict_override() -> None:
    ev_hash = "a" * 64
    c1 = _conv("C1", [_msg("M1_1", "FIRST_DISTINCT_TRAIN_MESSAGE_TWENTY_CHARS", original_evidence_sha256=ev_hash)])
    c2 = _conv("C2", [_msg("M2_1", "SECOND_DISTINCT_DEV_MESSAGE_TWENTY_CHARS", original_evidence_sha256=ev_hash)])
    c3 = _conv("C3", [_msg("M3_1", "THIRD_DISTINCT_TEST_MESSAGE_TWENTY_CHARS")])

    default_report = detect_leakage([c1, c2, c3], {"C1": "train", "C2": "dev", "C3": "test"})
    assert default_report.passed is True
    assert default_report.warning_count == 1
    assert default_report.findings[0].rule_id == "shared_original_evidence_sha256"
    assert default_report.findings[0].severity == LeakageSeverity.WARNING

    strict_cfg = load_config()
    strict_cfg["leakage"]["strict_original_evidence_isolation"] = True
    strict_report = detect_leakage(
        [c1, c2, c3],
        {"C1": "train", "C2": "dev", "C3": "test"},
        config=strict_cfg,
    )
    assert strict_report.passed is False
    assert strict_report.findings[0].severity == LeakageSeverity.ERROR


def test_near_duplicate_lexical_warning_does_not_mutate_content_or_hashes() -> None:
    orig_a = "Token_One Token_Two Token_Three Token_Four Token_Five Token_Six!"
    orig_b = "token_one token_two token_three token_four token_five token_seven"
    # Below 5 tokens should be ignored by near-duplicate checks:
    short_a = "alpha beta gamma delta"
    short_b = "alpha beta gamma delta2"

    m_a = _msg("MA", orig_a).model_copy(
        update={"dataset_text_sha256": compute_text_sha256(orig_a)}
    )
    m_b = _msg("MB", orig_b).model_copy(
        update={"dataset_text_sha256": compute_text_sha256(orig_b)}
    )

    c1 = _conv("C1", [m_a, _msg("MS1", short_a)])
    c2 = _conv("C2", [m_b, _msg("MS2", short_b)])
    c3 = _conv("C3", [_msg("MC", "Completely unrelated placeholder tokens for test partition")])

    snapshot = (c1.model_dump(), c2.model_dump())
    near = check_near_duplicate_leakage(
        [c1, c2, c3],
        {"C1": "train", "C2": "dev", "C3": "test"},
    )
    exact, _ = check_exact_leakage(
        [c1, c2, c3],
        {"C1": "train", "C2": "dev", "C3": "test"},
    )

    assert exact == []
    assert any(
        f.rule_id == "near_duplicate_message_lexical"
        and f.severity == LeakageSeverity.WARNING
        and f.similarity_score is not None
        and f.similarity_score >= 0.85
        for f in near
    )
    assert not any("MS1" in f.message_ids for f in near)
    assert (c1.model_dump(), c2.model_dump()) == snapshot
    assert normalize_for_lexical_similarity(orig_a) == (
        "token_one token_two token_three token_four token_five token_six"
    )


def test_system_messages_excluded_from_content_and_lexical_leakage() -> None:
    sys_text = "SYSTEM_EVENT_TIMESTAMP_JOINED_CONVERSATION_LOG_OVER_20_CHARS"
    c1 = _conv("C1", [_msg("SYS1", sys_text, is_system=True), _msg("M1", "TRAIN_MSG_UNIQUE_CONTENT_OVER_20")])
    c2 = _conv("C2", [_msg("SYS2", sys_text, is_system=True), _msg("M2", "DEV_MSG_UNIQUE_CONTENT_OVER_20")])
    c3 = _conv("C3", [_msg("M3", "TEST_MSG_UNIQUE_CONTENT_OVER_20")])

    report = detect_leakage([c1, c2, c3], {"C1": "train", "C2": "dev", "C3": "test"})

    assert report.passed is True
    assert report.findings == []
    assert any("cross-lingual" in lim for lim in report.limitations)


def test_pruned_near_duplicate_matches_exhaustive_reference() -> None:
    from difflib import SequenceMatcher
    from ml.data.leakage import _tokenize_normalized, _word_ngrams

    # Includes:
    # - Case A: zero 3-gram Jaccard overlap yet high SequenceMatcher (>= 0.85)
    # - Case B: punctuation/case variation -> normalized Jaccard == 1.0 & seq == 1.0
    # - Case C: different length unrelated strings cleanly pruned out
    convs = [
        _conv(
            "C_TR",
            [
                _msg("T1", "alpha_token beta_token middle_one delta_token epsilon_token"),
                _msg("T2", "One Two Three Four Five Six Seven Eight"),
                _msg("T3", "completely unrelated vocabulary apple banana cherry date elderberry fig"),
            ],
        ),
        _conv(
            "C_DV",
            [
                _msg("D1", "alpha_token beta_token middle_two delta_token epsilon_token"),
                _msg("D2", "one, two, three, four, five, six, seven, eight!"),
                _msg("D3", "short five word unrelated sentence"),
            ],
        ),
        _conv(
            "C_TS",
            [
                _msg("S1", "zeta theta iota kappa lambda mu nu xi"),
            ],
        ),
    ]
    splits = {"C_TR": "train", "C_DV": "dev", "C_TS": "test"}

    optimized = check_near_duplicate_leakage(convs, splits)

    # Brute-force reference over all cross-partition message pairs (>= 5 tokens, non-exact-hash)
    ref_pairs: set[tuple[str, str]] = set()
    all_msgs = [
        (splits[c.conversation_id], f"{c.conversation_id}:{m.message_id}", m)
        for c in convs
        for m in c.messages
        if not m.is_system and len(_tokenize_normalized(m.content)) >= 5
    ]
    for i in range(len(all_msgs)):
        pa, ida, ma = all_msgs[i]
        ta = _tokenize_normalized(ma.content)
        na = " ".join(ta)
        ga = _word_ngrams(ta, 3)
        for j in range(i + 1, len(all_msgs)):
            pb, idb, mb = all_msgs[j]
            if pa == pb or compute_text_sha256(ma.content) == compute_text_sha256(mb.content):
                continue
            tb = _tokenize_normalized(mb.content)
            nb = " ".join(tb)
            gb = _word_ngrams(tb, 3)
            jacc = len(ga & gb) / len(ga | gb) if (ga and gb) else 0.0
            seq = SequenceMatcher(None, na, nb).ratio()
            if jacc >= 0.85 or seq >= 0.85:
                ref_pairs.add(tuple(sorted((ida, idb))))

    msg_findings = [f for f in optimized if f.rule_id == "near_duplicate_message_lexical"]
    opt_pairs = {tuple(sorted(f.message_ids)) for f in msg_findings}
    assert opt_pairs == ref_pairs
    assert ("C_DV:D1", "C_TR:T1") in opt_pairs
    assert ("C_DV:D2", "C_TR:T2") in opt_pairs
