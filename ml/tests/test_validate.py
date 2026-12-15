"""Focused tests for KAAVAL-AI D2 dataset validation."""

from datetime import datetime, timezone

import pytest

from ml.data.schemas import (
    AdjudicationRecord,
    AnnotationLabel,
    AnnotationSource,
    AnnotatorSubmission,
    ConversationRecord,
    GroomingStage,
    MessageRecord,
    MessageStageAnnotation,
    UnknownReason,
)
from ml.data.validate import (
    load_config,
    validate_config,
    validate_conversation,
    validate_root_integrity,
)


NOW = datetime.now(timezone.utc)


def make_conversation():
    return ConversationRecord(
        conversation_id="C1",
        target_actor_id="A",
        messages=[
            MessageRecord(
                message_id="M1",
                speaker_id="A",
                content="MSG_001",
            ),
            MessageRecord(
                message_id="M2",
                speaker_id="B",
                content="MSG_002",
            ),
            MessageRecord(
                message_id="SYS1",
                content="MSG_SYSTEM",
                is_system=True,
            ),
        ],
    )


def make_annotations(message_ids=("M1", "M2")):
    annotations = []

    for message_id in message_ids:
        for stage in GroomingStage:
            label = (
                AnnotationLabel.ABSENT
                if message_id == "M1"
                else AnnotationLabel.NOT_APPLICABLE
            )

            annotations.append(
                MessageStageAnnotation(
                    message_id=message_id,
                    stage=stage,
                    label=label,
                )
            )

    return annotations


def make_submission(annotator_id, annotations=None):
    return AnnotatorSubmission(
        conversation_id="C1",
        annotator_id=annotator_id,
        label_source=AnnotationSource.HUMAN_ANNOTATOR,
        guideline_version="1.0",
        annotated_at=NOW,
        annotations=annotations or make_annotations(),
    )


def make_adjudication(annotations, adjudicator_id="ADJ1"):
    return AdjudicationRecord(
        conversation_id="C1",
        adjudicator_id=adjudicator_id,
        guideline_version="1.0",
        adjudicated_at=NOW,
        annotations=annotations,
    )


def test_approved_config_passes():
    assert validate_config(load_config()) == []


def test_invalid_config_stages_rejected():
    config = load_config()
    config["approved_stages"] = ["trust", "isolation"]

    errors = validate_config(config)

    assert any("approved_stages" in error for error in errors)


def test_invalid_config_coverage_policy_rejected():
    config = load_config()
    config["annotation_policy"]["require_full_stage_coverage"] = False

    errors = validate_config(config)

    assert any("require_full_stage_coverage" in error for error in errors)


def test_missing_annotation_pairs_rejected():
    conversation = make_conversation()
    annotations = make_annotations()
    annotations.pop()

    submission = make_submission("ANN1", annotations)

    errors = validate_conversation(
        conversation,
        [submission],
        [],
        "train",
    )

    assert any("missing annotation pair" in error for error in errors)


def test_extra_annotation_pairs_rejected():
    conversation = make_conversation()
    annotations = make_annotations()

    annotations.append(
        MessageStageAnnotation(
            message_id="SYS1",
            stage=GroomingStage.TRUST,
            label=AnnotationLabel.NOT_APPLICABLE,
        )
    )

    submission = make_submission("ANN1", annotations)

    errors = validate_conversation(
        conversation,
        [submission],
        [],
        "train",
    )

    assert any("unsupported annotation pair" in error for error in errors)


def test_duplicate_annotator_identities_rejected():
    conversation = make_conversation()

    submissions = [
        make_submission("ANN1"),
        make_submission("ANN1"),
    ]

    errors = validate_conversation(
        conversation,
        submissions,
        [],
        "dev",
    )

    assert any("duplicate annotator identities" in error for error in errors)


def test_invalid_adjudication_unknown_reason_accepted():
    conversation = make_conversation()

    first = make_submission("ANN1")
    second_annotations = make_annotations()

    second_annotations[0] = MessageStageAnnotation(
        message_id="M1",
        stage=GroomingStage.TRUST,
        label=AnnotationLabel.PRESENT,
    )

    second = make_submission("ANN2", second_annotations)

    adjudication = make_adjudication([
        MessageStageAnnotation(
            message_id="M1",
            stage=GroomingStage.TRUST,
            label=AnnotationLabel.UNKNOWN,
            unknown_reason=UnknownReason.AMBIGUOUS_CONTEXT,
        )
    ])

    # A valid unknown reason is accepted structurally.
    errors = validate_conversation(
        conversation,
        [first, second],
        [adjudication],
        "dev",
    )

    assert not any("unknown label" in error for error in errors)


def test_adjudication_of_system_message_rejected():
    conversation = make_conversation()

    first = make_submission("ANN1")
    second = make_submission("ANN2")

    adjudication = make_adjudication([
        MessageStageAnnotation(
            message_id="SYS1",
            stage=GroomingStage.TRUST,
            label=AnnotationLabel.NOT_APPLICABLE,
        )
    ])

    errors = validate_conversation(
        conversation,
        [first, second],
        [adjudication],
        "dev",
    )

    assert any("system message" in error for error in errors)


def test_adjudication_of_non_disputed_pair_rejected():
    conversation = make_conversation()

    first = make_submission("ANN1")
    second = make_submission("ANN2")

    adjudication = make_adjudication([
        MessageStageAnnotation(
            message_id="M1",
            stage=GroomingStage.TRUST,
            label=AnnotationLabel.ABSENT,
        )
    ])

    errors = validate_conversation(
        conversation,
        [first, second],
        [adjudication],
        "dev",
    )

    assert any("non-disputed pair" in error for error in errors)


def test_adjudicator_cannot_be_original_annotator():
    conversation = make_conversation()

    first = make_submission("ANN1")
    second_annotations = make_annotations()
    second_annotations[0] = MessageStageAnnotation(
        message_id="M1",
        stage=GroomingStage.TRUST,
        label=AnnotationLabel.PRESENT,
    )
    second = make_submission("ANN2", second_annotations)

    adjudication = make_adjudication(
        [
            MessageStageAnnotation(
                message_id="M1",
                stage=GroomingStage.TRUST,
                label=AnnotationLabel.ABSENT,
            )
        ],
        adjudicator_id="ANN1",
    )

    errors = validate_conversation(
        conversation,
        [first, second],
        [adjudication],
        "dev",
    )

    assert any("also an original annotator" in error for error in errors)


def test_missing_root_rejected():
    root = ConversationRecord(
        conversation_id="CHILD",
        target_actor_id="A",
        root_conversation_id="MISSING",
        messages=[
            MessageRecord(
                message_id="M1",
                speaker_id="A",
                content="MSG_001",
            )
        ],
    )

    errors = validate_root_integrity([root])

    assert any("missing root conversation" in error for error in errors)


def test_self_referential_root_rejected():
    with pytest.raises(ValueError, match="cannot reference itself"):
        ConversationRecord(
            conversation_id="C1",
            target_actor_id="A",
            root_conversation_id="C1",
            messages=[
                MessageRecord(
                    message_id="M1",
                    speaker_id="A",
                    content="MSG_001",
                )
            ],
        )


def test_circular_root_chain_rejected():
    first = ConversationRecord(
        conversation_id="C1",
        target_actor_id="A",
        root_conversation_id="C2",
        messages=[
            MessageRecord(message_id="M1", speaker_id="A", content="MSG_001")
        ],
    )

    second = ConversationRecord(
        conversation_id="C2",
        target_actor_id="A",
        root_conversation_id="C1",
        messages=[
            MessageRecord(message_id="M2", speaker_id="A", content="MSG_002")
        ],
    )

    errors = validate_root_integrity([first, second])

    assert any("circular root reference" in error for error in errors)


def test_duplicate_message_ids_after_normalization_rejected():
    with pytest.raises(ValueError, match="Duplicate message IDs"):
        ConversationRecord(
            conversation_id="C1",
            target_actor_id="A",
            messages=[
                MessageRecord(
                    message_id=" M1 ",
                    speaker_id="A",
                    content="MSG_001",
                ),
                MessageRecord(
                    message_id="M1",
                    speaker_id="A",
                    content="MSG_002",
                ),
            ],
        )
def test_invalid_adjudication_unknown_reason_rejected():

    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        MessageStageAnnotation(
            message_id="M1",
            stage=GroomingStage.TRUST,
            label=AnnotationLabel.UNKNOWN,
            unknown_reason="invalid_reason",
        )


def test_adjudication_unknown_without_reason_rejected():
    from pydantic import ValidationError

    with pytest.raises(ValidationError):
        MessageStageAnnotation(
            message_id="M1",
            stage=GroomingStage.TRUST,
            label=AnnotationLabel.UNKNOWN,
        )


def test_missing_disputed_adjudication_rejected():
    conversation = make_conversation()
    first = make_submission("ANN1")

    second_annotations = make_annotations()
    second_annotations[0] = MessageStageAnnotation(
        message_id="M1",
        stage=GroomingStage.TRUST,
        label=AnnotationLabel.PRESENT,
    )
    second = make_submission("ANN2", second_annotations)

    errors = validate_conversation(
        conversation,
        [first, second],
        [],
        "dev",
    )

    assert any("lack adjudication" in error for error in errors)


def test_dataset_level_missing_root_rejected():
    from ml.data.validate import validate_dataset

    conversation = ConversationRecord(
        conversation_id="CHILD",
        target_actor_id="A",
        root_conversation_id="MISSING",
        messages=[
            MessageRecord(
                message_id="M1",
                speaker_id="A",
                content="MSG_001",
            )
        ],
    )

    errors = validate_dataset(
        conversations=[conversation],
        submissions=[],
        adjudications=[],
        split_assignments={"CHILD": "train"},
    )

    assert any("missing root conversation" in error for error in errors)


def test_duplicate_conversation_ids_rejected():
    from ml.data.validate import validate_dataset

    first = make_conversation()

    second = ConversationRecord(
        conversation_id="C1",
        target_actor_id="A",
        messages=[
            MessageRecord(
                message_id="M2",
                speaker_id="A",
                content="MSG_002",
            )
        ],
    )

    errors = validate_dataset(
        conversations=[first, second],
        submissions=[],
        adjudications=[],
        split_assignments={"C1": "train"},
    )

    assert any("Duplicate conversation IDs" in error for error in errors)

def test_incomplete_submission_does_not_create_adjudication_requirement():
    conversation = make_conversation()

    first = make_submission("ANN1")

    second_annotations = make_annotations()
    second_annotations[0] = MessageStageAnnotation(
        message_id="M1",
        stage=GroomingStage.TRUST,
        label=AnnotationLabel.PRESENT,
    )

    # Remove one annotation pair to make the second submission incomplete.
    second_annotations.pop()

    second = make_submission("ANN2", second_annotations)

    errors = validate_conversation(
        conversation,
        [first, second],
        [],
        "dev",
    )

    assert any("missing annotation pair" in error for error in errors)
    assert not any("lack adjudication" in error for error in errors)


def test_invalid_submission_does_not_create_adjudication_requirement():
    conversation = make_conversation()

    first = make_submission("ANN1")

    second_annotations = make_annotations()
    second_annotations[0] = MessageStageAnnotation(
        message_id="M1",
        stage=GroomingStage.TRUST,
        label=AnnotationLabel.NOT_APPLICABLE,
    )
    second = make_submission("ANN2", second_annotations)

    errors = validate_conversation(
        conversation,
        [first, second],
        [],
        "dev",
    )

    assert any("target actor message" in error for error in errors)
    assert not any("lack adjudication" in error for error in errors)


def test_dataset_rejects_template_family_split_leakage():
    from ml.data.validate import validate_dataset

    def item(cid, family=None, root=None):
        return ConversationRecord(
            conversation_id=cid,
            target_actor_id="A",
            template_family=family,
            root_conversation_id=root,
            messages=[
                MessageRecord(
                    message_id=f"MSG_{cid}",
                    speaker_id="A",
                    content="MSG_PLACEHOLDER",
                )
            ],
        )

    conversations = [
        item("C1", family="FAMILY_A"),
        item("C2", family="FAMILY_A"),
        item("C3", family="FAMILY_B"),
    ]

    errors = validate_dataset(
        conversations=conversations,
        submissions=[],
        adjudications=[],
        split_assignments={
            "C1": "train",
            "C2": "dev",
            "C3": "test",
        },
    )

    assert any("split leakage" in error.lower() for error in errors)


def test_dataset_rejects_root_child_split_leakage():
    from ml.data.validate import validate_dataset

    def item(cid, root=None):
        return ConversationRecord(
            conversation_id=cid,
            target_actor_id="A",
            root_conversation_id=root,
            messages=[
                MessageRecord(
                    message_id=f"MSG_{cid}",
                    speaker_id="A",
                    content="MSG_PLACEHOLDER",
                )
            ],
        )

    conversations = [
        item("ROOT"),
        item("CHILD", root="ROOT"),
        item("OTHER"),
    ]

    errors = validate_dataset(
        conversations=conversations,
        submissions=[],
        adjudications=[],
        split_assignments={
            "ROOT": "train",
            "CHILD": "test",
            "OTHER": "dev",
        },
    )

    assert any("split leakage" in error.lower() for error in errors)


def test_wrong_conversation_adjudication_does_not_resolve_dispute():
    conversation = make_conversation()
    first = make_submission("ANN1")

    second_annotations = make_annotations()
    second_annotations[0] = MessageStageAnnotation(
        message_id="M1",
        stage=GroomingStage.TRUST,
        label=AnnotationLabel.PRESENT,
    )
    second = make_submission("ANN2", second_annotations)

    wrong_adjudication = AdjudicationRecord(
        conversation_id="C_OTHER",
        adjudicator_id="ADJ1",
        guideline_version="1.0",
        adjudicated_at=NOW,
        annotations=[
            MessageStageAnnotation(
                message_id="M1",
                stage=GroomingStage.TRUST,
                label=AnnotationLabel.ABSENT,
            )
        ],
    )

    errors = validate_conversation(
        conversation,
        [first, second],
        [wrong_adjudication],
        "dev",
    )

    assert any("adjudication belongs to" in error for error in errors)
    assert any("lack adjudication" in error for error in errors)


def test_foreign_submission_does_not_satisfy_annotator_minimum():
    conversation = make_conversation()
    valid_submission = make_submission("ANN1")

    foreign_submission = make_submission("ANN2").model_copy(
        update={"conversation_id": "C2"}
    )

    errors = validate_conversation(
        conversation,
        [valid_submission, foreign_submission],
        [],
        "dev",
    )

    assert any("submission belongs to C2" in error for error in errors)
    assert any("requires at least 2 distinct annotator" in error for error in errors)


def test_invalid_split_name_is_rejected():
    conversation = make_conversation()
    submission = make_submission("ANN1")

    errors = validate_conversation(
        conversation,
        [submission],
        [],
        "validation",
    )

    assert any("invalid split 'validation'" in error for error in errors)


def test_validate_conversation_rejects_mismatched_dataset_text_sha256():
    bad_msg = MessageRecord.model_construct(
        message_id="M1",
        speaker_id="A",
        content="MSG_001",
        is_system=False,
        original_evidence_sha256="b" * 64,
        dataset_text_sha256="0" * 64,
    )
    conversation = ConversationRecord.model_construct(
        conversation_id="C1",
        target_actor_id="A",
        messages=[
            bad_msg,
            MessageRecord(
                message_id="M2",
                speaker_id="B",
                content="MSG_002",
            ),
        ],
    )
    submission = make_submission("ANN1")

    errors = validate_conversation(
        conversation,
        [submission],
        [],
        "train",
    )

    assert any("dataset_text_sha256" in error for error in errors)


def test_differing_unknown_reasons_require_adjudication():
    conversation = make_conversation()

    first_annotations = make_annotations()
    first_annotations[0] = MessageStageAnnotation(
        message_id="M1",
        stage=GroomingStage.TRUST,
        label=AnnotationLabel.UNKNOWN,
        unknown_reason=UnknownReason.AMBIGUOUS_CONTEXT,
    )
    first = make_submission("ANN1", first_annotations)

    second_annotations = make_annotations()
    second_annotations[0] = MessageStageAnnotation(
        message_id="M1",
        stage=GroomingStage.TRUST,
        label=AnnotationLabel.UNKNOWN,
        unknown_reason=UnknownReason.INSUFFICIENT_HISTORY,
    )
    second = make_submission("ANN2", second_annotations)

    errors_without_adj = validate_conversation(
        conversation,
        [first, second],
        [],
        "dev",
    )
    assert any("lack adjudication" in error for error in errors_without_adj)

    adjudication = make_adjudication([
        MessageStageAnnotation(
            message_id="M1",
            stage=GroomingStage.TRUST,
            label=AnnotationLabel.ABSENT,
        )
    ])
    errors_with_adj = validate_conversation(
        conversation,
        [first, second],
        [adjudication],
        "dev",
    )
    assert errors_with_adj == []


def test_matching_unknown_reasons_do_not_require_adjudication():
    conversation = make_conversation()

    first_annotations = make_annotations()
    first_annotations[0] = MessageStageAnnotation(
        message_id="M1",
        stage=GroomingStage.TRUST,
        label=AnnotationLabel.UNKNOWN,
        unknown_reason=UnknownReason.AMBIGUOUS_CONTEXT,
    )
    first = make_submission("ANN1", first_annotations)

    second_annotations = make_annotations()
    second_annotations[0] = MessageStageAnnotation(
        message_id="M1",
        stage=GroomingStage.TRUST,
        label=AnnotationLabel.UNKNOWN,
        unknown_reason=UnknownReason.AMBIGUOUS_CONTEXT,
    )
    second = make_submission("ANN2", second_annotations)

    assert (
        validate_conversation(conversation, [first, second], [], "dev") == []
    )


def test_invalid_session2_config_sections_rejected():
    config = load_config()
    config["leakage"]["near_duplicate_jaccard_threshold"] = 0.5
    config["kappa"]["min_samples"] = 2
    config["export"]["allow_real_evidence_export"] = True

    errors = validate_config(config)

    assert any("leakage.near_duplicate_jaccard_threshold" in e for e in errors)
    assert any("kappa.min_samples" in e for e in errors)
    assert any("export.allow_real_evidence_export" in e for e in errors)


def test_config_rejects_unknown_keys_missing_keys_and_bool_int_confusion():
    cfg_unknown = load_config()
    cfg_unknown["unexpected_top"] = True
    cfg_unknown["export"]["unexpected_nested"] = "bad"
    errs_unknown = validate_config(cfg_unknown)
    assert any("config has unexpected key(s)" in e for e in errs_unknown)
    assert any("export has unexpected key(s)" in e for e in errs_unknown)

    cfg_missing = load_config()
    del cfg_missing["kappa"]["min_samples"]
    errs_missing = validate_config(cfg_missing)
    assert any("kappa missing required key(s)" in e for e in errs_missing)

    cfg_bool_confusion = load_config()
    cfg_bool_confusion["annotation_policy"]["minimum_annotators"]["train"] = True
    cfg_bool_confusion["leakage"]["strict_original_evidence_isolation"] = 1
    errs_types = validate_config(cfg_bool_confusion)
    assert any("minimum_annotators.train" in e for e in errs_types)
    assert any("strict_original_evidence_isolation" in e for e in errs_types)


def test_config_allows_strict_original_evidence_isolation_override():
    cfg = load_config()
    assert cfg["leakage"]["strict_original_evidence_isolation"] is False
    cfg["leakage"]["strict_original_evidence_isolation"] = True
    assert validate_config(cfg) == []
