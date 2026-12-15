"""Focused tests for KAAVAL-AI D5 stage classification pipeline (neutral fixtures only)."""

from __future__ import annotations

import json
from pathlib import Path
from typing import Optional

import numpy as np
import pytest

from ml.data.export import (
    ExportedConversationRecord,
    ExportedMessageAnnotation,
    ExportedMessageRecord,
    GoldLabelProvenance,
)
from ml.data.schemas import (
    AnnotationLabel,
    AnnotationSource,
    ConversationRecord,
    GroomingStage,
    MessageRecord,
    UnknownReason,
    compute_text_sha256,
)
from ml.train.stage_train import (
    INVESTIGATOR_SUPPORT_DISCLAIMER,
    STAGE_NAMES,
    AugmentationMethod,
    AugmentationProvenance,
    FewShotProtocolSpec,
    MessageLanguageMetadata,
    PartitionLeakageError,
    PreprocessingConfig,
    SplitPolicyConfig,
    StageConfig,
    StageDataConfig,
    StageModelConfig,
    StageTrainingConfig,
    _build_d3_result_artifact,
    build_stage_message_examples,
    compute_masked_bce_loss_numpy,
    evaluate_stage_predictions_with_subgroups,
    generate_model_card_stub,
    identify_unseen_template_families,
    load_stage_config,
    message_predictions_to_eval_samples,
    split_source_conversations_before_augmentation,
    train_stage_model,
    tune_stage_thresholds_on_dev,
    validate_augmented_records_for_training,
    verify_no_family_leakage,
)


def _prov() -> GoldLabelProvenance:
    return GoldLabelProvenance(
        resolution_source="unanimous_independent",
        annotator_ids=["ann_1", "ann_2"],
        label_sources=[
            AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR,
            AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR,
        ],
        guideline_versions=["v1.0"],
    )


def _make_exported_message(
    msg_id: str,
    text: str,
    *,
    is_target: bool = True,
    is_system: bool = False,
    stage_overrides: Optional[dict[GroomingStage, AnnotationLabel]] = None,
) -> ExportedMessageRecord:
    prov = _prov()
    labels: dict[GroomingStage, ExportedMessageAnnotation] = {}
    if not is_system:
        for stage in STAGE_NAMES:
            if not is_target:
                lbl = AnnotationLabel.NOT_APPLICABLE
            elif stage_overrides and stage in stage_overrides:
                lbl = stage_overrides[stage]
            else:
                lbl = AnnotationLabel.ABSENT
            reason = (
                UnknownReason.AMBIGUOUS_CONTEXT
                if lbl == AnnotationLabel.UNKNOWN
                else None
            )
            labels[stage] = ExportedMessageAnnotation(
                stage=stage,
                label=lbl,
                unknown_reason=reason,
                provenance=prov,
            )

    return ExportedMessageRecord(
        message_id=msg_id,
        speaker_id=None if is_system else ("actor_a" if is_target else "actor_b"),
        is_system=is_system,
        is_target_actor=False if is_system else is_target,
        text_original=text,
        original_evidence_sha256=compute_text_sha256(f"raw:{msg_id}"),
        dataset_text_sha256=compute_text_sha256(text),
        stage_labels=labels,
    )


def _make_exported_conv(
    conv_id: str,
    partition: str,
    family: Optional[str],
    messages: list[ExportedMessageRecord],
) -> ExportedConversationRecord:
    return ExportedConversationRecord(
        conversation_id=conv_id,
        partition=partition,  # type: ignore[arg-type]
        target_actor_id="actor_a",
        template_family=family,
        messages=messages,
    )


def test_deterministic_config_and_invalid_configurations() -> None:
    cfg_path = Path(__file__).resolve().parent.parent / "configs" / "stage.yaml"
    cfg_first = load_stage_config(cfg_path)
    cfg_second = load_stage_config(cfg_path)
    assert cfg_first == cfg_second

    assert tuple(cfg_first.stages) == STAGE_NAMES
    assert cfg_first.model.pretrained_name == "google/muril-base-cased"
    assert cfg_first.model.comparison_candidates == [
        "google/muril-base-cased",
        "FacebookAI/xlm-roberta-base",
    ]
    assert cfg_first.split_policy.split_seed == 42
    assert cfg_first.training.random_seed == 42

    # Additional backbones remain configurable without code modifications.
    for candidate in (
        "FacebookAI/xlm-roberta-base",
        "ai4bharat/indic-bert",
        "bert-base-multilingual-cased",
    ):
        updated = StageConfig.model_validate(
            {
                **cfg_first.model_dump(),
                "model": {**cfg_first.model.model_dump(), "pretrained_name": candidate},
            }
        )
        assert updated.model.pretrained_name == candidate

    # Reject invalid configs cleanly.
    with pytest.raises(ValueError):
        StageModelConfig(pretrained_name="   ")
    with pytest.raises(ValueError):
        StageModelConfig(dropout=1.2)
    with pytest.raises(ValueError):
        SplitPolicyConfig(train_ratio=0.80, dev_ratio=0.10, test_ratio=0.10)
    with pytest.raises(ValueError):
        StageTrainingConfig(metric_for_best_model="eval_loss", greater_is_better=True)
    with pytest.raises(ValueError):
        StageConfig.model_validate({**cfg_first.model_dump(), "stages": ["trust"]})


def test_multilabel_absent_mixed_unknown_and_not_applicable_masking() -> None:
    conv = _make_exported_conv(
        "conv-policy",
        "train",
        "fam-alpha",
        [
            _make_exported_message("sys-0", "Chat log exported", is_system=True),
            _make_exported_message(
                "m-mixed",
                "Checked timetable entry one.",
                is_target=True,
                stage_overrides={
                    GroomingStage.TRUST: AnnotationLabel.PRESENT,
                    GroomingStage.ISOLATION: AnnotationLabel.UNKNOWN,
                    GroomingStage.SECRECY: AnnotationLabel.ABSENT,
                    GroomingStage.SEXUALIZATION: AnnotationLabel.PRESENT,
                    GroomingStage.COERCION: AnnotationLabel.ABSENT,
                },
            ),
            _make_exported_message(
                "m-absent",
                "Library closes at 5pm.",
                is_target=True,
            ),
            _make_exported_message("m-non-target", "Noted, thank you.", is_target=False),
        ],
    )

    examples = build_stage_message_examples(
        [conv],
        StageDataConfig(context_before=1, context_after=1),
        PreprocessingConfig(input_mode="original"),
        drop_fully_masked=False,
    )
    assert [ex.message_id for ex in examples] == ["m-mixed", "m-absent", "m-non-target"]

    ex_mixed, ex_absent, ex_non_target = examples
    # Mixed positive/absent/unknown
    assert ex_mixed.targets == [1.0, 0.0, 0.0, 1.0, 0.0]
    assert ex_mixed.label_mask == [1.0, 0.0, 1.0, 1.0, 1.0]

    # Pure absent target actor -> all zeros, all masked in (1.0)
    assert ex_absent.targets == [0.0, 0.0, 0.0, 0.0, 0.0]
    assert ex_absent.label_mask == [1.0, 1.0, 1.0, 1.0, 1.0]

    # Non-target actor -> all not_applicable -> completely masked out (0.0)
    assert ex_non_target.targets == [0.0, 0.0, 0.0, 0.0, 0.0]
    assert ex_non_target.label_mask == [0.0, 0.0, 0.0, 0.0, 0.0]

    # Masked loss invariance check for unknown and not_applicable entries.
    logits_1 = np.array(
        [
            [2.0, 100.0, -2.0, 1.5, -1.0],
            [-2.0, -2.0, -2.0, -2.0, -2.0],
            [50.0, 50.0, 50.0, 50.0, 50.0],
        ]
    )
    logits_2 = np.array(
        [
            [2.0, -100.0, -2.0, 1.5, -1.0],
            [-2.0, -2.0, -2.0, -2.0, -2.0],
            [-50.0, -50.0, -50.0, -50.0, -50.0],
        ]
    )
    targets = np.array([ex.targets for ex in examples])
    masks = np.array([ex.label_mask for ex in examples])
    assert compute_masked_bce_loss_numpy(logits_1, targets, masks) == pytest.approx(
        compute_masked_bce_loss_numpy(logits_2, targets, masks)
    )


def _source_conv(cid: str, fam: str) -> ConversationRecord:
    return ConversationRecord(
        conversation_id=cid,
        target_actor_id="u1",
        template_family=fam,
        messages=[
            MessageRecord(message_id=f"{cid}-1", speaker_id="u1", content="Bus arrives at 8am tomorrow morning."),
            MessageRecord(message_id=f"{cid}-2", speaker_id="u2", content="Noted with thanks for the update."),
        ],
    )


def test_template_family_leakage_and_train_only_augmentation_experiments() -> None:
    sources = [_source_conv(f"src-{i}", f"fam-{i}") for i in range(1, 8)]
    split_plan = split_source_conversations_before_augmentation(sources, seed=42)

    train_cids = [c for c, p in split_plan.conversation_to_partition.items() if p == "train"]
    dev_cids = [c for c, p in split_plan.conversation_to_partition.items() if p == "dev"]
    test_cids = [c for c, p in split_plan.conversation_to_partition.items() if p == "test"]
    assert train_cids and dev_cids and test_cids

    train_src = train_cids[0]
    train_fam = split_plan.conversation_to_family[train_src]
    assert train_fam is not None

    # Valid training-only augmentation (human-reviewed MT & paraphrase).
    mt_aug = _make_exported_conv(
        "aug-mt-reviewed",
        "train",
        train_fam,
        [_make_exported_message("mt-1", "Bus schedule confirmed for tomorrow morning.")],
    )
    mt_prov = AugmentationProvenance(
        augmented_conversation_id="aug-mt-reviewed",
        source_conversation_id=train_src,
        source_template_family=train_fam,
        source_partition="train",
        target_partition="train",
        method=AugmentationMethod.MACHINE_TRANSLATION_REVIEWED,
        human_reviewed=True,
    )
    assert len(validate_augmented_records_for_training(split_plan, [mt_aug], [mt_prov])) == 1

    # Unreviewed MT augmentation must fail closed.
    with pytest.raises(ValueError, match="human-reviewed"):
        AugmentationProvenance(
            augmented_conversation_id="aug-mt-unreviewed",
            source_conversation_id=train_src,
            source_template_family=train_fam,
            source_partition="train",
            target_partition="train",
            method=AugmentationMethod.MACHINE_TRANSLATION_REVIEWED,
            human_reviewed=False,
        )

    # MLM cannot be registered as labelled stage augmentation.
    with pytest.raises(ValueError, match="Domain-adaptive MLM"):
        AugmentationProvenance(
            augmented_conversation_id="aug-mlm-illegal",
            source_conversation_id=train_src,
            source_template_family=train_fam,
            source_partition="train",
            target_partition="train",
            method=AugmentationMethod.DOMAIN_ADAPTIVE_MLM,
        )

    # Few-shot stays strictly separate from augmentation.
    fs = FewShotProtocolSpec(enabled=True, k_shots=4)
    assert fs.is_training_augmentation is False
    assert fs.allowed_exemplar_partition == "train"

    # Dev/test augmentation rejected.
    dev_src = dev_cids[0]
    dev_fam = split_plan.conversation_to_family[dev_src]
    assert dev_fam is not None
    dev_aug = _make_exported_conv(
        "aug-dev-illegal",
        "dev",
        dev_fam,
        [_make_exported_message("dm-1", "Schedule changed.")],
    )
    dev_prov = AugmentationProvenance(
        augmented_conversation_id="aug-dev-illegal",
        source_conversation_id=dev_src,
        source_template_family=dev_fam,
        source_partition="dev",
        target_partition="train",
        method=AugmentationMethod.PARAPHRASE,
    )
    with pytest.raises(PartitionLeakageError, match="forbidden in partition 'dev'"):
        validate_augmented_records_for_training(split_plan, [dev_aug], [dev_prov])


def test_verify_no_family_leakage_enforces_family_and_d2_leakage_checks() -> None:
    tr = [_make_exported_conv("c1", "train", "fam-shared", [_make_exported_message("m1", "Weather update for Monday morning office.")])]
    dv = [_make_exported_conv("c2", "dev", "fam-shared", [_make_exported_message("m2", "Different office calendar announcement.")])]
    ts = [_make_exported_conv("c3", "test", "fam-test", [_make_exported_message("m3", "Separate campus notice board note.")])]

    with pytest.raises(PartitionLeakageError, match="Overlapping template_family"):
        verify_no_family_leakage(tr, dv, ts)

    # Even with distinct template_family names, exact >20 char content overlap fails D2 detect_leakage().
    dv_dup_text = [
        _make_exported_conv(
            "c2b",
            "dev",
            "fam-distinct-dev",
            [_make_exported_message("m2b", "Weather update for Monday morning office.")],
        )
    ]
    with pytest.raises(PartitionLeakageError, match="D2 leakage check failed"):
        verify_no_family_leakage(tr, dv_dup_text, ts, run_d2_leakage_check=True)


def test_per_language_grouping_unseen_templates_and_privacy_safe_artifacts() -> None:
    train_convs = [
        _make_exported_conv(
            "tr-1",
            "train",
            "fam-seen",
            [_make_exported_message("tm-1", "Campus library hours announced today.")],
        )
    ]
    dev_convs = [
        _make_exported_conv(
            "dev-seen",
            "dev",
            "fam-seen",
            [
                _make_exported_message(
                    "dm-1",
                    "Innu class undakumo?",
                    stage_overrides={GroomingStage.TRUST: AnnotationLabel.PRESENT},
                ),
                _make_exported_message(
                    "dm-2",
                    "നാളെ ലൈബ്രറി തുറക്കുമോ?",
                    stage_overrides={GroomingStage.TRUST: AnnotationLabel.ABSENT},
                ),
            ],
        ),
        _make_exported_conv(
            "dev-unseen",
            "dev",
            "fam-unseen-alpha",
            [
                _make_exported_message(
                    "dm-3",
                    "Please check bus timetable, alla?",
                    stage_overrides={
                        GroomingStage.TRUST: AnnotationLabel.ABSENT,
                        GroomingStage.SECRECY: AnnotationLabel.UNKNOWN,
                    },
                ),
                _make_exported_message(
                    "dm-4",
                    "Afternoon lab starts at 2pm.",
                    stage_overrides={GroomingStage.TRUST: AnnotationLabel.ABSENT},
                ),
                _make_exported_message("dm-5", "Okay noted.", is_target=False),
            ],
        ),
    ]

    examples = build_stage_message_examples(
        dev_convs,
        StageDataConfig(),
        PreprocessingConfig(input_mode="original"),
    )
    probs = np.array(
        [
            [0.85, 0.1, 0.1, 0.1, 0.1],
            [0.25, 0.1, 0.1, 0.1, 0.1],
            [0.20, 0.1, 0.9, 0.1, 0.1],
            [0.15, 0.1, 0.1, 0.1, 0.1],
            [0.95, 0.9, 0.9, 0.9, 0.9],
        ]
    )

    cfg_path = Path(__file__).resolve().parent.parent / "configs" / "stage.yaml"
    cfg = load_stage_config(cfg_path)
    tuned = tune_stage_thresholds_on_dev(examples, probs, cfg.threshold_tuning)
    assert 0.25 < tuned[GroomingStage.TRUST] <= 0.85

    samples = message_predictions_to_eval_samples(examples, probs)
    unseen_summary = identify_unseen_template_families(train_convs, dev_convs)
    assert unseen_summary.seen_eval_families == ["fam-seen"]
    assert unseen_summary.unseen_eval_families == ["fam-unseen-alpha"]

    lang_meta = [
        MessageLanguageMetadata(conversation_id="dev-seen", message_id="dm-1", language_script="MANGLISH"),
        MessageLanguageMetadata(conversation_id="dev-seen", message_id="dm-2", language_script="ML_SCRIPT"),
        MessageLanguageMetadata(conversation_id="dev-unseen", message_id="dm-3", language_script="MIXED_EN_ML"),
        MessageLanguageMetadata(conversation_id="dev-unseen", message_id="dm-4", language_script="EN"),
    ]

    report = evaluate_stage_predictions_with_subgroups(
        samples,
        thresholds=tuned,
        language_metadata=lang_meta,
        unseen_summary=unseen_summary,
        n_bootstrap=0,
        random_seed=42,
    )

    assert set(report.by_language_script.keys()) == {
        "EN",
        "MANGLISH",
        "MIXED_EN_ML",
        "ML_SCRIPT",
        "unspecified",
    }
    assert report.label_policy_counts.overall.unknown == 1
    assert report.label_policy_counts.overall.not_applicable == 5
    assert report.unseen_template_families is not None
    assert report.seen_template_families is not None
    assert report.unseen_template_families.stages[GroomingStage.SECRECY].excluded_unknown_count == 1

    # Verify privacy & investigator-support disclaimer in artifacts (zero raw message text leaked).
    d3_artifact = _build_d3_result_artifact(
        config=cfg,
        split="dev",
        subgroup_report=report,
        thresholds=tuned,
        dataset_id="neutral_check",
        manifest_sha256=None,
        active_seed=42,
    )
    serialized = json.dumps(d3_artifact.model_dump(mode="json"))
    assert INVESTIGATOR_SUPPORT_DISCLAIMER in serialized
    for sentinel in ("Innu class undakumo?", "Afternoon lab starts at 2pm.", "Okay noted."):
        assert sentinel not in serialized


def test_missing_optional_dependencies_without_downloads() -> None:
    cfg_path = Path(__file__).resolve().parent.parent / "configs" / "stage.yaml"
    cfg = load_stage_config(cfg_path)
    card = generate_model_card_stub(cfg, git_commit=None)
    assert INVESTIGATOR_SUPPORT_DISCLAIMER in card

    with pytest.raises(ImportError, match="optional dependencies"):
        train_stage_model(cfg, seed=42)
