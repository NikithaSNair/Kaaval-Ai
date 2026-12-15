"""Focused D3 tests for LexiconBaseline, TfidfLogisticBaseline, and D2 data consumption."""

from datetime import datetime, timezone
import json

import pytest

from ml.data.export import (
    DatasetKind,
    ExportAuthorization,
    ExportedConversationRecord,
    export_dataset,
)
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
from ml.eval.metrics import evaluate_predictions
from ml.train.baselines import (
    LexiconBaseline,
    TfidfLogisticBaseline,
    load_exported_manifest,
    load_exported_partition,
)


NOW = datetime.now(timezone.utc)


def _msg(mid: str, content: str, *, speaker: str | None = "ACTOR_A", is_system: bool = False):
    return MessageRecord(
        message_id=mid,
        speaker_id=None if is_system else speaker,
        content=content,
        is_system=is_system,
    )


def _sub(
    conv: ConversationRecord,
    annotator_id: str,
    overrides: dict[tuple[str, GroomingStage], tuple[AnnotationLabel, UnknownReason | None]] | None = None,
) -> AnnotatorSubmission:
    overrides = overrides or {}
    anns: list[MessageStageAnnotation] = []
    for msg in conv.messages:
        if msg.is_system:
            continue
        is_target = msg.speaker_id == conv.target_actor_id
        for stage in GroomingStage:
            if not is_target:
                anns.append(
                    MessageStageAnnotation(
                        message_id=msg.message_id,
                        stage=stage,
                        label=AnnotationLabel.NOT_APPLICABLE,
                    )
                )
            elif (msg.message_id, stage) in overrides:
                lbl, reason = overrides[(msg.message_id, stage)]
                anns.append(
                    MessageStageAnnotation(
                        message_id=msg.message_id,
                        stage=stage,
                        label=lbl,
                        unknown_reason=reason,
                    )
                )
            else:
                anns.append(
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
        annotations=anns,
    )


def _build_neutral_exported_dataset(export_dir):
    # Strictly neutral placeholder tokens only (no realistic conversation content).
    c_tr1 = ConversationRecord(
        conversation_id="TR_1",
        target_actor_id="ACTOR_A",
        messages=[
            _msg("SYS_1", "SYS_EVENT_NEUTRAL", is_system=True),
            _msg("M1", "TOK_ALPHA TOK_BETA PLACEHOLDER_POS_TRUST_01"),
            _msg("M2", "TOK_GAMMA TOK_DELTA PLACEHOLDER_NEG_TRUST_02"),
            _msg("M3", "TOK_UNKNOWN_CASE PLACEHOLDER_AMBIGUOUS_03"),
            _msg("M4", "TOK_NON_TARGET_MSG PLACEHOLDER_REPLY_04", speaker="ACTOR_B"),
        ],
    )
    c_tr2 = ConversationRecord(
        conversation_id="TR_2",
        target_actor_id="ACTOR_A",
        messages=[
            _msg("M1", "TOK_ALPHA TOK_POS_TWO PLACEHOLDER_POS_TRUST_05"),
            _msg("M2", "TOK_GAMMA TOK_NEG_TWO PLACEHOLDER_NEG_TRUST_06"),
        ],
    )
    c_dev = ConversationRecord(
        conversation_id="DV_1",
        target_actor_id="ACTOR_A",
        messages=[
            _msg("M1", "TOK_ALPHA PLACEHOLDER_DEV_POS_01"),
            _msg("M2", "TOK_GAMMA PLACEHOLDER_DEV_NEG_02"),
        ],
    )
    c_tst = ConversationRecord(
        conversation_id="TS_1",
        target_actor_id="ACTOR_A",
        messages=[
            _msg("M1", "TOK_ALPHA PLACEHOLDER_TEST_POS_01"),
            _msg("M2", "TOK_GAMMA PLACEHOLDER_TEST_NEG_02"),
        ],
    )

    subs = [
        _sub(
            c_tr1,
            "ANN1",
            {
                ("M1", GroomingStage.TRUST): (AnnotationLabel.PRESENT, None),
                ("M3", GroomingStage.TRUST): (AnnotationLabel.UNKNOWN, UnknownReason.AMBIGUOUS_CONTEXT),
                # Leave SECRECY single-class (all absent) across train intentionally!
            },
        ),
        _sub(
            c_tr2,
            "ANN1",
            {
                ("M1", GroomingStage.TRUST): (AnnotationLabel.PRESENT, None),
            },
        ),
        _sub(c_dev, "ANN1", {("M1", GroomingStage.TRUST): (AnnotationLabel.PRESENT, None)}),
        _sub(c_dev, "ANN2", {("M1", GroomingStage.TRUST): (AnnotationLabel.PRESENT, None)}),
        _sub(c_tst, "ANN1", {("M1", GroomingStage.TRUST): (AnnotationLabel.PRESENT, None)}),
        _sub(c_tst, "ANN2", {("M1", GroomingStage.TRUST): (AnnotationLabel.PRESENT, None)}),
    ]
    splits = {"TR_1": "train", "TR_2": "train", "DV_1": "dev", "TS_1": "test"}

    export_dataset(
        [c_tr1, c_tr2, c_dev, c_tst],
        subs,
        [],
        splits,
        export_dir,
        authorization=ExportAuthorization(dataset_kind=DatasetKind.SYNTHETIC),
    )


def test_keyword_lexicon_loading_schema_and_deterministic_scoring(tmp_path) -> None:
    lex_path = tmp_path / "lexicon.json"
    # Missing isolation/secrecy/sexualization/coercion stages intentionally -> safe 0.0 handling!
    lex_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "case_sensitive": False,
                "whole_word": True,
                "score_scale": 1.0,
                "stages": {
                    "trust": {
                        "terms": [
                            {"pattern": "TOK_ALPHA", "weight": 1.5},
                            {"pattern": "TOK_SUBSTR", "weight": 1.0},
                        ],
                        "threshold": 1.5,
                    }
                },
            }
        ),
        encoding="utf-8",
    )

    baseline = LexiconBaseline.from_json_file(lex_path)

    # Distinct raw score, heuristic probability, and prediction
    score_pos, prob_pos, pred_pos = baseline.score_text("prefix tok_alpha suffix", GroomingStage.TRUST)
    assert score_pos == 1.5
    assert prob_pos == 0.5
    assert pred_pos is True

    # Whole-word check prevents partial token matches
    score_partial, prob_partial, pred_partial = baseline.score_text("TOK_SUBSTR_LONG", GroomingStage.TRUST)
    assert score_partial == 0.0
    assert prob_partial == 0.0
    assert pred_partial is False

    # Missing stage in lexicon JSON handles cleanly without crashing
    score_missing, prob_missing, pred_missing = baseline.score_text("tok_alpha", GroomingStage.SECRECY)
    assert (score_missing, prob_missing, pred_missing) == (0.0, 0.0, False)

    # Invalid lexicon schema fails fast
    bad_lex = tmp_path / "bad_lexicon.json"
    bad_lex.write_text(json.dumps({"stages": {"unknown_stage": {}}}), encoding="utf-8")
    with pytest.raises(Exception):
        LexiconBaseline.from_json_file(bad_lex)


def test_tfidf_logistic_trains_on_train_only_and_prevents_leakage(tmp_path) -> None:
    export_dir = tmp_path / "d2_export"
    _build_neutral_exported_dataset(export_dir)

    manifest = load_exported_manifest(export_dir)
    assert manifest is not None
    train_convs = load_exported_partition(export_dir, "train")
    dev_convs = load_exported_partition(export_dir, "dev")
    test_convs = load_exported_partition(export_dir, "test")

    clf = TfidfLogisticBaseline(min_df=1, max_features=200, l2_reg=0.1, max_iter=300)

    # Leakage guards: never fit on dev/test, never tune thresholds on test!
    with pytest.raises(ValueError, match="Data leakage blocked"):
        clf.fit(dev_convs)
    with pytest.raises(ValueError, match="Data leakage blocked"):
        clf.fit(test_convs)

    clf.fit(train_convs)

    # TRUST had 2 present, 2 absent, 1 unknown excluded, 2 non-target excluded (note TR_2 M2 + TR_1 M2)
    trust_status = clf.stage_statuses[GroomingStage.TRUST]
    assert trust_status.status == "fitted"
    assert trust_status.train_positive_count == 2
    assert trust_status.train_negative_count == 2
    assert trust_status.excluded_unknown_count == 1
    assert trust_status.excluded_not_applicable_count == 1

    # Vocabulary must NOT contain tokens exclusive to dev/test!
    assert "placeholder_test_pos_01" not in clf._models[GroomingStage.TRUST].vocab
    assert "placeholder_dev_pos_01" not in clf._models[GroomingStage.TRUST].vocab

    # Single-class stages (SECRECY has only ABSENT in train) are marked skipped cleanly
    secrecy_status = clf.stage_statuses[GroomingStage.SECRECY]
    assert secrecy_status.status == "skipped_single_class"
    with pytest.raises(ValueError, match="skipped_single_class"):
        clf.predict_stage_proba(["TOK_ALPHA"], GroomingStage.SECRECY)

    # Threshold tuning rejects test partition, succeeds on dev partition
    with pytest.raises(ValueError, match="Data leakage blocked"):
        clf.select_thresholds_on_dev(test_convs)
    tuned = clf.select_thresholds_on_dev(dev_convs)
    assert GroomingStage.TRUST in tuned

    # Predict and evaluate on test partition cleanly (including explicit hard negative check)
    test_samples = clf.predict_conversations(
        test_convs,
        hard_negative_ids={("TS_1", "M2")},
    )
    summary = evaluate_predictions(test_samples, thresholds=clf.thresholds, n_bootstrap=20, random_seed=42)
    assert summary.stages[GroomingStage.TRUST].eligible_count == 2
    assert summary.stages[GroomingStage.TRUST].hard_negative_count == 1
    assert summary.stages[GroomingStage.SECRECY].total_samples == 0
    assert GroomingStage.SECRECY in summary.macro_f1_excluded_stages


def test_lexicon_baseline_evaluates_exported_d2_conversations(tmp_path) -> None:
    export_dir = tmp_path / "d2_export_lex"
    _build_neutral_exported_dataset(export_dir)
    test_convs = load_exported_partition(export_dir, "test")

    lex_path = tmp_path / "lex.json"
    lex_path.write_text(
        json.dumps(
            {
                "schema_version": "1.0",
                "stages": {
                    "trust": {
                        "terms": [{"pattern": "TOK_ALPHA", "weight": 1.0}],
                        "threshold": 1.0,
                    }
                },
            }
        ),
        encoding="utf-8",
    )
    lex = LexiconBaseline.from_json_file(lex_path)
    samples = lex.predict_conversations(test_convs, hard_negative_ids={("TS_1", "M2")})
    assert all(isinstance(c, ExportedConversationRecord) for c in test_convs)

    summary = evaluate_predictions(samples, n_bootstrap=10, random_seed=42)
    trust = summary.stages[GroomingStage.TRUST]
    assert trust.f1 == 1.0
    assert trust.threshold is None
    assert trust.threshold_mode == "precomputed_raw_score"
    assert trust.hard_negative_count == 1
    assert trust.hard_negative_fpr == 0.0

    # Refuses silently reinterpreting raw-score lexicon decisions as probability thresholds.
    with pytest.raises(ValueError, match="raw-score precomputed"):
        evaluate_predictions(samples, thresholds={GroomingStage.TRUST: 0.8}, n_bootstrap=0)

    # Raw-score threshold override on lexicon baseline works directly (threshold=2.0 -> score 1.0 fails!).
    strict_samples = lex.predict_conversations(
        test_convs,
        thresholds={GroomingStage.TRUST: 2.0},
        hard_negative_ids={("TS_1", "M2")},
    )
    strict_summary = evaluate_predictions(strict_samples, n_bootstrap=0)
    assert strict_summary.stages[GroomingStage.TRUST].tp == 0
    assert strict_summary.stages[GroomingStage.TRUST].fn == 1


def test_tfidf_threshold_override_ranking_and_convergence_reporting(tmp_path) -> None:
    export_dir = tmp_path / "d2_export_conv"
    _build_neutral_exported_dataset(export_dir)
    train_convs = load_exported_partition(export_dir, "train")
    test_convs = load_exported_partition(export_dir, "test")

    clf = TfidfLogisticBaseline(min_df=1, max_features=200, l2_reg=0.1, max_iter=300, tol=1e-6)
    clf.fit(train_convs)

    trust_status = clf.stage_statuses[GroomingStage.TRUST]
    assert trust_status.status == "fitted"
    assert trust_status.converged is True
    assert trust_status.n_iter >= 1

    secrecy_status = clf.stage_statuses[GroomingStage.SECRECY]
    assert secrecy_status.status == "skipped_single_class"
    assert secrecy_status.converged is None
    assert secrecy_status.n_iter == 0

    # Sensible probability ranking: TOK_ALPHA pos > TOK_GAMMA neg
    probs = clf.predict_stage_proba(["TOK_ALPHA PLACEHOLDER", "TOK_GAMMA PLACEHOLDER"], GroomingStage.TRUST)
    assert probs[0] > probs[1]

    # Explicit threshold override in evaluate_predictions MUST override default `predicted` on TF-IDF samples.
    samples_default = clf.predict_conversations(test_convs, hard_negative_ids={("TS_1", "M2")})
    # Raise threshold above max predicted prob -> TP becomes 0 cleanly!
    high_thresh = min(1.0, max(s.probability for s in samples_default) + 0.01)
    override_summary = evaluate_predictions(
        samples_default,
        thresholds={GroomingStage.TRUST: high_thresh},
        n_bootstrap=0,
    )
    trust_report = override_summary.stages[GroomingStage.TRUST]
    assert trust_report.threshold == high_thresh
    assert trust_report.threshold_mode == "probability"
    assert trust_report.tp == 0
    assert trust_report.fn == 1
    assert trust_report.hard_negative_fpr == 0.0

    # Constrained iteration limit stops cleanly with converged=False and n_iter == max_iter.
    clf_unconv = TfidfLogisticBaseline(min_df=1, max_features=200, l2_reg=0.1, max_iter=1, tol=1e-9)
    clf_unconv.fit(train_convs)
    unconv_status = clf_unconv.stage_statuses[GroomingStage.TRUST]
    assert unconv_status.status == "fitted"
    assert unconv_status.converged is False
    assert unconv_status.n_iter == 1


def test_finite_validation_and_lexicon_case_punctuation_modes(tmp_path) -> None:
    from ml.train.baselines import LexiconSchema, LexiconTerm, StageLexiconConfig
    from pydantic import ValidationError

    # Finite bounds on LexiconTerm.weight, StageLexiconConfig.threshold, and l2_reg
    for bad in (float("nan"), float("inf"), float("-inf")):
        with pytest.raises(ValidationError):
            LexiconTerm(pattern="TOK", weight=bad)
        with pytest.raises(ValidationError):
            StageLexiconConfig(terms=[], threshold=bad)
        with pytest.raises(ValueError, match="finite"):
            TfidfLogisticBaseline(l2_reg=bad)

    # Valid boundaries
    assert LexiconTerm(pattern="TOK", weight=0.001).weight == 0.001
    assert StageLexiconConfig(terms=[], threshold=0.0).threshold == 0.0
    assert TfidfLogisticBaseline(l2_reg=0.01).l2_reg == 0.01

    # case_sensitive=True, whole_word=False, and punctuation-containing pattern
    lex = LexiconSchema(
        case_sensitive=True,
        whole_word=False,
        stages={
            GroomingStage.ISOLATION: StageLexiconConfig(
                terms=[LexiconTerm(pattern="TOK-A/B!", weight=2.0)],
                threshold=2.0,
            )
        },
    )
    baseline = LexiconBaseline(lex)
    assert baseline.score_text("prefixTOK-A/B!suffix", GroomingStage.ISOLATION)[2] is True
    assert baseline.score_text("prefixtok-a/b!suffix", GroomingStage.ISOLATION)[2] is False
