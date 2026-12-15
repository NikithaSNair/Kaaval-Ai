"""Focused tests for KAAVAL-AI D5 conservative preprocessing (neutral fixtures only)."""

from __future__ import annotations

import pytest

from ml.data.export import (
    ExportedMessageAnnotation,
    ExportedMessageRecord,
    GoldLabelProvenance,
)
from ml.data.schemas import (
    AnnotationLabel,
    AnnotationSource,
    GroomingStage,
    compute_text_sha256,
)
from ml.train.stage_train import (
    PreprocessingConfig,
    normalize_text,
    preprocess_exported_message,
    preprocess_text,
)


def _sample_provenance() -> GoldLabelProvenance:
    return GoldLabelProvenance(
        resolution_source="unanimous_independent",
        annotator_ids=["ann_a", "ann_b"],
        label_sources=[
            AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR,
            AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR,
        ],
        guideline_versions=["v1.0"],
    )


def _make_exported_msg(text: str, *, orig_sha: str | None = None) -> ExportedMessageRecord:
    prov = _sample_provenance()
    labels = {
        stage: ExportedMessageAnnotation(
            stage=stage,
            label=AnnotationLabel.ABSENT,
            provenance=prov,
        )
        for stage in GroomingStage
    }
    return ExportedMessageRecord(
        message_id="msg-1",
        speaker_id="speaker-a",
        is_system=False,
        is_target_actor=True,
        text_original=text,
        original_evidence_sha256=orig_sha,
        dataset_text_sha256=compute_text_sha256(text),
        stage_labels=labels,
    )


def test_original_evidence_and_hashes_unchanged() -> None:
    raw_text = "Check   station schedule!! \n Don't skip   bus 🚌"
    orig_evidence_sha = compute_text_sha256("raw-custody-record")
    msg = _make_exported_msg(raw_text, orig_sha=orig_evidence_sha)
    before_dataset_sha = msg.dataset_text_sha256

    cfg = PreprocessingConfig(
        input_mode="normalized",
        normalize_whitespace=True,
        reduce_repeated_chars=True,
        reduce_repeated_words=True,
    )
    out = preprocess_exported_message(msg, cfg)

    assert msg.text_original == raw_text
    assert msg.dataset_text_sha256 == before_dataset_sha
    assert msg.original_evidence_sha256 == orig_evidence_sha
    assert out.text_original == raw_text
    assert out.dataset_text_sha256 == before_dataset_sha
    assert out.original_evidence_sha256 == orig_evidence_sha
    assert out.text_normalized != out.text_original

    padded = "  Leading and trailing spaces!  "
    padded_out = preprocess_text(padded, PreprocessingConfig(input_mode="original"))
    assert padded_out.text_original == padded
    assert padded_out.model_input_text == padded
    assert padded_out.dataset_text_sha256 == compute_text_sha256(padded)


def test_unicode_and_whitespace_normalization() -> None:
    raw = "Cafe\u0301\t  timetable\r\n  ഇന്ന്\tവൈകിട്ട്   ക്ലാസ്സ് ഉണ്ടോ?  "
    cfg = PreprocessingConfig(unicode_form="NFC", normalize_whitespace=True)
    norm = normalize_text(raw, cfg)

    assert "Caf\u00e9 timetable\nഇന്ന് വൈകിട്ട് ക്ലാസ്സ് ഉണ്ടോ?" == norm
    assert normalize_text(raw, cfg) == norm


def test_conservative_repeated_character_and_repeated_word_handling() -> None:
    raw = "Helloooooo ok ok ok 10000!!! സ്കൂളിൽ അഅഅഅ"
    default_cfg = PreprocessingConfig()
    assert normalize_text(raw, default_cfg) == raw

    norm_cfg = PreprocessingConfig(
        reduce_repeated_chars=True,
        max_char_repetition=2,
        reduce_repeated_words=True,
        max_word_repetition=2,
    )
    out = normalize_text(raw, norm_cfg)
    assert out == "Helloo ok ok 10000!!! സ്കൂളിൽ അഅ"

    # Punctuation-separated repeated words stay intact cleanly.
    assert (
        normalize_text("No, no, no! Wait wait wait.", norm_cfg)
        == "No, no, no! Wait wait wait."
    )
    assert (
        normalize_text("No, no, no! wait wait wait.", norm_cfg)
        == "No, no, no! wait wait."
    )


def test_preserves_punctuation_emoji_negation_and_line_boundaries() -> None:
    raw = "No, I do not want coffee! Nevermind 😅\nSee you tomorrow?"
    cfg = PreprocessingConfig(
        input_mode="normalized",
        normalize_whitespace=True,
        preserve_line_boundaries=True,
    )
    norm = normalize_text(raw, cfg)
    assert "No," in norm
    assert "not" in norm
    assert "Nevermind" in norm
    assert "😅" in norm
    assert "!" in norm and "?" in norm
    assert "\n" in norm


def test_input_modes_and_optional_variant_map_without_invented_lexicon() -> None:
    base_cfg = PreprocessingConfig()
    assert base_cfg.manglish_variant_map == {}

    text = "Innu   meeting   undo?"
    orig_out = preprocess_text(text, PreprocessingConfig(input_mode="original"))
    norm_out = preprocess_text(text, PreprocessingConfig(input_mode="normalized"))
    both_out = preprocess_text(text, PreprocessingConfig(input_mode="both"))

    assert orig_out.model_input_text == text
    assert norm_out.model_input_text == "Innu meeting undo?"
    assert both_out.model_input_text == f"{text} [SEP_NORM] Innu meeting undo?"

    custom_cfg = PreprocessingConfig(
        input_mode="both",
        manglish_variant_map={"innu": "today_token"},
    )
    mapped = preprocess_text(text, custom_cfg)
    assert mapped.text_original == text
    assert mapped.text_normalized == "today_token meeting undo?"
    assert "today_token" in mapped.model_input_text

    with pytest.raises(ValueError):
        PreprocessingConfig(manglish_variant_map={"": "x"})
