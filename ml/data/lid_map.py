"""Map licence-approved WoLLaI Mal-Eng CSV into KAAVAL-AI D4 LID JSONL format.

Preserves original tokens, sentence IDs, and CC BY 4.0 attribution.
Does NOT fabricate token labels for hybrid `Mix` tokens by default:
sentences containing `Mix` are written to `needs_review_mix.jsonl` for review.
"""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import csv
import hashlib
import json
from pathlib import Path
import random
import re
from typing import Literal
import unicodedata

from ml.train.lid_train import LID_LABELS, LidWordRecord

MALAYALAM_SCRIPT_RE = re.compile(r"[\u0D00-\u0D7F]")

WOLLAI_ATTRIBUTION = {
    "dataset_name": "WoLLaI Mal-Eng: Word Level Language Identification of Malayalam-English Code-Mixed Text",
    "version": "1",
    "published": "2024-01-15",
    "doi": "10.17632/tzrcrrwz4n.1",
    "url": "https://data.mendeley.com/datasets/tzrcrrwz4n/1",
    "license": "CC BY 4.0",
    "citation": (
        "CP, AFSAL; KS, Kuppusamy (2024), 'WoLLaI Mal-Eng: Word Level Language "
        "Identification of Malayalam-English Code-Mixed Text', Mendeley Data, V1, "
        "doi: 10.17632/tzrcrrwz4n.1"
    ),
}

MixPolicy = Literal["exclude_and_log", "other", "manglish"]


def _is_pure_punctuation(token: str) -> bool:
    return bool(token) and all(unicodedata.category(ch).startswith("P") for ch in token)


def _sentence_signature(tokens: list[str]) -> str:
    """Stable hash of normalized token sequence so exact duplicates stay in one split."""
    normalized = " ".join(tok.lower() for tok in tokens)
    return hashlib.sha256(normalized.encode("utf-8")).hexdigest()


def map_source_label(
    token: str,
    source_label: str,
    *,
    mix_policy: MixPolicy,
) -> tuple[str | None, str | None]:
    """Map one WoLLaI (token, label) pair to a D4 label.

    Returns (d4_label, reason_if_unmapped).
    """
    lbl = source_label.strip()
    if _is_pure_punctuation(token):
        return "PUNCT", None
    if lbl == "Eng":
        return "EN", None
    if lbl == "Mal":
        if MALAYALAM_SCRIPT_RE.search(token):
            return "ML_SCRIPT", None
        return "MANGLISH", None
    if lbl == "Othr":
        return "OTHER", None
    if lbl == "Mix":
        if mix_policy == "other":
            return "OTHER", None
        if mix_policy == "manglish":
            return "MANGLISH", None
        return None, "hybrid_mix_token_requires_review"
    return None, f"unsupported_source_label:{lbl!r}"


def map_wollai_csv(
    input_csv: Path,
    output_dir: Path,
    *,
    mix_policy: MixPolicy = "exclude_and_log",
    seed: int = 42,
    train_ratio: float = 0.70,
    dev_ratio: float = 0.15,
) -> dict[str, object]:
    if not input_csv.exists():
        raise FileNotFoundError(f"Input CSV not found: {input_csv}")
    if train_ratio <= 0 or dev_ratio <= 0 or (train_ratio + dev_ratio) >= 1.0:
        raise ValueError("train_ratio and dev_ratio must be > 0 and sum to < 1.0")

    output_dir.mkdir(parents=True, exist_ok=True)

    grouped: dict[str, list[tuple[str, str]]] = defaultdict(list)
    malformed_rows: list[dict[str, object]] = []
    source_label_counts: Counter[str] = Counter()
    blank_rows = 0

    with input_csv.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        expected_cols = {"Sentence#", "Word", "Language"}
        actual_cols = set(reader.fieldnames or [])
        if not expected_cols.issubset(actual_cols):
            raise ValueError(
                f"Expected columns {sorted(expected_cols)} in {input_csv}, got {reader.fieldnames}"
            )

        for line_no, row in enumerate(reader, start=2):
            sent_id = (row.get("Sentence#") or "").strip()
            word = (row.get("Word") or "").strip()
            lang = (row.get("Language") or "").strip()

            if not sent_id and not word and not lang:
                blank_rows += 1
                continue
            if not sent_id or not word or not lang:
                malformed_rows.append(
                    {"csv_line": line_no, "row": row, "reason": "missing_required_field"}
                )
                continue

            source_label_counts[lang] += 1
            grouped[sent_id].append((word, lang))

    accepted_records: list[LidWordRecord] = []
    review_mix_records: list[dict[str, object]] = []
    unsupported_records: list[dict[str, object]] = []
    mapped_label_counts: Counter[str] = Counter()
    duplicate_sentence_count = 0
    seen_signatures: set[str] = set()

    for sent_id, pairs in grouped.items():
        tokens = [w for w, _ in pairs]
        src_labels = [l for _, l in pairs]
        mapped_labels: list[str] = []
        has_mix = False
        unsupported_reasons: list[str] = []

        for tok, src_lbl in pairs:
            d4_lbl, reason = map_source_label(tok, src_lbl, mix_policy=mix_policy)
            if reason == "hybrid_mix_token_requires_review":
                has_mix = True
                mapped_labels.append("UNMAPPED_MIX")
            elif reason is not None:
                unsupported_reasons.append(f"{tok}:{src_lbl}->{reason}")
                mapped_labels.append("UNMAPPED")
            else:
                assert d4_lbl is not None
                mapped_labels.append(d4_lbl)

        full_id = f"WOLLAI:{sent_id}"

        if unsupported_reasons:
            unsupported_records.append(
                {
                    "sentence_id": full_id,
                    "source": "WoLLaI_Mal_Eng_v1",
                    "tokens": tokens,
                    "source_labels": src_labels,
                    "reasons": unsupported_reasons,
                }
            )
            continue

        if has_mix:
            review_mix_records.append(
                {
                    "sentence_id": full_id,
                    "source": "WoLLaI_Mal_Eng_v1",
                    "tokens": tokens,
                    "source_labels": src_labels,
                    "draft_mapped_labels": mapped_labels,
                    "reason": "contains_Mix_token_requiring_manual_policy_decision",
                }
            )
            continue

        sig = _sentence_signature(tokens)
        if sig in seen_signatures:
            duplicate_sentence_count += 1
        seen_signatures.add(sig)

        record = LidWordRecord(
            tokens=tokens,
            labels=mapped_labels,
            sentence_id=full_id,
        )
        accepted_records.append(record)
        mapped_label_counts.update(record.labels)

    # Group by normalized sentence signature so exact duplicates never cross splits.
    sig_groups: dict[str, list[LidWordRecord]] = defaultdict(list)
    for rec in accepted_records:
        sig_groups[_sentence_signature(rec.tokens)].append(rec)

    ordered_keys = sorted(sig_groups.keys())
    rng = random.Random(seed)
    rng.shuffle(ordered_keys)

    total_groups = len(ordered_keys)
    train_end = int(total_groups * train_ratio)
    dev_end = train_end + int(total_groups * dev_ratio)

    splits: dict[str, list[LidWordRecord]] = {"train": [], "dev": [], "test": []}
    for idx, key in enumerate(ordered_keys):
        if idx < train_end:
            splits["train"].extend(sig_groups[key])
        elif idx < dev_end:
            splits["dev"].extend(sig_groups[key])
        else:
            splits["test"].extend(sig_groups[key])

    for split_name, records in splits.items():
        out_path = output_dir / f"{split_name}.jsonl"
        with out_path.open("w", encoding="utf-8") as handle:
            for rec in records:
                handle.write(json.dumps(rec.model_dump(), ensure_ascii=False) + "\n")

    def _write_jsonl(path: Path, items: list[dict[str, object]]) -> None:
        with path.open("w", encoding="utf-8") as handle:
            for item in items:
                handle.write(json.dumps(item, ensure_ascii=False) + "\n")

    _write_jsonl(output_dir / "needs_review_mix.jsonl", review_mix_records)
    _write_jsonl(output_dir / "unsupported_records.jsonl", unsupported_records)
    _write_jsonl(output_dir / "malformed_rows.jsonl", malformed_rows)

    summary = {
        "attribution": WOLLAI_ATTRIBUTION,
        "input_csv": str(input_csv),
        "mix_policy": mix_policy,
        "random_seed": seed,
        "raw_blank_separator_rows": blank_rows,
        "raw_malformed_rows": len(malformed_rows),
        "raw_sentences": len(grouped),
        "raw_source_label_counts": dict(sorted(source_label_counts.items())),
        "accepted_sentences": len(accepted_records),
        "excluded_mix_sentences_for_review": len(review_mix_records),
        "unsupported_sentences": len(unsupported_records),
        "exact_duplicate_sentences_in_accepted": duplicate_sentence_count,
        "mapped_label_counts": {lbl: mapped_label_counts.get(lbl, 0) for lbl in LID_LABELS},
        "split_sentence_counts": {k: len(v) for k, v in splits.items()},
        "split_token_counts": {k: sum(len(r.tokens) for r in v) for k, v in splits.items()},
        "notes": [
            "WoLLaI Mal-Eng contains 0 Malayalam Unicode script tokens (ML_SCRIPT=0) and 0 pure punctuation tokens (PUNCT=0).",
            "Sentences containing 'Mix' tokens are separated into needs_review_mix.jsonl by default rather than auto-assigned a label.",
            "Exact duplicate token sequences are grouped before splitting to prevent leakage across train/dev/test.",
        ],
    }

    report_path = output_dir / "mapping_report.json"
    report_path.write_text(json.dumps(summary, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return summary


def _parse_args() -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="Map WoLLaI Mal-Eng CSV to D4 LID JSONL format.")
    parser.add_argument(
        "--input-csv",
        type=Path,
        default=Path("data/lid/raw/Wollai_Mal_Eng_dataset.csv"),
    )
    parser.add_argument(
        "--output-dir",
        type=Path,
        default=Path("data/lid/mapped"),
    )
    parser.add_argument(
        "--mix-policy",
        choices=("exclude_and_log", "other", "manglish"),
        default="exclude_and_log",
    )
    parser.add_argument("--seed", type=int, default=42)
    return parser.parse_args()


def main() -> int:
    args = _parse_args()
    summary = map_wollai_csv(
        args.input_csv,
        args.output_dir,
        mix_policy=args.mix_policy,
        seed=args.seed,
    )
    print(json.dumps(summary, indent=2, ensure_ascii=False))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())