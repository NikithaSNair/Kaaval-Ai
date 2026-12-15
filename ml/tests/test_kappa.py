"""Focused tests for KAAVAL-AI D2 inter-annotator agreement metrics."""

from datetime import datetime, timezone
import math

import pytest

from ml.data.kappa import (
    AgreementStatus,
    RESOLVED_BINARY_LABELS,
    THREE_CLASS_LABELS,
    compute_cohens_kappa,
    compute_krippendorff_nominal_alpha,
    compute_stage_agreement,
)
from ml.data.schemas import (
    AdjudicationRecord,
    AnnotationLabel,
    AnnotationSource,
    AnnotatorSubmission,
    ConversationRecord,
    ExpertReviewRecord,
    GroomingStage,
    MessageRecord,
    MessageStageAnnotation,
    ReviewOutcome,
    UnknownReason,
)


NOW = datetime.now(timezone.utc)


def _msg(mid: str, content: str, *, speaker_id: str | None = "ACTOR_A", is_system: bool = False):
    return MessageRecord(
        message_id=mid,
        speaker_id=None if is_system else speaker_id,
        content=content,
        is_system=is_system,
    )


def _build_submission(
    conv: ConversationRecord,
    annotator_id: str,
    trust_labels: dict[str, tuple[AnnotationLabel, UnknownReason | None]],
) -> AnnotatorSubmission:
    annotations: list[MessageStageAnnotation] = []
    for msg in conv.messages:
        if msg.is_system:
            continue
        is_target = msg.speaker_id == conv.target_actor_id
        for stage in GroomingStage:
            if not is_target:
                annotations.append(
                    MessageStageAnnotation(
                        message_id=msg.message_id,
                        stage=stage,
                        label=AnnotationLabel.NOT_APPLICABLE,
                    )
                )
            elif stage == GroomingStage.TRUST:
                lbl, reason = trust_labels[msg.message_id]
                annotations.append(
                    MessageStageAnnotation(
                        message_id=msg.message_id,
                        stage=stage,
                        label=lbl,
                        unknown_reason=reason,
                    )
                )
            else:
                annotations.append(
                    MessageStageAnnotation(
                        message_id=msg.message_id,
                        stage=stage,
                        label=AnnotationLabel.ABSENT,
                    )
                )

    return AnnotatorSubmission(
        conversation_id=conv.conversation_id,
        annotator_id=annotator_id,
        label_source=AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR,
        guideline_version="1.0",
        annotated_at=NOW,
        annotations=annotations,
    )


def test_cohens_kappa_exact_numerical_values() -> None:
    # 12 overlapping ratings:
    # A=present, B=present: 5
    # A=absent, B=absent: 4
    # A=present, B=absent: 1
    # A=absent, B=present: 2
    ratings_a = ["present"] * 6 + ["absent"] * 6
    ratings_b = ["present"] * 5 + ["absent"] * 1 + ["present"] * 2 + ["absent"] * 4

    # p_o = 9/12 = 0.75
    # row marginals: present=6/12, absent=6/12
    # col marginals: present=7/12, absent=5/12
    # p_e = 0.5*(7/12) + 0.5*(5/12) = 0.5
    # kappa = (0.75 - 0.5) / (1 - 0.5) = 0.5
    kappa, p_o, p_e, matrix, status = compute_cohens_kappa(
        ratings_a,
        ratings_b,
        RESOLVED_BINARY_LABELS,
        min_samples=10,
    )

    assert status == AgreementStatus.COMPUTED
    assert math.isclose(p_o, 0.75, rel_tol=1e-12)
    assert math.isclose(p_e, 0.5, rel_tol=1e-12)
    assert math.isclose(kappa, 0.5, rel_tol=1e-12)
    assert matrix == [[5, 1], [2, 4]]


def test_krippendorff_nominal_alpha_standard_pooled_missingness_exact() -> None:
    # 10 units rated by 2 or 3 annotators with missing values:
    # 4 units: [present, present, present]  (m=3)
    # 4 units: [absent, absent]             (m=2)
    # 1 unit : [present, present, absent]   (m=3)
    # 1 unit : [absent, unknown]            (m=2)
    # Standard pooled derivation:
    # N = 25; n_present = 14, n_absent = 10, n_unknown = 1
    # D_o = 4 / 25 = 0.16
    # D_e = 1 - (14*13 + 10*9 + 1*0) / (25*24) = 1 - 272/600 = 328/600
    # alpha = 1 - (0.16 / (328/600)) = 29 / 41
    units = (
        [["present", "present", "present"]] * 4
        + [["absent", "absent"]] * 4
        + [["present", "present", "absent"]]
        + [["absent", "unknown"]]
    )

    alpha, p_o, p_e, status = compute_krippendorff_nominal_alpha(
        units,
        THREE_CLASS_LABELS,
        min_samples=10,
    )

    assert status == AgreementStatus.COMPUTED
    assert math.isclose(p_o, 1.0 - 0.16, rel_tol=1e-12)
    assert math.isclose(p_e, 272 / 600, rel_tol=1e-12)
    assert math.isclose(alpha, 29 / 41, rel_tol=1e-12)
    # Explicitly distinct from naive unweighted per-unit average (1 - (1/3 + 1)/10 = 13/15 -> alpha diff).
    naive_unweighted_do = (1.0 / 3.0 + 1.0) / 10.0
    assert not math.isclose(1.0 - p_o, naive_unweighted_do, rel_tol=1e-6)


def test_three_class_vs_resolved_binary_excludes_unknowns_and_reports_count() -> None:
    # 12 target messages + 1 non-target + 1 system message in dev conversation.
    # For TRUST stage:
    # - M1..M10: both agree present/absent (10 resolved units!)
    # - M11: ANN1=unknown, ANN2=present (disagreement via unknown)
    # - M12: ANN1=unknown, ANN2=unknown (agreement on unknown!)
    messages = [
        _msg(f"M{i}", f"MSG_{i}", speaker_id="ACTOR_A") for i in range(1, 13)
    ] + [
        _msg("M_NT", "MSG_NON_TARGET", speaker_id="ACTOR_B"),
        _msg("SYS_1", "MSG_SYS", is_system=True),
    ]
    conv = ConversationRecord(
        conversation_id="C_DEV",
        target_actor_id="ACTOR_A",
        messages=messages,
    )

    ann1_map = {}
    ann2_map = {}
    for i in range(1, 11):
        lbl = AnnotationLabel.PRESENT if i <= 5 else AnnotationLabel.ABSENT
        ann1_map[f"M{i}"] = (lbl, None)
        ann2_map[f"M{i}"] = (lbl, None)
    ann1_map["M11"] = (AnnotationLabel.UNKNOWN, UnknownReason.AMBIGUOUS_CONTEXT)
    ann2_map["M11"] = (AnnotationLabel.PRESENT, None)
    ann1_map["M12"] = (AnnotationLabel.UNKNOWN, UnknownReason.INSUFFICIENT_HISTORY)
    ann2_map["M12"] = (AnnotationLabel.UNKNOWN, UnknownReason.INSUFFICIENT_HISTORY)

    sub1 = _build_submission(conv, "ANN1", ann1_map)
    sub2 = _build_submission(conv, "ANN2", ann2_map)

    report = compute_stage_agreement(
        [conv],
        [sub1, sub2],
        {"C_DEV": "dev"},
    )

    three_class = next(
        s
        for s in report.stages
        if s.split == "dev" and s.stage == GroomingStage.TRUST and s.view == "three_class"
    )
    resolved = next(
        s
        for s in report.stages
        if s.split == "dev" and s.stage == GroomingStage.TRUST and s.view == "resolved_binary"
    )

    # M1..M12 included (12 units), non-target M_NT and SYS_1 excluded!
    assert three_class.unit_count == 12
    assert three_class.excluded_unknown_count == 0
    assert three_class.krippendorff_status == AgreementStatus.COMPUTED
    assert three_class.pairwise_kappa[0].sample_count == 12
    assert three_class.pairwise_kappa[0].excluded_unknown_count == 0
    # 11 agreements (5 present + 5 absent + 1 unknown) out of 12 -> p_o = 11/12
    assert math.isclose(three_class.pairwise_kappa[0].observed_agreement, 11 / 12, rel_tol=1e-12)

    # Resolved binary excludes M11 and M12 -> 10 resolved units, perfect agreement.
    assert resolved.unit_count == 10
    assert resolved.excluded_unknown_count == 2
    assert resolved.krippendorff_status == AgreementStatus.COMPUTED
    assert resolved.pairwise_kappa[0].sample_count == 10
    assert resolved.pairwise_kappa[0].excluded_unknown_count == 2
    assert math.isclose(resolved.pairwise_kappa[0].cohens_kappa, 1.0, rel_tol=1e-12)
    assert math.isclose(resolved.krippendorff_alpha, 1.0, rel_tol=1e-12)


def test_adjudications_and_expert_reviews_excluded_from_agreement() -> None:
    # Only 1 independent annotator in train even if adjudications/expert reviews exist.
    messages = [_msg(f"M{i}", f"MSG_{i}", speaker_id="ACTOR_A") for i in range(1, 13)]
    conv = ConversationRecord(
        conversation_id="C_TRAIN",
        target_actor_id="ACTOR_A",
        messages=messages,
    )
    labels = {f"M{i}": (AnnotationLabel.PRESENT, None) for i in range(1, 13)}
    sub1 = _build_submission(conv, "ANN1", labels)
    # Even if caller holds adjudications / expert reviews, compute_stage_agreement never accepts or uses them as independent raters.
    _adj = AdjudicationRecord(
        conversation_id="C_TRAIN",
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
    _rev = ExpertReviewRecord(
        conversation_id="C_TRAIN",
        reviewer_id="EXP1",
        reviewed_at=NOW,
        guideline_version="1.0",
        outcome=ReviewOutcome.ACCEPTED,
    )

    report = compute_stage_agreement([conv], [sub1], {"C_TRAIN": "train"})
    summary = next(
        s for s in report.stages if s.split == "train" and s.stage == GroomingStage.TRUST
    )
    assert summary.unit_count == 12
    assert summary.pairable_unit_count == 0
    assert summary.krippendorff_alpha is None
    assert summary.krippendorff_status == AgreementStatus.NOT_APPLICABLE_SINGLE_ANNOTATOR
    assert summary.pairwise_kappa == []


def test_insufficient_samples_distinguished_from_degenerate_zero_variance() -> None:
    # Case 1: 9 overlapping units (all absent) -> insufficient_samples (< 10)
    msgs_9 = [_msg(f"M{i}", f"MSG_{i}") for i in range(1, 10)]
    conv_9 = ConversationRecord(conversation_id="C9", target_actor_id="ACTOR_A", messages=msgs_9)
    lbls_9 = {f"M{i}": (AnnotationLabel.ABSENT, None) for i in range(1, 10)}
    report_9 = compute_stage_agreement(
        [conv_9],
        [_build_submission(conv_9, "ANN1", lbls_9), _build_submission(conv_9, "ANN2", lbls_9)],
        {"C9": "dev"},
    )
    s9 = next(s for s in report_9.stages if s.split == "dev" and s.stage == GroomingStage.TRUST and s.view == "three_class")
    assert s9.krippendorff_status == AgreementStatus.INSUFFICIENT_SAMPLES
    assert s9.krippendorff_alpha is None
    assert s9.pairwise_kappa[0].status == AgreementStatus.INSUFFICIENT_SAMPLES
    assert s9.pairwise_kappa[0].cohens_kappa is None

    # Case 2: 10 overlapping units (all absent -> p_e == 1.0, D_e == 0.0) -> degenerate_zero_variance
    msgs_10 = [_msg(f"M{i}", f"MSG_{i}") for i in range(1, 11)]
    conv_10 = ConversationRecord(conversation_id="C10", target_actor_id="ACTOR_A", messages=msgs_10)
    lbls_10 = {f"M{i}": (AnnotationLabel.ABSENT, None) for i in range(1, 11)}
    report_10 = compute_stage_agreement(
        [conv_10],
        [_build_submission(conv_10, "ANN1", lbls_10), _build_submission(conv_10, "ANN2", lbls_10)],
        {"C10": "dev"},
    )
    s10 = next(s for s in report_10.stages if s.split == "dev" and s.stage == GroomingStage.TRUST and s.view == "three_class")
    assert s10.krippendorff_status == AgreementStatus.DEGENERATE_ZERO_VARIANCE
    assert s10.krippendorff_alpha is None
    assert s10.pairwise_kappa[0].status == AgreementStatus.DEGENERATE_ZERO_VARIANCE
    assert s10.pairwise_kappa[0].cohens_kappa is None


def test_duplicate_annotator_on_conversation_raises() -> None:
    conv = ConversationRecord(
        conversation_id="C1",
        target_actor_id="ACTOR_A",
        messages=[_msg("M1", "MSG_1")],
    )
    sub1 = _build_submission(conv, "ANN1", {"M1": (AnnotationLabel.ABSENT, None)})
    sub2 = _build_submission(conv, "ANN1", {"M1": (AnnotationLabel.PRESENT, None)})

    with pytest.raises(ValueError, match="Duplicate annotator"):
        compute_stage_agreement([conv], [sub1, sub2], {"C1": "dev"})


def test_three_annotator_partial_overlap_across_conversations_uses_pooled_krippendorff() -> None:
    # Conversation 1 in dev has ANN1 + ANN2; Conversation 2 in dev has ANN1 + ANN2 + ANN3.
    # Total = 10 target units -> tests multi-annotator missingness across split!
    msgs_a = [_msg(f"MA{i}", f"MSG_A_{i}") for i in range(1, 6)]
    msgs_b = [_msg(f"MB{i}", f"MSG_B_{i}") for i in range(1, 6)]
    conv_a = ConversationRecord(conversation_id="CA", target_actor_id="ACTOR_A", messages=msgs_a)
    conv_b = ConversationRecord(conversation_id="CB", target_actor_id="ACTOR_A", messages=msgs_b)

    lbl_a1 = {f"MA{i}": (AnnotationLabel.PRESENT if i <= 3 else AnnotationLabel.ABSENT, None) for i in range(1, 6)}
    lbl_a2 = {f"MA{i}": (AnnotationLabel.PRESENT if i <= 3 else AnnotationLabel.ABSENT, None) for i in range(1, 6)}
    lbl_b = {f"MB{i}": (AnnotationLabel.ABSENT if i <= 4 else AnnotationLabel.PRESENT, None) for i in range(1, 6)}
    lbl_b3 = dict(lbl_b)
    lbl_b3["MB1"] = (AnnotationLabel.PRESENT, None)

    subs = [
        _build_submission(conv_a, "ANN1", lbl_a1),
        _build_submission(conv_a, "ANN2", lbl_a2),
        _build_submission(conv_b, "ANN1", lbl_b),
        _build_submission(conv_b, "ANN2", lbl_b),
        _build_submission(conv_b, "ANN3", lbl_b3),
    ]

    report = compute_stage_agreement(
        [conv_a, conv_b],
        subs,
        {"CA": "dev", "CB": "dev"},
    )
    summary = next(
        s for s in report.stages if s.split == "dev" and s.stage == GroomingStage.TRUST and s.view == "three_class"
    )
    assert summary.unit_count == 10
    assert summary.pairable_unit_count == 10
    assert summary.krippendorff_status == AgreementStatus.COMPUTED
    assert summary.krippendorff_alpha is not None and 0.0 < summary.krippendorff_alpha < 1.0
    assert len(summary.pairwise_kappa) == 3  # (ANN1,ANN2), (ANN1,ANN3), (ANN2,ANN3)


def test_standalone_agreement_rejects_foreign_and_malformed_annotations() -> None:
    conv = ConversationRecord(
        conversation_id="C1",
        target_actor_id="ACTOR_A",
        messages=[_msg("M1", "MSG_1")],
    )

    foreign_sub = _build_submission(conv, "ANN1", {"M1": (AnnotationLabel.ABSENT, None)}).model_copy(
        update={"conversation_id": "OTHER"}
    )
    with pytest.raises(ValueError, match="Foreign submission"):
        compute_stage_agreement([conv], [foreign_sub], {"C1": "train"})

    target_na_sub = _build_submission(
        conv, "ANN1", {"M1": (AnnotationLabel.NOT_APPLICABLE, None)}
    )
    with pytest.raises(ValueError, match="cannot use not_applicable"):
        compute_stage_agreement([conv], [target_na_sub], {"C1": "train"})

    bad_msg_sub = AnnotatorSubmission(
        conversation_id="C1",
        annotator_id="ANN1",
        label_source=AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR,
        guideline_version="1.0",
        annotated_at=NOW,
        annotations=[
            MessageStageAnnotation(
                message_id="MISSING_MSG",
                stage=GroomingStage.TRUST,
                label=AnnotationLabel.ABSENT,
            )
        ],
    )
    with pytest.raises(ValueError, match="unknown message_id"):
        compute_stage_agreement([conv], [bad_msg_sub], {"C1": "train"})


def test_standalone_agreement_enforces_exact_pair_coverage() -> None:
    conv = ConversationRecord(
        conversation_id="C_COV",
        target_actor_id="ACTOR_A",
        messages=[
            _msg("M1", "MSG_1", speaker_id="ACTOR_A"),
            _msg("M2", "MSG_2", speaker_id="ACTOR_A"),
            _msg("SYS1", "MSG_SYS", is_system=True),
        ],
    )
    valid_labels = {
        "M1": (AnnotationLabel.PRESENT, None),
        "M2": (AnnotationLabel.ABSENT, None),
    }

    # 1. One missing stage annotation on M2
    sub_missing_stage = _build_submission(conv, "ANN1", valid_labels)
    sub_missing_stage = sub_missing_stage.model_copy(
        update={"annotations": sub_missing_stage.annotations[:-1]}
    )
    with pytest.raises(ValueError, match="incomplete annotation coverage"):
        compute_stage_agreement([conv], [sub_missing_stage], {"C_COV": "train"})

    # 2. One completely missing message (only M1 annotated; M2 omitted)
    sub_missing_msg = _build_submission(conv, "ANN1", valid_labels)
    sub_missing_msg = sub_missing_msg.model_copy(
        update={
            "annotations": [
                a for a in sub_missing_msg.annotations if a.message_id == "M1"
            ]
        }
    )
    with pytest.raises(ValueError, match="incomplete annotation coverage"):
        compute_stage_agreement([conv], [sub_missing_msg], {"C_COV": "train"})

    # 3. Duplicate annotation pair (even if constructed via model_construct)
    full_anns = _build_submission(conv, "ANN1", valid_labels).annotations
    dup_anns = list(full_anns[:-1]) + [full_anns[0]]
    sub_dup = AnnotatorSubmission.model_construct(
        conversation_id="C_COV",
        annotator_id="ANN1",
        label_source=AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR,
        guideline_version="1.0",
        annotated_at=NOW,
        annotations=dup_anns,
    )
    with pytest.raises(ValueError, match="duplicate annotation pair"):
        compute_stage_agreement([conv], [sub_dup], {"C_COV": "train"})

    # 4. Extra system message annotation pair
    extra_anns = list(full_anns) + [
        MessageStageAnnotation(
            message_id="SYS1",
            stage=GroomingStage.TRUST,
            label=AnnotationLabel.NOT_APPLICABLE,
        )
    ]
    sub_extra = AnnotatorSubmission(
        conversation_id="C_COV",
        annotator_id="ANN1",
        label_source=AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR,
        guideline_version="1.0",
        annotated_at=NOW,
        annotations=extra_anns,
    )
    with pytest.raises(ValueError, match="system message"):
        compute_stage_agreement([conv], [sub_extra], {"C_COV": "train"})

    # 5. Valid complete submissions still produce expected agreement
    sub1 = _build_submission(conv, "ANN1", valid_labels)
    sub2 = _build_submission(conv, "ANN2", valid_labels)
    report = compute_stage_agreement([conv], [sub1, sub2], {"C_COV": "dev"})
    trust_three = next(
        s
        for s in report.stages
        if s.split == "dev" and s.stage == GroomingStage.TRUST and s.view == "three_class"
    )
    assert trust_three.unit_count == 2
    assert trust_three.pairable_unit_count == 2
    assert math.isclose(trust_three.observed_agreement, 1.0, rel_tol=1e-12)
