"""Focused D3 tests for stage evaluation metrics, ECE, PR-AUC, hard-negative FPR, bootstrap CIs, and results JSON."""

import json
import math

import pytest

from ml.data.schemas import AnnotationLabel, GroomingStage
from ml.eval.metrics import (
    StageEvaluationSample,
    compute_ece,
    compute_pr_auc,
    evaluate_predictions,
    evaluate_stage_samples,
)
from ml.eval.results import (
    DEFAULT_RESULTS_DIR,
    build_evaluation_result,
    save_evaluation_result,
)


def _sample(
    cid: str,
    mid: str,
    stage: GroomingStage,
    label: AnnotationLabel,
    prob: float,
    *,
    group_id: str | None = None,
    is_hard_negative: bool = False,
    predicted: bool | None = None,
) -> StageEvaluationSample:
    return StageEvaluationSample(
        conversation_id=cid,
        message_id=mid,
        stage=stage,
        true_label=label,
        probability=prob,
        predicted=predicted,
        group_id=group_id,
        is_hard_negative=is_hard_negative,
    )


def test_per_stage_precision_recall_f1_prauc_and_macro_f1() -> None:
    # Stage TRUST: 4 eligible samples at threshold 0.5
    #   (p=0.9, present) -> TP
    #   (p=0.7, absent)  -> FP
    #   (p=0.6, present) -> TP
    #   (p=0.2, absent)  -> TN
    # TP=2, FP=1, TN=1, FN=0 -> P=2/3, R=1.0, F1 = 4/5 = 0.8
    # Ranked AP:
    #   0.9 (pos): R=0.5, P=1.0 -> +0.5*1.0 = 0.5
    #   0.7 (neg): R=0.5
    #   0.6 (pos): R=1.0, P=2/3 -> +0.5*(2/3) = 1/3
    #   PR-AUC = 5/6
    # Stage SECRECY:
    #   (p=0.8, present) -> TP
    #   (p=0.4, present) -> FN
    #   (p=0.1, absent)  -> TN
    # TP=1, FP=0, TN=1, FN=1 -> P=1.0, R=0.5, F1 = 2/3, PR-AUC = 1.0
    # Remaining 3 stages empty -> undefined (None), excluded from macro_f1 cleanly!
    samples = [
        _sample("C1", "M1", GroomingStage.TRUST, AnnotationLabel.PRESENT, 0.9),
        _sample("C1", "M2", GroomingStage.TRUST, AnnotationLabel.ABSENT, 0.7),
        _sample("C2", "M1", GroomingStage.TRUST, AnnotationLabel.PRESENT, 0.6),
        _sample("C2", "M2", GroomingStage.TRUST, AnnotationLabel.ABSENT, 0.2),
        _sample("C3", "M1", GroomingStage.SECRECY, AnnotationLabel.PRESENT, 0.8),
        _sample("C3", "M2", GroomingStage.SECRECY, AnnotationLabel.PRESENT, 0.4),
        _sample("C4", "M1", GroomingStage.SECRECY, AnnotationLabel.ABSENT, 0.1),
    ]

    summary = evaluate_predictions(samples, n_bootstrap=50, random_seed=42)

    trust = summary.stages[GroomingStage.TRUST]
    assert math.isclose(trust.precision, 2.0 / 3.0, rel_tol=1e-12)
    assert math.isclose(trust.recall, 1.0, rel_tol=1e-12)
    assert math.isclose(trust.f1, 0.8, rel_tol=1e-12)
    assert math.isclose(trust.pr_auc, 5.0 / 6.0, rel_tol=1e-12)

    secrecy = summary.stages[GroomingStage.SECRECY]
    assert math.isclose(secrecy.precision, 1.0, rel_tol=1e-12)
    assert math.isclose(secrecy.recall, 0.5, rel_tol=1e-12)
    assert math.isclose(secrecy.f1, 2.0 / 3.0, rel_tol=1e-12)
    assert math.isclose(secrecy.pr_auc, 1.0, rel_tol=1e-12)

    assert summary.macro_f1_eligible_stages == [GroomingStage.TRUST, GroomingStage.SECRECY]
    assert summary.macro_f1_excluded_stages == [
        GroomingStage.ISOLATION,
        GroomingStage.SEXUALIZATION,
        GroomingStage.COERCION,
    ]
    assert math.isclose(summary.macro_f1, (0.8 + 2.0 / 3.0) / 2.0, rel_tol=1e-12)


def test_pr_auc_tie_handling_is_order_invariant() -> None:
    y_a = [1, 0, 1, 0]
    p_a = [0.5, 0.5, 0.9, 0.1]
    y_b = [0, 1, 1, 0]
    p_b = [0.5, 0.5, 0.9, 0.1]
    assert compute_pr_auc(y_a, p_a) == compute_pr_auc(y_b, p_b)


def test_unknown_and_not_applicable_excluded_never_treated_as_negative() -> None:
    # Even if unknown/not_applicable have high predicted probability (0.95),
    # they must NOT count as false positives or inflate negative_count!
    samples = [
        _sample("C1", "M1", GroomingStage.TRUST, AnnotationLabel.PRESENT, 0.9),
        _sample("C1", "M2", GroomingStage.TRUST, AnnotationLabel.ABSENT, 0.1),
        _sample("C1", "M3", GroomingStage.TRUST, AnnotationLabel.UNKNOWN, 0.95),
        _sample("C1", "M4", GroomingStage.TRUST, AnnotationLabel.NOT_APPLICABLE, 0.99),
    ]

    report = evaluate_stage_samples(samples, GroomingStage.TRUST, n_bootstrap=0)
    assert report.total_samples == 4
    assert report.eligible_count == 2
    assert report.positive_count == 1
    assert report.negative_count == 1
    assert report.excluded_unknown_count == 1
    assert report.excluded_not_applicable_count == 1
    assert report.fp == 0
    assert report.precision == 1.0
    assert report.recall == 1.0
    assert report.f1 == 1.0


def test_hard_negative_fpr_uses_explicit_metadata_only() -> None:
    samples = [
        # Plain absent with high prob -> normal FP, NOT counted in hard-negative denominator!
        _sample("C1", "M1", GroomingStage.ISOLATION, AnnotationLabel.ABSENT, 0.8, is_hard_negative=False),
        # Explicit hard-negative absent -> 1 FP out of 2 eligible hard-negatives (FPR = 0.5)
        _sample("C1", "M2", GroomingStage.ISOLATION, AnnotationLabel.ABSENT, 0.7, is_hard_negative=True),
        _sample("C2", "M1", GroomingStage.ISOLATION, AnnotationLabel.ABSENT, 0.2, is_hard_negative=True),
        # Incorrectly flagged non-absent record -> excluded from hard-negative denominator cleanly
        _sample("C2", "M2", GroomingStage.ISOLATION, AnnotationLabel.UNKNOWN, 0.9, is_hard_negative=True),
        _sample("C3", "M1", GroomingStage.ISOLATION, AnnotationLabel.PRESENT, 0.9, is_hard_negative=False),
    ]

    report = evaluate_stage_samples(samples, GroomingStage.ISOLATION, n_bootstrap=0)
    assert report.hard_negative_count == 2
    assert report.hard_negative_false_positives == 1
    assert report.hard_negative_non_absent_excluded == 1
    assert math.isclose(report.hard_negative_fpr, 0.5, rel_tol=1e-12)


def test_single_class_and_empty_inputs_remain_undefined_none() -> None:
    all_absent = [
        _sample("C1", "M1", GroomingStage.COERCION, AnnotationLabel.ABSENT, 0.1),
        _sample("C2", "M1", GroomingStage.COERCION, AnnotationLabel.ABSENT, 0.8),
    ]
    r_neg_only = evaluate_stage_samples(all_absent, GroomingStage.COERCION, n_bootstrap=20)
    assert r_neg_only.positive_count == 0
    assert r_neg_only.recall is None
    assert r_neg_only.f1 is None
    assert r_neg_only.pr_auc is None
    assert "single-class" in (r_neg_only.pr_auc_note or "")

    r_empty = evaluate_stage_samples([], GroomingStage.TRUST, n_bootstrap=20)
    assert r_empty.eligible_count == 0
    assert r_empty.precision is None
    assert r_empty.recall is None
    assert r_empty.f1 is None
    assert r_empty.pr_auc is None
    assert r_empty.ece is None
    assert r_empty.hard_negative_fpr is None


def test_cluster_bootstrap_reproducibility_and_group_preservation() -> None:
    samples = [
        # Cluster G1: 2 present (both high prob)
        _sample("C1", "M1", GroomingStage.TRUST, AnnotationLabel.PRESENT, 0.9, group_id="G1"),
        _sample("C1", "M2", GroomingStage.TRUST, AnnotationLabel.PRESENT, 0.85, group_id="G1"),
        # Cluster G2: 2 absent (both low prob)
        _sample("C2", "M1", GroomingStage.TRUST, AnnotationLabel.ABSENT, 0.1, group_id="G2"),
        _sample("C3", "M1", GroomingStage.TRUST, AnnotationLabel.ABSENT, 0.15, group_id="G2"),
        # Cluster G3: mixed
        _sample("C4", "M1", GroomingStage.TRUST, AnnotationLabel.PRESENT, 0.4, group_id="G3"),
        _sample("C4", "M2", GroomingStage.TRUST, AnnotationLabel.ABSENT, 0.7, group_id="G3"),
    ]

    r1 = evaluate_stage_samples(samples, GroomingStage.TRUST, n_bootstrap=200, random_seed=42)
    r2 = evaluate_stage_samples(samples, GroomingStage.TRUST, n_bootstrap=200, random_seed=42)

    assert r1.bootstrap_cis == r2.bootstrap_cis
    f1_ci = r1.bootstrap_cis["f1"]
    assert f1_ci.method == "cluster_percentile_bootstrap"
    assert f1_ci.resample_unit == "group_or_conversation"
    assert f1_ci.total_draws == 200
    assert f1_ci.valid_draws > 0
    assert f1_ci.lower is not None and f1_ci.upper is not None
    assert f1_ci.lower <= r1.f1 <= f1_ci.upper


def test_ece_calculation_and_invalid_probability_rejection() -> None:
    # 4 items in 2 equal-width bins: [0, 0.5) and [0.5, 1.0]
    # Bin 0: (p=0.1, y=0), (p=0.3, y=0) -> conf=0.2, acc=0.0 -> diff=0.2
    # Bin 1: (p=0.6, y=1), (p=0.8, y=1) -> conf=0.7, acc=1.0 -> diff=0.3
    # ECE = 0.5*0.2 + 0.5*0.3 = 0.25
    ece = compute_ece([0, 0, 1, 1], [0.1, 0.3, 0.6, 0.8], n_bins=2)
    assert math.isclose(ece, 0.25, rel_tol=1e-12)

    # Exact boundary probabilities 0.0 and 1.0 with default n_bins=10 -> perfectly calibrated 0.0
    assert compute_ece([0, 1], [0.0, 1.0]) == 0.0

    with pytest.raises(ValueError, match="Invalid probability"):
        compute_ece([1], [1.2])
    with pytest.raises(ValueError, match="Invalid probability"):
        compute_ece([0], [float("nan")])
    with pytest.raises(ValueError, match="Invalid probability"):
        compute_ece([0], [float("inf")])
    with pytest.raises(ValueError, match="Invalid probability"):
        compute_ece([0], [float("-inf")])
    with pytest.raises(ValueError, match="numeric"):
        compute_ece([1], [True])  # type: ignore[list-item]


def test_bootstrap_single_valid_draw_returns_undefined_and_preserves_intact_clusters(monkeypatch) -> None:
    import ml.eval.metrics as metrics_mod

    samples = [
        # Cluster G1 has two correlated messages in TRUST (p=0.9 present, p=0.2 absent)
        _sample("C1", "M1", GroomingStage.TRUST, AnnotationLabel.PRESENT, 0.9, group_id="G1"),
        _sample("C1", "M2", GroomingStage.TRUST, AnnotationLabel.ABSENT, 0.2, group_id="G1"),
        # Cluster G2 has only absent in TRUST
        _sample("C2", "M1", GroomingStage.TRUST, AnnotationLabel.ABSENT, 0.1, group_id="G2"),
    ]

    # Force 3 draws: [G2, G2] (undefined recall/f1), [G2, G2] (undefined), [G1, G2] (only 1 valid draw!)
    with monkeypatch.context() as mp:
        seq_iter = iter([["G2", "G2"], ["G2", "G2"], ["G1", "G2"]])
        mp.setattr(metrics_mod.random.Random, "choices", lambda self, keys, k: next(seq_iter))
        r = evaluate_stage_samples(samples, GroomingStage.TRUST, threshold=0.5, n_bootstrap=3, random_seed=42)
    assert r.f1 == 1.0
    assert r.bootstrap_cis["f1"].valid_draws == 1
    assert r.bootstrap_cis["f1"].lower is None
    assert r.bootstrap_cis["f1"].upper is None

    # Verify intact cluster resampling: when both messages of G1 are pulled together with 2 draws,
    # both draws have full [G1, G1] (2 positives, 2 negatives), never split!
    seen_counts: list[int] = []
    orig_stats = metrics_mod._binary_classification_stats

    def spy_stats(drawn, thresh):
        res = orig_stats(drawn, thresh)
        seen_counts.append(int(res["eligible_count"]))
        return res

    monkeypatch.setattr(metrics_mod, "_binary_classification_stats", spy_stats)
    evaluate_stage_samples(samples, GroomingStage.TRUST, threshold=0.5, n_bootstrap=5, random_seed=7)
    # G1 contributes 2 samples, G2 contributes 1 sample -> 2-cluster draw must total 2, 3, or 4 samples
    assert all(cnt in (2, 3, 4) for cnt in seen_counts)


def test_macro_f1_bootstrap_requires_all_eligible_stages_in_draw(monkeypatch) -> None:
    import itertools
    import ml.eval.metrics as metrics_mod

    # Stage TRUST is positive in G1, Stage SECRECY is positive in G2; both stages eligible in observed macro_f1.
    samples = [
        _sample("C1", "M1", GroomingStage.TRUST, AnnotationLabel.PRESENT, 0.9, group_id="G1"),
        _sample("C1", "M2", GroomingStage.TRUST, AnnotationLabel.ABSENT, 0.1, group_id="G1"),
        _sample("C1", "M3", GroomingStage.SECRECY, AnnotationLabel.ABSENT, 0.1, group_id="G1"),
        _sample("C2", "M1", GroomingStage.SECRECY, AnnotationLabel.PRESENT, 0.9, group_id="G2"),
        _sample("C2", "M2", GroomingStage.SECRECY, AnnotationLabel.ABSENT, 0.1, group_id="G2"),
        _sample("C2", "M3", GroomingStage.TRUST, AnnotationLabel.ABSENT, 0.1, group_id="G2"),
    ]
    # Cycle the 4-draw pattern so each 4-draw loop (including macro_f1) sees:
    # [G1, G1] (missing SECRECY pos -> invalid), [G2, G2] (missing TRUST pos -> invalid), [G1, G2], [G1, G2] -> 2 valid draws!
    draws = itertools.cycle([["G1", "G1"], ["G2", "G2"], ["G1", "G2"], ["G1", "G2"]])
    monkeypatch.setattr(metrics_mod.random.Random, "choices", lambda self, keys, k: next(draws))

    summary = evaluate_predictions(samples, n_bootstrap=4, random_seed=42)
    assert summary.macro_f1 == 1.0
    assert summary.macro_f1_eligible_stages == [GroomingStage.TRUST, GroomingStage.SECRECY]
    assert summary.macro_f1_bootstrap_ci.total_draws == 4
    assert summary.macro_f1_bootstrap_ci.valid_draws == 2
    assert summary.macro_f1_bootstrap_ci.lower == 1.0
    assert summary.macro_f1_bootstrap_ci.upper == 1.0


def test_result_json_serialization_contains_no_evidence_text_or_pii(tmp_path) -> None:
    from pathlib import Path

    samples = [
        _sample("C1", "M1", GroomingStage.TRUST, AnnotationLabel.PRESENT, 0.9),
        _sample("C2", "M1", GroomingStage.TRUST, AnnotationLabel.ABSENT, 0.1, is_hard_negative=True),
    ]
    summary = evaluate_predictions(samples, n_bootstrap=20, random_seed=42)
    artifact = build_evaluation_result(
        baseline_name="test-baseline_v1.0",
        dataset_id="SYNTHETIC_TOY",
        manifest_content_sha256="a" * 64,
        split_evaluated="dev",
        thresholds_used={s: 0.5 for s in GroomingStage},
        evaluation=summary,
        model_metadata={"model_type": "toy_check", "nested": [{"k": "ok_meta"}]},
    )
    out_file = save_evaluation_result(
        artifact,
        output_path=Path("sub/toy_result.json"),
        results_dir=tmp_path,
    )
    assert DEFAULT_RESULTS_DIR.name == "results"
    assert out_file.exists()
    assert out_file.resolve().is_relative_to(tmp_path.resolve())

    # No-overwrite fail-closed check
    with pytest.raises(FileExistsError):
        save_evaluation_result(
            artifact,
            output_path=Path("sub/toy_result.json"),
            results_dir=tmp_path,
        )

    loaded = json.loads(out_file.read_text(encoding="utf-8"))
    assert loaded["baseline_name"] == "test-baseline_v1.0"
    assert loaded["manifest_content_sha256"] == "a" * 64
    assert "text_original" not in json.dumps(loaded)
    assert "notes" not in json.dumps(loaded)

    # Top-level and deeply nested forbidden keys rejected (including inside lists)
    with pytest.raises(ValueError, match="forbidden key"):
        build_evaluation_result(
            baseline_name="bad",
            dataset_id="SYNTHETIC_TOY",
            split_evaluated="dev",
            thresholds_used={s: 0.5 for s in GroomingStage},
            evaluation=summary,
            model_metadata={"outer": [{"text_original": "SHOULD_NOT_SERIALIZE"}]},
        )

    # Unsafe baseline_name and escaping output_path rejected
    for bad_name in ("../escape", "dir/name", "dir\\name", ".hidden", ""):
        with pytest.raises(ValueError, match="Unsafe baseline_name"):
            build_evaluation_result(
                baseline_name=bad_name,
                dataset_id="SYNTHETIC_TOY",
                split_evaluated="dev",
                thresholds_used={s: 0.5 for s in GroomingStage},
                evaluation=summary,
            )

    with pytest.raises(ValueError, match="traversal"):
        save_evaluation_result(artifact, output_path=Path("../outside.json"), results_dir=tmp_path)
    with pytest.raises(ValueError, match="escapes configured results_dir"):
        save_evaluation_result(artifact, output_path=tmp_path.parent / "outside_abs.json", results_dir=tmp_path)
