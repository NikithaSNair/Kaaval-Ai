"""Automated D4 readiness tests for KAAVAL-AI LID resources, mapping, validation,
Character N-gram Naive Bayes baseline, and Kaggle wrapper."""

from __future__ import annotations

import csv
import json
from pathlib import Path
import re
import unicodedata

import pytest

from ml.data.lid_map import map_wollai_csv
from ml.data.lid_validate import validate_lid_splits
from ml.notebooks.lid_kaggle import (
    build_kaggle_config,
    discover_kaggle_dataset_dir,
    run_kaggle_lid,
)
from ml.train.lid_train import (
    CharNgramNaiveBayesLID,
    DEFAULT_CONFIG_PATH,
    LID_LABELS,
    LID_LABEL_TO_ID,
    LidWordRecord,
    align_labels_with_word_ids,
    compute_lid_metrics,
    load_lid_config,
)

REPO_ROOT = Path(__file__).resolve().parent.parent.parent
LEXICON_PATH = REPO_ROOT / "ml" / "resources" / "manglish_neutral.json"
FIXTURES_PATH = REPO_ROOT / "ml" / "tests" / "fixtures" / "lid_neutral_fixtures.json"
MALAYALAM_RE = re.compile(r"[\u0D00-\u0D7F]")


def test_manglish_neutral_lexicon_structure_and_unicode() -> None:
    data = json.loads(LEXICON_PATH.read_text(encoding="utf-8"))
    assert data["schema_version"] == "1.0"
    assert data["human_verified"] is False
    categories = set(data["categories"])
    assert len(categories) == 9

    seen_ids: set[str] = set()
    seen_categories: set[str] = set()
    variant_to_id: dict[str, str] = {}

    for entry in data["entries"]:
        eid = entry["id"]
        assert eid not in seen_ids, f"Duplicate lexicon ID: {eid}"
        seen_ids.add(eid)

        assert entry["category"] in categories
        seen_categories.add(entry["category"])

        canonical = entry["canonical"]
        assert canonical and canonical == canonical.lower()
        variants = entry["variants"]
        assert isinstance(variants, list) and len(variants) >= 1
        assert canonical in variants
        assert len(variants) == len(set(variants)), f"Duplicate variant inside {eid}"

        for v in variants:
            assert v == v.lower() and v.strip() == v
            assert v not in variant_to_id, f"Variant {v!r} duplicated in {eid} and {variant_to_id[v]}"
            variant_to_id[v] = eid

        ml_text = entry["malayalam_script"]
        assert MALAYALAM_RE.search(ml_text), f"Missing Malayalam Unicode in {eid}"
        assert ml_text == unicodedata.normalize("NFC", ml_text), f"Non-NFC Malayalam in {eid}"
        assert entry["english_gloss"].strip()
        assert entry["needs_native_speaker_review"] is True

    assert seen_categories == categories


def test_neutral_lid_fixtures_alignment_and_categories() -> None:
    data = json.loads(FIXTURES_PATH.read_text(encoding="utf-8"))
    assert data["contains_real_messages"] is False
    assert data["contains_grooming_content"] is False
    assert tuple(data["d4_labels"]) == LID_LABELS

    expected_categories = {
        "english",
        "malayalam_script",
        "manglish",
        "mixed_en_manglish",
        "mixed_ml_script_en",
        "ambiguous_romanized",
    }
    seen_ids: set[str] = set()
    seen_categories: set[str] = set()

    for fix in data["fixtures"]:
        tid = fix["test_id"]
        assert tid not in seen_ids
        seen_ids.add(tid)
        seen_categories.add(fix["category"])
        assert fix["original_text"].strip()
        assert isinstance(fix["tokens"], list) and len(fix["tokens"]) >= 1
        assert fix["reason"].strip()

        labels = fix["expected_token_labels"]
        if fix["is_ambiguous"]:
            assert labels is None, (
                f"{tid}: ambiguous fixture must have null expected_token_labels"
            )
        else:
            assert isinstance(labels, list), (
                f"{tid}: non-ambiguous fixture must define expected_token_labels"
            )
            assert len(labels) == len(fix["tokens"])
            for lbl in labels:
                assert lbl in LID_LABELS

    assert seen_categories == expected_categories

    by_id = {fix["test_id"]: fix for fix in data["fixtures"]}
    assert by_id["LID-FIX-009"]["is_ambiguous"] is True
    assert by_id["LID-FIX-009"]["expected_token_labels"] is None  


def test_lid_map_and_validate_prevent_mix_guessing_and_leakage(tmp_path: Path) -> None:
    raw_csv = tmp_path / "sample.csv"
    rows = [
        ("Sentence: 1", "Today", "Eng"),
        ("Sentence: 1", "njan", "Mal"),
        ("Sentence: 1", "Kochi", "Othr"),
        ("", "", ""),
        ("Sentence: 2", "Today", "Eng"),
        ("Sentence: 2", "njan", "Mal"),
        ("Sentence: 2", "Kochi", "Othr"),
        ("", "", ""),
        ("Sentence: 3", "beachil", "Mix"),
        ("Sentence: 3", "pokum", "Mal"),
        ("", "", ""),
        ("Sentence: 4", "mazha", "Mal"),
        ("Sentence: 4", ".", "Eng"),
        ("", "", ""),
        ("Sentence: 5", "bus", "Eng"),
        ("Sentence: 5", "late", "Eng"),
        ("", "", ""),
        ("Sentence: 6", "chai", "Mal"),
        ("Sentence: 6", "ready", "Eng"),
    ]
    with raw_csv.open("w", encoding="utf-8", newline="") as handle:
        writer = csv.writer(handle)
        writer.writerow(["Sentence#", "Word", "Language"])
        writer.writerows(rows)

    out_dir = tmp_path / "mapped"
    summary = map_wollai_csv(raw_csv, out_dir, mix_policy="exclude_and_log", seed=42)
    assert summary["raw_sentences"] == 6
    assert summary["accepted_sentences"] == 5
    assert summary["excluded_mix_sentences_for_review"] == 1
    assert summary["exact_duplicate_sentences_in_accepted"] == 1
    assert summary["mapped_label_counts"]["PUNCT"] == 1

    mix_lines = (out_dir / "needs_review_mix.jsonl").read_text(encoding="utf-8").strip().splitlines()
    assert len(mix_lines) == 1
    assert "beachil" in mix_lines[0]

    report = validate_lid_splits(out_dir)
    assert report["valid"] is True
    assert report["error_count"] == 0
    assert all(v == 0 for v in report["cross_split_exact_duplicate_leakage"].values())
    assert "ML_SCRIPT" in report["missing_classes"]


def test_lid_validate_catches_leakage_and_script_mismatch(tmp_path: Path) -> None:
    (tmp_path / "train.jsonl").write_text(
        json.dumps({"tokens": ["ഇന്ന്", "rain"], "labels": ["MANGLISH", "EN"], "sentence_id": "S1"}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    (tmp_path / "dev.jsonl").write_text(
        json.dumps({"tokens": ["ഇന്ന്", "rain"], "labels": ["ML_SCRIPT", "EN"], "sentence_id": "S2"}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    (tmp_path / "test.jsonl").write_text(
        json.dumps({"tokens": ["hi"], "labels": ["INVALID"], "sentence_id": "S3"}, ensure_ascii=False)
        + "\n",
        encoding="utf-8",
    )
    report = validate_lid_splits(tmp_path)
    assert report["valid"] is False
    assert report["script_label_mismatch_count"] == 1
    assert report["cross_split_exact_duplicate_leakage"]["train_vs_dev"] == 1


def test_lid_config_alignment_metrics_and_naive_bayes_baseline() -> None:
    cfg = load_lid_config(DEFAULT_CONFIG_PATH)
    assert tuple(cfg.labels.names) == LID_LABELS
    assert cfg.labels.label_to_id == LID_LABEL_TO_ID
    assert cfg.labels.ignore_index == -100

    aligned_first = align_labels_with_word_ids(
        ["EN", "MANGLISH"],
        [None, 0, 0, 1, None],
        policy="first_subtoken_only",
    )
    assert aligned_first == [-100, 0, -100, 1, -100]

    aligned_all = align_labels_with_word_ids(
        ["EN", "MANGLISH"],
        [None, 0, 0, 1, None],
        policy="all_subtokens",
    )
    assert aligned_all == [-100, 0, 0, 1, -100]

    with pytest.raises(ValueError):
        LidWordRecord(tokens=["hello", "world"], labels=["EN"])

    metrics = compute_lid_metrics(["EN", "MANGLISH", "PUNCT"], ["EN", "MANGLISH", "PUNCT"])
    assert metrics["accuracy"] == 1.0
    assert metrics["macro_f1"] == 1.0

    train_recs = [
        LidWordRecord(tokens=["hello", "college", "morning", "train"], labels=["EN", "EN", "EN", "EN"]),
        LidWordRecord(tokens=["njan", "innu", "naale", "mazha"], labels=["MANGLISH", "MANGLISH", "MANGLISH", "MANGLISH"]),
        LidWordRecord(tokens=["ഇന്ന്", "മഴ", "ചായ"], labels=["ML_SCRIPT", "ML_SCRIPT", "ML_SCRIPT"]),
        LidWordRecord(tokens=[".", ",", "!"], labels=["PUNCT", "PUNCT", "PUNCT"]),
    ]
    dev_recs = [
        LidWordRecord(tokens=["morning", "njan", "മഴ", "."], labels=["EN", "MANGLISH", "ML_SCRIPT", "PUNCT"]),
    ]
    nb1 = CharNgramNaiveBayesLID().fit(train_recs)
    nb2 = CharNgramNaiveBayesLID().fit(train_recs)
    assert nb1.predict_records(dev_recs) == nb2.predict_records(dev_recs)
    assert nb1.predict_token("മഴ") == "ML_SCRIPT"
    assert nb1.evaluate(dev_recs)["total_tokens"] == 4


def test_kaggle_wrapper_discovery_errors_and_nb_execution(tmp_path: Path) -> None:
    empty_root = tmp_path / "empty_input"
    empty_root.mkdir()
    with pytest.raises(FileNotFoundError):
        discover_kaggle_dataset_dir(empty_root)

    input_root = tmp_path / "kaggle_input"
    ds_dir = input_root / "kaaval_lid_v1"
    ds_dir.mkdir(parents=True)
    sample = json.dumps({"tokens": ["college", "njan", "."], "labels": ["EN", "MANGLISH", "PUNCT"]}) + "\n"
    (ds_dir / "train.jsonl").write_text(sample, encoding="utf-8")
    (ds_dir / "dev.jsonl").write_text(sample, encoding="utf-8")

    working_root = tmp_path / "kaggle_working"
    cfg = build_kaggle_config(input_root=input_root, working_root=working_root)
    assert cfg.outputs.model_dir.endswith("models\\lid_muril") or cfg.outputs.model_dir.endswith("models/lid_muril")
    assert cfg.outputs.metrics_path.endswith("metrics.json")

    results = run_kaggle_lid(
        input_root=input_root,
        working_root=working_root,
        run_naive_bayes=True,
        run_muril=False,
    )
    assert "naive_bayes" in results
    assert (working_root / "naive_bayes_metrics.json").exists()

    # Multiple candidate dirs must raise RuntimeError rather than guessing
    ds_dir_2 = input_root / "kaaval_lid_v2"
    ds_dir_2.mkdir(parents=True)
    (ds_dir_2 / "train.jsonl").write_text(sample, encoding="utf-8")
    (ds_dir_2 / "dev.jsonl").write_text(sample, encoding="utf-8")
    with pytest.raises(RuntimeError):
        discover_kaggle_dataset_dir(input_root)