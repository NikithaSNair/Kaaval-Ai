"""Validate KAAVAL-AI D4 LID JSONL datasets (`train`, `dev`, `test`).

Checks:
- Schema and strict label validation via `LidWordRecord`
- Token/label alignment (counts match, no empty tokens)
- Malayalam Unicode NFC and script-vs-label consistency flags
- Punctuation-vs-label consistency flags
- Duplicate sentences within each split AND cross-split leakage
- Per-split and total label distribution (flags missing classes)
"""

from __future__ import annotations

import argparse
from collections import Counter
import hashlib
import json
from pathlib import Path
import re
import unicodedata

from ml.train.lid_train import LID_LABELS, LidWordRecord

MALAYALAM_SCRIPT_RE = re.compile(r"[\u0D00-\u0D7F]")


def _is_pure_punctuation(token: str) -> bool:
    return bool(token) and all(unicodedata.category(ch).startswith("P") for ch in token)


def _sentence_signature(tokens: list[str]) -> str:
    normalized = " ".join(tok.lower() for tok in tokens)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def validate_lid_splits(
    data_dir: Path,
    *,
    splits: tuple[str, ...] = ("train", "dev", "test"),
    output_report: Path | None = None,
) -> dict[str, object]:
    split_stats: dict[str, dict[str, object]] = {}
    errors: list[dict[str, object]] = []
    warnings: list[dict[str, object]] = []
    total_label_counts: Counter[str] = Counter()
    seen_ids_global: dict[str, str] = {}
    signatures_by_split: dict[str, set[str]] = {}
    non_nfc_tokens = 0
    script_mismatches = 0
    punct_mismatches = 0

    for split in splits:
        path = data_dir / f"{split}.jsonl"
        if not path.exists():
            errors.append({"split": split, "error": f"missing_file:{path}"})
            signatures_by_split[split] = set()
            continue

        label_counts: Counter[str] = Counter()
        sigs_seen: set[str] = set()
        within_split_dups = 0
        valid_sentences = 0
        token_total = 0

        with path.open("r", encoding="utf-8") as handle:
            for line_no, raw_line in enumerate(handle, start=1):
                stripped = raw_line.strip()
                if not stripped:
                    continue
                try:
                    payload = json.loads(stripped)
                    rec = LidWordRecord.model_validate(payload)
                except Exception as exc:
                    errors.append(
                        {"split": split, "line": line_no, "error": f"invalid_record:{exc}"}
                    )
                    continue

                if rec.sentence_id is not None:
                    if rec.sentence_id in seen_ids_global:
                        errors.append(
                            {
                                "split": split,
                                "line": line_no,
                                "sentence_id": rec.sentence_id,
                                "error": f"duplicate_sentence_id_already_in:{seen_ids_global[rec.sentence_id]}",
                            }
                        )
                    else:
                        seen_ids_global[rec.sentence_id] = split

                sig = _sentence_signature(rec.tokens)
                if sig in sigs_seen:
                    within_split_dups += 1
                sigs_seen.add(sig)

                for tok, lbl in zip(rec.tokens, rec.labels):
                    if tok != unicodedata.normalize("NFC", tok):
                        non_nfc_tokens += 1
                    has_ml = bool(MALAYALAM_SCRIPT_RE.search(tok))
                    is_punct = _is_pure_punctuation(tok)

                    if has_ml and lbl in ("EN", "MANGLISH"):
                        script_mismatches += 1
                        if len(warnings) < 50:
                            warnings.append(
                                {
                                    "split": split,
                                    "sentence_id": rec.sentence_id,
                                    "token": tok,
                                    "label": lbl,
                                    "warning": "malayalam_unicode_labeled_as_latin",
                                }
                            )
                    if (not has_ml) and lbl == "ML_SCRIPT":
                        script_mismatches += 1
                        if len(warnings) < 50:
                            warnings.append(
                                {
                                    "split": split,
                                    "sentence_id": rec.sentence_id,
                                    "token": tok,
                                    "label": lbl,
                                    "warning": "ml_script_label_without_malayalam_unicode",
                                }
                            )
                    if is_punct and lbl != "PUNCT":
                        punct_mismatches += 1
                        if len(warnings) < 50:
                            warnings.append(
                                {
                                    "split": split,
                                    "sentence_id": rec.sentence_id,
                                    "token": tok,
                                    "label": lbl,
                                    "warning": "pure_punctuation_not_labeled_punct",
                                }
                            )

                valid_sentences += 1
                token_total += len(rec.tokens)
                label_counts.update(rec.labels)
                total_label_counts.update(rec.labels)

        signatures_by_split[split] = sigs_seen
        split_stats[split] = {
            "sentences": valid_sentences,
            "tokens": token_total,
            "within_split_exact_duplicates": within_split_dups,
            "label_counts": {lbl: label_counts.get(lbl, 0) for lbl in LID_LABELS},
        }

    cross_split_leakage: dict[str, int] = {}
    for i, left in enumerate(splits):
        for right in splits[i + 1 :]:
            overlap = len(signatures_by_split.get(left, set()) & signatures_by_split.get(right, set()))
            cross_split_leakage[f"{left}_vs_{right}"] = overlap
            if overlap > 0:
                errors.append(
                    {
                        "error": "cross_split_exact_duplicate_leakage",
                        "pair": f"{left}_vs_{right}",
                        "overlap_sentences": overlap,
                    }
                )

    missing_classes = [lbl for lbl in LID_LABELS if total_label_counts.get(lbl, 0) == 0]
    if missing_classes:
        warnings.append(
            {
                "warning": "missing_d4_label_classes",
                "missing_classes": missing_classes,
            }
        )

    report = {
        "data_dir": str(data_dir),
        "valid": len(errors) == 0,
        "error_count": len(errors),
        "warning_count": len(warnings),
        "errors": errors,
        "warnings_sample": warnings,
        "non_nfc_tokens": non_nfc_tokens,
        "script_label_mismatch_count": script_mismatches,
        "punct_label_mismatch_count": punct_mismatches,
        "cross_split_exact_duplicate_leakage": cross_split_leakage,
        "missing_classes": missing_classes,
        "total_label_counts": {lbl: total_label_counts.get(lbl, 0) for lbl in LID_LABELS},
        "splits": split_stats,
    }

    if output_report is not None:
        output_report.parent.mkdir(parents=True, exist_ok=True)
        output_report.write_text(
            json.dumps(report, indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
    return report


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Validate D4 LID JSONL splits.")
    parser.add_argument("--data-dir", type=Path, default=Path("data/lid/mapped"))
    parser.add_argument(
        "--output-report",
        type=Path,
        default=Path("data/lid/mapped/validation_report.json"),
    )
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    report = validate_lid_splits(args.data_dir, output_report=args.output_report)
    print(json.dumps(report, indent=2, ensure_ascii=False))
    return 0 if report["valid"] else 1


if __name__ == "__main__":
    raise SystemExit(main())