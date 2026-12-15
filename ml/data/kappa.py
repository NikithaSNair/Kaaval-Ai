"""Inter-annotator agreement metrics for KAAVAL-AI D2 datasets."""

from __future__ import annotations

from collections import Counter, defaultdict
from enum import Enum
from itertools import combinations
from typing import Any, Literal, Mapping, Optional, Sequence

from .schemas import (
    AnnotationLabel,
    AnnotatorSubmission,
    ConversationRecord,
    GroomingStage,
    StrictModel,
)
from .split import PARTITIONS
from .validate import load_config


THREE_CLASS_LABELS = (
    AnnotationLabel.PRESENT.value,
    AnnotationLabel.ABSENT.value,
    AnnotationLabel.UNKNOWN.value,
)
RESOLVED_BINARY_LABELS = (
    AnnotationLabel.PRESENT.value,
    AnnotationLabel.ABSENT.value,
)


class AgreementStatus(str, Enum):
    COMPUTED = "computed"
    INSUFFICIENT_SAMPLES = "insufficient_samples"
    DEGENERATE_ZERO_VARIANCE = "degenerate_zero_variance"
    NOT_APPLICABLE_SINGLE_ANNOTATOR = "not_applicable_single_annotator"


class PairwiseKappaResult(StrictModel):
    annotator_a: str
    annotator_b: str
    sample_count: int
    excluded_unknown_count: int
    observed_agreement: Optional[float] = None
    expected_agreement: Optional[float] = None
    cohens_kappa: Optional[float] = None
    status: AgreementStatus
    labels: list[str]
    confusion_matrix: list[list[int]]


class StageAgreementSummary(StrictModel):
    split: str
    stage: GroomingStage
    view: Literal["three_class", "resolved_binary"]
    unit_count: int
    pairable_unit_count: int
    excluded_unknown_count: int
    pairwise_kappa: list[PairwiseKappaResult]
    krippendorff_alpha: Optional[float] = None
    krippendorff_status: AgreementStatus
    observed_agreement: Optional[float] = None
    expected_agreement: Optional[float] = None
    confusion_matrix: dict[str, dict[str, int]]


class AgreementReport(StrictModel):
    min_samples: int
    advisory_only: bool
    stages: list[StageAgreementSummary]


def compute_cohens_kappa(
    ratings_a: Sequence[str],
    ratings_b: Sequence[str],
    labels: Sequence[str],
    *,
    min_samples: int = 10,
) -> tuple[Optional[float], Optional[float], Optional[float], list[list[int]], AgreementStatus]:
    """
    Compute pairwise Cohen's kappa and confusion matrix for aligned ratings.

    Returns (cohens_kappa, observed_agreement, expected_agreement, confusion_matrix, status).
    When sample count < min_samples -> status is INSUFFICIENT_SAMPLES and cohens_kappa is None.
    When sample count >= min_samples and 1 - p_e == 0 -> DEGENERATE_ZERO_VARIANCE and cohens_kappa is None.
    """
    if len(ratings_a) != len(ratings_b):
        raise ValueError("ratings_a and ratings_b must have equal length")

    label_list = list(labels)
    index_of = {label: idx for idx, label in enumerate(label_list)}
    size = len(label_list)
    matrix = [[0 for _ in range(size)] for _ in range(size)]

    n = len(ratings_a)
    if n == 0:
        return None, None, None, matrix, AgreementStatus.NOT_APPLICABLE_SINGLE_ANNOTATOR

    row_sums = [0] * size
    col_sums = [0] * size
    agree = 0

    for a_val, b_val in zip(ratings_a, ratings_b):
        if a_val not in index_of or b_val not in index_of:
            raise ValueError(f"Rating outside allowed labels {label_list!r}")
        i = index_of[a_val]
        j = index_of[b_val]
        matrix[i][j] += 1
        row_sums[i] += 1
        col_sums[j] += 1
        if i == j:
            agree += 1

    p_o = agree / n
    p_e = sum((row_sums[k] / n) * (col_sums[k] / n) for k in range(size))

    if n < min_samples:
        return None, p_o, p_e, matrix, AgreementStatus.INSUFFICIENT_SAMPLES

    denom = 1.0 - p_e
    if abs(denom) <= 1e-15:
        return None, p_o, p_e, matrix, AgreementStatus.DEGENERATE_ZERO_VARIANCE

    kappa = (p_o - p_e) / denom
    return kappa, p_o, p_e, matrix, AgreementStatus.COMPUTED


def compute_krippendorff_nominal_alpha(
    unit_ratings: Sequence[Sequence[str]],
    labels: Sequence[str],
    *,
    min_samples: int = 10,
) -> tuple[Optional[float], Optional[float], Optional[float], AgreementStatus]:
    """
    Compute standard nominal Krippendorff's alpha using pooled coincidence counts
    across all pairable units (m_u >= 2), properly handling missing ratings.

    Returns (alpha, observed_agreement, expected_agreement, status).
    Observed disagreement:
      D_o = (1 / N) * sum_{u: m_u >= 2} ((m_u^2 - sum_c n_{u,c}^2) / (m_u - 1))
    Expected disagreement:
      D_e = 1 - sum_c (n_c * (n_c - 1)) / (N * (N - 1))
    where N = sum_{u: m_u >= 2} m_u and n_c is the marginal value count in pairable units.
    """
    label_set = set(labels)
    pairable_units: list[list[str]] = []

    for ratings in unit_ratings:
        if len(ratings) >= 2:
            for r in ratings:
                if r not in label_set:
                    raise ValueError(f"Rating {r!r} outside allowed labels {list(labels)!r}")
            pairable_units.append(list(ratings))

    pairable_count = len(pairable_units)
    if pairable_count == 0:
        return None, None, None, AgreementStatus.NOT_APPLICABLE_SINGLE_ANNOTATOR

    total_values_n = 0
    marginal_counts: Counter[str] = Counter()
    pooled_disagree_coincidences = 0.0

    for unit in pairable_units:
        m_u = len(unit)
        total_values_n += m_u
        counts = Counter(unit)
        marginal_counts.update(counts)
        sum_sq = sum(c * c for c in counts.values())
        pooled_disagree_coincidences += ((m_u * m_u) - sum_sq) / (m_u - 1)

    d_o = pooled_disagree_coincidences / total_values_n
    same_marginals = sum(n_c * (n_c - 1) for n_c in marginal_counts.values())
    d_e = 1.0 - (same_marginals / (total_values_n * (total_values_n - 1)))

    p_o = 1.0 - d_o
    p_e = 1.0 - d_e

    if pairable_count < min_samples:
        return None, p_o, p_e, AgreementStatus.INSUFFICIENT_SAMPLES

    if abs(d_e) <= 1e-15:
        return None, p_o, p_e, AgreementStatus.DEGENERATE_ZERO_VARIANCE

    alpha = 1.0 - (d_o / d_e)
    return alpha, p_o, p_e, AgreementStatus.COMPUTED


def _resolve_kappa_settings(config: Mapping[str, Any] | None) -> tuple[int, bool]:
    base_cfg = load_config()
    kappa_cfg = dict(base_cfg["kappa"])
    if config is not None and "kappa" in config and isinstance(config["kappa"], Mapping):
        kappa_cfg.update(config["kappa"])
    return int(kappa_cfg.get("min_samples", 10)), bool(kappa_cfg.get("advisory_only", True))


def compute_stage_agreement(
    conversations: Sequence[ConversationRecord],
    submissions: Sequence[AnnotatorSubmission],
    split_assignments: Mapping[str, str],
    *,
    config: Mapping[str, Any] | None = None,
) -> AgreementReport:
    """
    Compute primary (three_class) and secondary (resolved_binary) agreement
    per split and per ML stage using independent human AnnotatorSubmissions only.

    Excludes system messages, non-target (not_applicable) messages, adjudications,
    and expert reviews. Uses conversation-scoped (conversation_id, message_id) keys.
    """
    min_samples, advisory_only = _resolve_kappa_settings(config)

    # Validate conversation, split, and submission alignment defensively for standalone callers.
    conv_ids = [conv.conversation_id for conv in conversations]
    if len(conv_ids) != len(set(conv_ids)):
        raise ValueError("Duplicate conversation_id detected in conversations")

    conv_by_id = {conv.conversation_id: conv for conv in conversations}
    if set(split_assignments) != set(conv_by_id):
        raise ValueError("split_assignments must match conversation IDs exactly")
    for cid, split in split_assignments.items():
        if split not in PARTITIONS:
            raise ValueError(f"{cid}: invalid split partition {split!r}")

    submissions_by_conv: dict[str, list[AnnotatorSubmission]] = defaultdict(list)
    for sub in submissions:
        if sub.conversation_id not in conv_by_id:
            raise ValueError(
                f"Foreign submission references unknown conversation {sub.conversation_id!r}"
            )
        submissions_by_conv[sub.conversation_id].append(sub)

    # Structure: ratings_by_split_stage[split][stage][(conversation_id, message_id)][annotator_id] = label_str
    ratings_by_split_stage: dict[
        str,
        dict[GroomingStage, dict[tuple[str, str], dict[str, str]]],
    ] = {
        split: {stage: defaultdict(dict) for stage in GroomingStage}
        for split in PARTITIONS
    }

    for cid, conv in conv_by_id.items():
        split = split_assignments[cid]
        msg_lookup = {msg.message_id: msg for msg in conv.messages}
        target_message_ids = {
            msg.message_id
            for msg in conv.messages
            if not msg.is_system and msg.speaker_id == conv.target_actor_id
        }
        expected_pairs = {
            (msg.message_id, stage)
            for msg in conv.messages
            if not msg.is_system
            for stage in GroomingStage
        }

        conv_subs = submissions_by_conv.get(cid, [])
        seen_annotators: set[str] = set()
        for sub in conv_subs:
            if sub.annotator_id in seen_annotators:
                raise ValueError(
                    f"Duplicate annotator {sub.annotator_id!r} for conversation {cid!r}"
                )
            seen_annotators.add(sub.annotator_id)

            seen_pairs: set[tuple[str, GroomingStage]] = set()
            for ann in sub.annotations:
                pair = (ann.message_id, ann.stage)
                if pair in seen_pairs:
                    raise ValueError(
                        f"{cid}: duplicate annotation pair {pair!r} from annotator {sub.annotator_id!r}"
                    )
                seen_pairs.add(pair)

                msg = msg_lookup.get(ann.message_id)
                if msg is None:
                    raise ValueError(
                        f"{cid}: annotator {sub.annotator_id!r} references unknown message_id {ann.message_id!r}"
                    )
                if msg.is_system:
                    raise ValueError(
                        f"{cid}: system message {ann.message_id!r} cannot be annotated"
                    )
                if msg.message_id in target_message_ids:
                    if ann.label == AnnotationLabel.NOT_APPLICABLE:
                        raise ValueError(
                            f"{cid}: target actor message {ann.message_id!r} cannot use not_applicable"
                        )
                    ratings_by_split_stage[split][ann.stage][(cid, ann.message_id)][
                        sub.annotator_id
                    ] = ann.label.value
                else:
                    if ann.label != AnnotationLabel.NOT_APPLICABLE:
                        raise ValueError(
                            f"{cid}: non-target message {ann.message_id!r} must use not_applicable"
                        )

            missing_pairs = expected_pairs - seen_pairs
            extra_pairs = seen_pairs - expected_pairs
            if missing_pairs:
                raise ValueError(
                    f"{cid}: incomplete annotation coverage for annotator {sub.annotator_id!r} "
                    f"({len(missing_pairs)} missing pair(s))"
                )
            if extra_pairs:
                raise ValueError(
                    f"{cid}: unsupported annotation coverage for annotator {sub.annotator_id!r} "
                    f"({len(extra_pairs)} extra pair(s))"
                )

    summaries: list[StageAgreementSummary] = []

    for split in PARTITIONS:
        for stage in GroomingStage:
            slot_map = ratings_by_split_stage[split][stage]
            ordered_slots = sorted(slot_map.keys())
            all_annotators = sorted(
                {
                    ann_id
                    for per_ann in slot_map.values()
                    for ann_id in per_ann
                }
            )

            for view, view_labels in (
                ("three_class", THREE_CLASS_LABELS),
                ("resolved_binary", RESOLVED_BINARY_LABELS),
            ):
                eligible_unit_ratings: list[list[str]] = []
                excluded_unknown_units = 0
                active_slots: list[tuple[str, str]] = []

                for slot in ordered_slots:
                    per_ann = slot_map[slot]
                    if view == "resolved_binary" and any(
                        val == AnnotationLabel.UNKNOWN.value for val in per_ann.values()
                    ):
                        excluded_unknown_units += 1
                        continue
                    active_slots.append(slot)
                    if len(per_ann) >= 2:
                        eligible_unit_ratings.append(
                            [per_ann[ann_id] for ann_id in sorted(per_ann)]
                        )

                alpha, obs_agr, exp_agr, alpha_status = compute_krippendorff_nominal_alpha(
                    eligible_unit_ratings,
                    view_labels,
                    min_samples=min_samples,
                )

                # Aggregate pair confusion counts across sorted ordered pairs (a < b).
                agg_confusion: dict[str, dict[str, int]] = {
                    r: {c: 0 for c in view_labels} for r in view_labels
                }
                pairwise_results: list[PairwiseKappaResult] = []

                for ann_a, ann_b in combinations(all_annotators, 2):
                    pair_a: list[str] = []
                    pair_b: list[str] = []
                    pair_excluded_unknown = 0

                    for slot in ordered_slots:
                        per_ann = slot_map[slot]
                        if ann_a not in per_ann or ann_b not in per_ann:
                            continue
                        val_a = per_ann[ann_a]
                        val_b = per_ann[ann_b]
                        if view == "resolved_binary" and (
                            val_a == AnnotationLabel.UNKNOWN.value
                            or val_b == AnnotationLabel.UNKNOWN.value
                        ):
                            pair_excluded_unknown += 1
                            continue
                        pair_a.append(val_a)
                        pair_b.append(val_b)

                    if not pair_a and pair_excluded_unknown == 0:
                        continue

                    kappa, p_o, p_e, matrix, pair_status = compute_cohens_kappa(
                        pair_a,
                        pair_b,
                        view_labels,
                        min_samples=min_samples,
                    )
                    for i, row_lbl in enumerate(view_labels):
                        for j, col_lbl in enumerate(view_labels):
                            agg_confusion[row_lbl][col_lbl] += matrix[i][j]

                    pairwise_results.append(
                        PairwiseKappaResult(
                            annotator_a=ann_a,
                            annotator_b=ann_b,
                            sample_count=len(pair_a),
                            excluded_unknown_count=pair_excluded_unknown,
                            observed_agreement=p_o,
                            expected_agreement=p_e,
                            cohens_kappa=kappa,
                            status=pair_status,
                            labels=list(view_labels),
                            confusion_matrix=matrix,
                        )
                    )

                summaries.append(
                    StageAgreementSummary(
                        split=split,
                        stage=stage,
                        view=view,
                        unit_count=len(active_slots),
                        pairable_unit_count=len(eligible_unit_ratings),
                        excluded_unknown_count=excluded_unknown_units,
                        pairwise_kappa=pairwise_results,
                        krippendorff_alpha=alpha,
                        krippendorff_status=alpha_status,
                        observed_agreement=obs_agr,
                        expected_agreement=exp_agr,
                        confusion_matrix=agg_confusion,
                    )
                )

    return AgreementReport(
        min_samples=min_samples,
        advisory_only=advisory_only,
        stages=summaries,
    )
