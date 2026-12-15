"""Stage-wise binary evaluation, PR-AUC, hard-negative FPR, cluster bootstrap CIs, and ECE."""

from __future__ import annotations

from collections import defaultdict
import math
import random
from typing import Mapping, Optional, Sequence

from pydantic import Field, field_validator

from ml.data.schemas import AnnotationLabel, GroomingStage, StrictModel


ELIGIBLE_BINARY_LABELS = (AnnotationLabel.PRESENT, AnnotationLabel.ABSENT)


class StageEvaluationSample(StrictModel):
    """One labeled sample prepared for stage evaluation (no raw message text stored)."""

    conversation_id: str
    message_id: str
    stage: GroomingStage
    true_label: AnnotationLabel
    probability: float
    predicted: Optional[bool] = None
    raw_score: Optional[float] = None
    group_id: Optional[str] = None
    # Hard-negative status must be explicitly supplied by caller metadata; never inferred from absent labels.
    is_hard_negative: bool = False

    @field_validator("probability")
    @classmethod
    def _validate_probability(cls, value: float) -> float:
        if type(value) is bool or not isinstance(value, (int, float)):
            raise ValueError("probability must be a finite float in [0.0, 1.0]")
        val = float(value)
        if not math.isfinite(val) or val < 0.0 or val > 1.0:
            raise ValueError("probability must be finite and within [0.0, 1.0]")
        return val


class BootstrapInterval(StrictModel):
    lower: Optional[float] = None
    upper: Optional[float] = None
    valid_draws: int
    total_draws: int
    confidence_level: float = 0.95
    method: str = "cluster_percentile_bootstrap"
    resample_unit: str = "group_or_conversation"


class StageMetricsReport(StrictModel):
    stage: GroomingStage
    threshold: Optional[float] = None
    threshold_mode: str = "probability"
    total_samples: int
    eligible_count: int
    positive_count: int
    negative_count: int
    excluded_unknown_count: int
    excluded_not_applicable_count: int
    tp: int
    fp: int
    tn: int
    fn: int
    precision: Optional[float] = None
    recall: Optional[float] = None
    f1: Optional[float] = None
    pr_auc: Optional[float] = None
    pr_auc_note: Optional[str] = None
    ece: Optional[float] = None
    ece_bins: int
    hard_negative_count: int
    hard_negative_false_positives: int
    hard_negative_non_absent_excluded: int
    hard_negative_fpr: Optional[float] = None
    bootstrap_cis: dict[str, BootstrapInterval] = Field(default_factory=dict)


class DatasetEvaluationSummary(StrictModel):
    stages: dict[GroomingStage, StageMetricsReport]
    macro_f1: Optional[float] = None
    macro_f1_eligible_stages: list[GroomingStage] = Field(default_factory=list)
    macro_f1_excluded_stages: list[GroomingStage] = Field(default_factory=list)
    macro_f1_bootstrap_ci: Optional[BootstrapInterval] = None
    overall_hard_negative_count: int
    overall_hard_negative_false_positives: int
    overall_hard_negative_fpr: Optional[float] = None
    overall_ece: Optional[float] = None
    overall_ece_eligible_count: int
    random_seed: int
    n_bootstrap: int
    ece_bins: int


def _validate_probability_value(value: float) -> float:
    if type(value) is bool or not isinstance(value, (int, float)):
        raise ValueError("probability must be a numeric float in [0.0, 1.0]")
    val = float(value)
    if not math.isfinite(val) or val < 0.0 or val > 1.0:
        raise ValueError(f"Invalid probability {value!r}: must be finite and in [0.0, 1.0]")
    return val


def _validate_threshold(threshold: float) -> float:
    if type(threshold) is bool or not isinstance(threshold, (int, float)):
        raise ValueError("threshold must be numeric")
    val = float(threshold)
    if not math.isfinite(val) or val < 0.0 or val > 1.0:
        raise ValueError(f"Invalid threshold {threshold!r}: must be finite and in [0.0, 1.0]")
    return val


def compute_ece(
    y_true: Sequence[int],
    y_prob: Sequence[float],
    *,
    n_bins: int = 10,
) -> Optional[float]:
    """
    Compute Expected Calibration Error (ECE) using predicted probabilities over equal-width bins.

    Returns None when inputs are empty. Rejects invalid probabilities or non-binary targets.
    """
    if len(y_true) != len(y_prob):
        raise ValueError("y_true and y_prob must have equal length")
    if type(n_bins) is bool or not isinstance(n_bins, int) or n_bins < 1:
        raise ValueError("n_bins must be a positive integer")
    if not y_true:
        return None

    bin_counts = [0] * n_bins
    bin_conf_sums = [0.0] * n_bins
    bin_acc_sums = [0.0] * n_bins

    n = len(y_true)
    for target, prob_raw in zip(y_true, y_prob):
        if type(target) is bool or target not in (0, 1):
            raise ValueError(f"y_true entries must be 0 or 1, got {target!r}")
        prob = _validate_probability_value(prob_raw)
        bin_idx = min(int(prob * n_bins), n_bins - 1)
        bin_counts[bin_idx] += 1
        bin_conf_sums[bin_idx] += prob
        bin_acc_sums[bin_idx] += float(target)

    ece = 0.0
    for count, conf_sum, acc_sum in zip(bin_counts, bin_conf_sums, bin_acc_sums):
        if count > 0:
            ece += (count / n) * abs((acc_sum / count) - (conf_sum / count))
    return ece


def compute_pr_auc(
    y_true: Sequence[int],
    y_prob: Sequence[float],
) -> Optional[float]:
    """
    Compute step-wise Average Precision (PR-AUC) with exact tie grouping.

    Returns None when fewer than 1 positive OR fewer than 1 negative example exist.
    """
    if len(y_true) != len(y_prob):
        raise ValueError("y_true and y_prob must have equal length")
    if not y_true:
        return None

    validated_pairs: list[tuple[float, int]] = []
    pos_total = 0
    neg_total = 0
    for target, prob_raw in zip(y_true, y_prob):
        if type(target) is bool or target not in (0, 1):
            raise ValueError(f"y_true entries must be 0 or 1, got {target!r}")
        prob = _validate_probability_value(prob_raw)
        if target == 1:
            pos_total += 1
        else:
            neg_total += 1
        validated_pairs.append((prob, target))

    # Undefined on empty or single-class inputs.
    if pos_total == 0 or neg_total == 0:
        return None

    # Group by identical score descending so tied probabilities remain order-invariant.
    by_score: dict[float, list[int]] = defaultdict(list)
    for prob, target in validated_pairs:
        by_score[prob].append(target)

    cum_tp = 0
    cum_fp = 0
    prev_recall = 0.0
    ap = 0.0

    for score in sorted(by_score.keys(), reverse=True):
        targets_at_score = by_score[score]
        tp_step = sum(targets_at_score)
        fp_step = len(targets_at_score) - tp_step
        cum_tp += tp_step
        cum_fp += fp_step

        recall = cum_tp / pos_total
        precision = cum_tp / (cum_tp + cum_fp)
        ap += (recall - prev_recall) * precision
        prev_recall = recall

    return ap


def _binary_classification_stats(
    samples: Sequence[StageEvaluationSample],
    threshold: Optional[float],
) -> dict[str, Optional[float] | int]:
    total = len(samples)
    excluded_unknown = sum(
        1 for s in samples if s.true_label == AnnotationLabel.UNKNOWN
    )
    excluded_na = sum(
        1 for s in samples if s.true_label == AnnotationLabel.NOT_APPLICABLE
    )

    eligible = [s for s in samples if s.true_label in ELIGIBLE_BINARY_LABELS]
    y_true = [1 if s.true_label == AnnotationLabel.PRESENT else 0 for s in eligible]
    y_prob = [s.probability for s in eligible]

    if threshold is not None:
        # Reject reinterpreting raw-score baseline decisions (e.g. LexiconBaseline) as probability thresholds.
        if any(s.raw_score is not None and s.predicted is not None for s in eligible):
            raise ValueError(
                "Cannot apply probability threshold to samples with raw-score precomputed "
                "`predicted` decisions; pass thresholds=None or override raw thresholds on the baseline."
            )
        effective_thresh = threshold
        use_precomputed = False
    elif eligible and all(s.predicted is not None for s in eligible):
        effective_thresh = None
        use_precomputed = True
    else:
        effective_thresh = 0.5
        use_precomputed = False

    tp = fp = tn = fn = 0
    for s, yt in zip(eligible, y_true):
        if use_precomputed:
            pred = bool(s.predicted)
        elif threshold is not None:
            # Explicit probability threshold takes precedence over pre-populated `predicted`.
            pred = s.probability >= float(effective_thresh)  # type: ignore[arg-type]
        else:
            pred = s.predicted if s.predicted is not None else (s.probability >= float(effective_thresh))  # type: ignore[arg-type]
        if yt == 1 and pred:
            tp += 1
        elif yt == 0 and pred:
            fp += 1
        elif yt == 0 and not pred:
            tn += 1
        else:
            fn += 1

    pos_count = tp + fn
    neg_count = tn + fp

    precision: Optional[float] = tp / (tp + fp) if (tp + fp) > 0 else None
    recall: Optional[float] = tp / pos_count if pos_count > 0 else None

    if precision is None or recall is None:
        f1: Optional[float] = None
    elif (precision + recall) == 0.0:
        f1 = 0.0
    else:
        f1 = (2.0 * precision * recall) / (precision + recall)

    pr_auc = compute_pr_auc(y_true, y_prob)

    hn_eligible = [
        s for s in eligible if s.is_hard_negative and s.true_label == AnnotationLabel.ABSENT
    ]
    hn_non_absent_excluded = sum(
        1 for s in samples if s.is_hard_negative and s.true_label != AnnotationLabel.ABSENT
    )
    hn_fp = sum(
        1
        for s in hn_eligible
        if (
            bool(s.predicted)
            if use_precomputed
            else (
                s.probability >= float(effective_thresh)  # type: ignore[arg-type]
                if threshold is not None
                else (s.predicted if s.predicted is not None else (s.probability >= float(effective_thresh)))  # type: ignore[arg-type]
            )
        )
    )
    hn_count = len(hn_eligible)
    hn_fpr: Optional[float] = (hn_fp / hn_count) if hn_count > 0 else None

    return {
        "total": total,
        "eligible_count": len(eligible),
        "positive_count": pos_count,
        "negative_count": neg_count,
        "excluded_unknown": excluded_unknown,
        "excluded_na": excluded_na,
        "tp": tp,
        "fp": fp,
        "tn": tn,
        "fn": fn,
        "precision": precision,
        "recall": recall,
        "f1": f1,
        "pr_auc": pr_auc,
        "hn_count": hn_count,
        "hn_fp": hn_fp,
        "hn_non_absent_excluded": hn_non_absent_excluded,
        "hn_fpr": hn_fpr,
    }


def _percentile(values: Sequence[float], q: float) -> float:
    """Linear-interpolated percentile matching numpy linear interpolation without external deps."""
    ordered = sorted(values)
    if len(ordered) == 1:
        return ordered[0]
    pos = (q / 100.0) * (len(ordered) - 1)
    lo = math.floor(pos)
    hi = math.ceil(pos)
    if lo == hi:
        return ordered[lo]
    frac = pos - lo
    return ordered[lo] + frac * (ordered[hi] - ordered[lo])


def _bootstrap_ci(
    values: Sequence[float],
    point_estimate: Optional[float],
    total_draws: int,
) -> BootstrapInterval:
    # Require at least 2 valid bootstrap draws; never return a misleading zero-width CI from 1 draw.
    if point_estimate is None or len(values) < 2:
        return BootstrapInterval(
            lower=None,
            upper=None,
            valid_draws=len(values),
            total_draws=total_draws,
        )
    return BootstrapInterval(
        lower=_percentile(values, 2.5),
        upper=_percentile(values, 97.5),
        valid_draws=len(values),
        total_draws=total_draws,
    )


def evaluate_stage_samples(
    samples: Sequence[StageEvaluationSample],
    stage: GroomingStage,
    *,
    threshold: Optional[float] = None,
    n_bootstrap: int = 1000,
    random_seed: int = 42,
    ece_bins: int = 10,
) -> StageMetricsReport:
    """
    Evaluate one stage using cluster bootstrap resampling over independent
    `(group_id or conversation_id)` units.

    Precedence:
    - When `threshold` is explicitly passed, uses `probability >= threshold`
      (and rejects raw-score precomputed lexicon predictions cleanly).
    - When `threshold is None`, preserves `predicted` if supplied on all eligible
      samples (e.g., LexiconBaseline raw-score decisions); otherwise defaults to 0.5.
    """
    thresh = _validate_threshold(threshold) if threshold is not None else None
    if type(n_bootstrap) is bool or not isinstance(n_bootstrap, int) or n_bootstrap < 0:
        raise ValueError("n_bootstrap must be a non-negative integer")
    if type(random_seed) is bool or not isinstance(random_seed, int):
        raise ValueError("random_seed must be an integer")

    stage_samples = [s for s in samples if s.stage == stage]
    stats = _binary_classification_stats(stage_samples, thresh)

    eligible = [s for s in stage_samples if s.true_label in ELIGIBLE_BINARY_LABELS]
    if thresh is not None:
        reported_threshold: Optional[float] = thresh
        threshold_mode = "probability"
    elif eligible and all(s.predicted is not None for s in eligible):
        reported_threshold = None
        threshold_mode = (
            "precomputed_raw_score"
            if any(s.raw_score is not None for s in eligible)
            else "precomputed_predicted"
        )
    else:
        reported_threshold = 0.5
        threshold_mode = "probability"
    y_true_all = [1 if s.true_label == AnnotationLabel.PRESENT else 0 for s in eligible]
    y_prob_all = [s.probability for s in eligible]
    ece = compute_ece(y_true_all, y_prob_all, n_bins=ece_bins)

    pr_auc_note: Optional[str] = None
    if stats["eligible_count"] == 0:
        pr_auc_note = "Undefined: no eligible present/absent samples."
    elif stats["positive_count"] == 0 or stats["negative_count"] == 0:
        pr_auc_note = "Undefined: single-class eligible labels only."

    clusters: dict[str, list[StageEvaluationSample]] = defaultdict(list)
    for sample in stage_samples:
        cluster_key = sample.group_id if sample.group_id is not None else sample.conversation_id
        clusters[cluster_key].append(sample)

    ordered_keys = sorted(clusters.keys())
    boot_values: dict[str, list[float]] = {
        "precision": [],
        "recall": [],
        "f1": [],
        "pr_auc": [],
        "ece": [],
        "hard_negative_fpr": [],
    }

    if n_bootstrap > 0 and ordered_keys:
        rng = random.Random(random_seed)
        num_clusters = len(ordered_keys)
        for _ in range(n_bootstrap):
            drawn_keys = rng.choices(ordered_keys, k=num_clusters)
            drawn_samples: list[StageEvaluationSample] = []
            for key in drawn_keys:
                drawn_samples.extend(clusters[key])

            b_stats = _binary_classification_stats(drawn_samples, thresh)
            b_elig = [s for s in drawn_samples if s.true_label in ELIGIBLE_BINARY_LABELS]
            b_ece = compute_ece(
                [1 if s.true_label == AnnotationLabel.PRESENT else 0 for s in b_elig],
                [s.probability for s in b_elig],
                n_bins=ece_bins,
            )

            for metric_name, val in (
                ("precision", b_stats["precision"]),
                ("recall", b_stats["recall"]),
                ("f1", b_stats["f1"]),
                ("pr_auc", b_stats["pr_auc"]),
                ("ece", b_ece),
                ("hard_negative_fpr", b_stats["hn_fpr"]),
            ):
                if isinstance(val, float):
                    boot_values[metric_name].append(val)

    cis = {
        "precision": _bootstrap_ci(boot_values["precision"], stats["precision"], n_bootstrap),  # type: ignore[arg-type]
        "recall": _bootstrap_ci(boot_values["recall"], stats["recall"], n_bootstrap),  # type: ignore[arg-type]
        "f1": _bootstrap_ci(boot_values["f1"], stats["f1"], n_bootstrap),  # type: ignore[arg-type]
        "pr_auc": _bootstrap_ci(boot_values["pr_auc"], stats["pr_auc"], n_bootstrap),  # type: ignore[arg-type]
        "ece": _bootstrap_ci(boot_values["ece"], ece, n_bootstrap),
        "hard_negative_fpr": _bootstrap_ci(
            boot_values["hard_negative_fpr"],
            stats["hn_fpr"],  # type: ignore[arg-type]
            n_bootstrap,
        ),
    }

    return StageMetricsReport(
        stage=stage,
        threshold=reported_threshold,
        threshold_mode=threshold_mode,
        total_samples=int(stats["total"]),  # type: ignore[arg-type]
        eligible_count=int(stats["eligible_count"]),  # type: ignore[arg-type]
        positive_count=int(stats["positive_count"]),  # type: ignore[arg-type]
        negative_count=int(stats["negative_count"]),  # type: ignore[arg-type]
        excluded_unknown_count=int(stats["excluded_unknown"]),  # type: ignore[arg-type]
        excluded_not_applicable_count=int(stats["excluded_na"]),  # type: ignore[arg-type]
        tp=int(stats["tp"]),  # type: ignore[arg-type]
        fp=int(stats["fp"]),  # type: ignore[arg-type]
        tn=int(stats["tn"]),  # type: ignore[arg-type]
        fn=int(stats["fn"]),  # type: ignore[arg-type]
        precision=stats["precision"],  # type: ignore[arg-type]
        recall=stats["recall"],  # type: ignore[arg-type]
        f1=stats["f1"],  # type: ignore[arg-type]
        pr_auc=stats["pr_auc"],  # type: ignore[arg-type]
        pr_auc_note=pr_auc_note,
        ece=ece,
        ece_bins=ece_bins,
        hard_negative_count=int(stats["hn_count"]),  # type: ignore[arg-type]
        hard_negative_false_positives=int(stats["hn_fp"]),  # type: ignore[arg-type]
        hard_negative_non_absent_excluded=int(stats["hn_non_absent_excluded"]),  # type: ignore[arg-type]
        hard_negative_fpr=stats["hn_fpr"],  # type: ignore[arg-type]
        bootstrap_cis=cis,
    )


def evaluate_predictions(
    samples: Sequence[StageEvaluationSample],
    *,
    thresholds: Optional[Mapping[GroomingStage, float]] = None,
    n_bootstrap: int = 1000,
    random_seed: int = 42,
    ece_bins: int = 10,
) -> DatasetEvaluationSummary:
    """Evaluate all five approved stages cleanly plus macro F1, overall hard-negative FPR, and overall ECE."""
    threshold_map: dict[GroomingStage, Optional[float]] = {
        stage: (
            _validate_threshold(thresholds[stage])
            if thresholds is not None and stage in thresholds
            else None
        )
        for stage in GroomingStage
    }

    stage_reports: dict[GroomingStage, StageMetricsReport] = {}
    for stage in GroomingStage:
        stage_reports[stage] = evaluate_stage_samples(
            samples,
            stage,
            threshold=threshold_map[stage],
            n_bootstrap=n_bootstrap,
            random_seed=random_seed,
            ece_bins=ece_bins,
        )

    eligible_macro_stages = [
        stage for stage in GroomingStage if stage_reports[stage].f1 is not None
    ]
    excluded_macro_stages = [
        stage for stage in GroomingStage if stage_reports[stage].f1 is None
    ]
    macro_f1: Optional[float] = (
        sum(stage_reports[s].f1 for s in eligible_macro_stages if stage_reports[s].f1 is not None)
        / len(eligible_macro_stages)
        if eligible_macro_stages
        else None
    )

    # Cluster bootstrap for macro F1 conditioned consistently on the exact `eligible_macro_stages` set.
    clusters: dict[str, list[StageEvaluationSample]] = defaultdict(list)
    for sample in samples:
        cluster_key = sample.group_id if sample.group_id is not None else sample.conversation_id
        clusters[cluster_key].append(sample)
    ordered_keys = sorted(clusters.keys())

    macro_boot_vals: list[float] = []
    if n_bootstrap > 0 and ordered_keys and macro_f1 is not None:
        rng = random.Random(random_seed)
        num_clusters = len(ordered_keys)
        for _ in range(n_bootstrap):
            drawn_keys = rng.choices(ordered_keys, k=num_clusters)
            by_stage: dict[GroomingStage, list[StageEvaluationSample]] = defaultdict(list)
            for key in drawn_keys:
                for sample in clusters[key]:
                    by_stage[sample.stage].append(sample)

            stage_f1s: list[float] = []
            draw_valid = True
            for stage in eligible_macro_stages:
                st = _binary_classification_stats(by_stage[stage], threshold_map[stage])
                if isinstance(st["f1"], float):
                    stage_f1s.append(st["f1"])
                else:
                    draw_valid = False
                    break
            if draw_valid and stage_f1s:
                macro_boot_vals.append(sum(stage_f1s) / len(stage_f1s))

    macro_ci = _bootstrap_ci(macro_boot_vals, macro_f1, n_bootstrap)

    overall_hn_count = sum(r.hard_negative_count for r in stage_reports.values())
    overall_hn_fp = sum(r.hard_negative_false_positives for r in stage_reports.values())
    overall_hn_fpr: Optional[float] = (
        overall_hn_fp / overall_hn_count if overall_hn_count > 0 else None
    )

    all_eligible = [s for s in samples if s.true_label in ELIGIBLE_BINARY_LABELS]
    overall_ece = compute_ece(
        [1 if s.true_label == AnnotationLabel.PRESENT else 0 for s in all_eligible],
        [s.probability for s in all_eligible],
        n_bins=ece_bins,
    )

    return DatasetEvaluationSummary(
        stages=stage_reports,
        macro_f1=macro_f1,
        macro_f1_eligible_stages=eligible_macro_stages,
        macro_f1_excluded_stages=excluded_macro_stages,
        macro_f1_bootstrap_ci=macro_ci,
        overall_hard_negative_count=overall_hn_count,
        overall_hard_negative_false_positives=overall_hn_fp,
        overall_hard_negative_fpr=overall_hn_fpr,
        overall_ece=overall_ece,
        overall_ece_eligible_count=len(all_eligible),
        random_seed=random_seed,
        n_bootstrap=n_bootstrap,
        ece_bins=ece_bins,
    )
