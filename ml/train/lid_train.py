"""D4 word-level Language Identification training (MuRIL + Char N-gram Naive Bayes)."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
import importlib
import json
import math
from pathlib import Path
import random
from typing import Any, Literal, Mapping, Optional, Sequence

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
import yaml


LID_LABELS: tuple[str, ...] = (
    "EN",
    "MANGLISH",
    "ML_SCRIPT",
    "OTHER",
    "PUNCT",
)
LID_LABEL_TO_ID: dict[str, int] = {label: idx for idx, label in enumerate(LID_LABELS)}
LID_ID_TO_LABEL: dict[int, str] = {idx: label for idx, label in enumerate(LID_LABELS)}
DEFAULT_CONFIG_PATH = Path(__file__).resolve().parent.parent / "configs" / "lid.yaml"


class _StrictModel(BaseModel):
    model_config = ConfigDict(extra="forbid", validate_assignment=True)


class LidModelConfig(_StrictModel):
    pretrained_name: str = "google/muril-base-cased"
    max_seq_length: int = Field(default=128, ge=8)


class LidLabelsConfig(_StrictModel):
    names: list[str]
    label_to_id: dict[str, int]
    ignore_index: int = -100
    subtoken_alignment_policy: Literal["first_subtoken_only", "all_subtokens"] = (
        "first_subtoken_only"
    )

    @model_validator(mode="after")
    def _validate_labels(self) -> "LidLabelsConfig":
        if self.names != list(LID_LABELS):
            raise ValueError(f"labels.names must equal {list(LID_LABELS)!r}")
        if self.label_to_id != LID_LABEL_TO_ID:
            raise ValueError(f"labels.label_to_id must equal {LID_LABEL_TO_ID!r}")
        if self.ignore_index != -100:
            raise ValueError("labels.ignore_index must equal -100")
        return self


class LidDataConfig(_StrictModel):
    train_path: str
    dev_path: str
    test_path: Optional[str] = None


class LidTrainingConfig(_StrictModel):
    num_train_epochs: int = Field(default=10, ge=1)
    per_device_train_batch_size: int = Field(default=16, ge=1)
    per_device_eval_batch_size: int = Field(default=32, ge=1)
    learning_rate: float = Field(default=3.0e-5, gt=0.0)
    weight_decay: float = Field(default=0.01, ge=0.0)
    warmup_ratio: float = Field(default=0.1, ge=0.0, le=1.0)
    logging_steps: int = Field(default=50, ge=1)
    save_total_limit: int = Field(default=2, ge=1)
    early_stopping_patience: int = Field(default=3, ge=1)
    early_stopping_threshold: float = Field(default=0.001, ge=0.0)
    metric_for_best_model: Literal["macro_f1"] = "macro_f1"
    greater_is_better: Literal[True] = True
    fp16: bool = False


class LidOutputsConfig(_StrictModel):
    model_dir: str = "models/lid_muril"
    metrics_path: str = "metrics.json"
    trainer_checkpoint_dir: str = "models/lid_muril_checkpoints"


class LidNaiveBayesConfig(_StrictModel):
    char_ngram_min: int = Field(default=2, ge=1)
    char_ngram_max: int = Field(default=5, ge=1)
    alpha: float = Field(default=1.0, gt=0.0)
    lowercase: bool = True
    include_word_boundaries: bool = True

    @field_validator("alpha")
    @classmethod
    def _validate_alpha(cls, value: float) -> float:
        if type(value) is bool or not math.isfinite(value) or value <= 0.0:
            raise ValueError("naive_bayes.alpha must be finite and > 0")
        return float(value)

    @model_validator(mode="after")
    def _validate_ngram_bounds(self) -> "LidNaiveBayesConfig":
        if self.char_ngram_max < self.char_ngram_min:
            raise ValueError("char_ngram_max must be >= char_ngram_min")
        return self


class LidConfig(_StrictModel):
    """Complete validated YAML configuration for D4 LID training and baselines."""

    schema_version: Literal["1.0"] = "1.0"
    random_seed: int = 42
    model: LidModelConfig
    labels: LidLabelsConfig
    data: LidDataConfig
    training: LidTrainingConfig
    outputs: LidOutputsConfig
    naive_bayes: LidNaiveBayesConfig


def load_lid_config(path: Path = DEFAULT_CONFIG_PATH) -> LidConfig:
    """Load and validate D4 YAML configuration."""
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, Mapping):
        raise ValueError(f"Configuration file {path} must contain a YAML mapping")
    return LidConfig.model_validate(raw)


class LidWordRecord(_StrictModel):
    """
    Validated word-level LID record for JSONL inputs:
      {"tokens": ["word1", "word2"], "labels": ["EN", "MANGLISH"], "sentence_id": "opt"}
    """

    tokens: list[str] = Field(min_length=1)
    labels: list[str] = Field(min_length=1)
    sentence_id: Optional[str] = None

    @field_validator("tokens")
    @classmethod
    def _validate_tokens(cls, value: list[str]) -> list[str]:
        for idx, tok in enumerate(value):
            if not isinstance(tok, str) or tok == "" or tok.strip() == "":
                raise ValueError(f"Token at index {idx} must be a non-empty string")
        return value

    @field_validator("labels")
    @classmethod
    def _validate_labels(cls, value: list[str]) -> list[str]:
        allowed = set(LID_LABELS)
        for idx, lbl in enumerate(value):
            if lbl not in allowed:
                raise ValueError(
                    f"Invalid label {lbl!r} at index {idx}; must be one of {list(LID_LABELS)!r}"
                )
        return value

    @model_validator(mode="after")
    def _validate_lengths(self) -> "LidWordRecord":
        if len(self.tokens) != len(self.labels):
            raise ValueError(
                f"Token count ({len(self.tokens)}) does not match label count ({len(self.labels)})"
            )
        return self


def load_lid_jsonl(path: Path) -> list[LidWordRecord]:
    """Load and strictly validate word-level JSONL records."""
    if not path.exists():
        raise FileNotFoundError(f"LID dataset file not found: {path}")

    records: list[LidWordRecord] = []
    with path.open("r", encoding="utf-8") as handle:
        for line_no, line in enumerate(handle, 1):
            stripped = line.strip()
            if not stripped:
                continue
            try:
                raw = json.loads(stripped)
                records.append(LidWordRecord.model_validate(raw))
            except Exception as exc:
                raise ValueError(f"{path}:{line_no}: invalid LID JSONL record: {exc}") from exc

    if not records:
        raise ValueError(f"LID dataset file is empty: {path}")
    return records


def align_labels_with_word_ids(
    word_labels: Sequence[str],
    word_ids: Sequence[Optional[int]],
    label_to_id: Mapping[str, int] = LID_LABEL_TO_ID,
    *,
    policy: Literal["first_subtoken_only", "all_subtokens"] = "first_subtoken_only",
    ignore_index: int = -100,
) -> list[int]:
    """
    Align word-level labels to fast-tokenizer sub-token `word_ids`.

    Special tokens (`word_id is None`) receive `ignore_index` (-100).
    For subsequent sub-tokens of a multi-subtoken word:
      - `"first_subtoken_only"` sets `ignore_index` (-100)
      - `"all_subtokens"` repeats the word's label ID
    """
    if policy not in ("first_subtoken_only", "all_subtokens"):
        raise ValueError(f"Unsupported alignment policy {policy!r}")

    aligned: list[int] = []
    previous_word_id: Optional[int] = None

    for word_id in word_ids:
        if word_id is None:
            aligned.append(ignore_index)
        else:
            if word_id < 0 or word_id >= len(word_labels):
                raise ValueError(
                    f"Tokenizer word_id {word_id} out of range for {len(word_labels)} words"
                )
            label_id = label_to_id[word_labels[word_id]]
            if word_id != previous_word_id:
                aligned.append(label_id)
            elif policy == "all_subtokens":
                aligned.append(label_id)
            else:
                aligned.append(ignore_index)
        previous_word_id = word_id

    return aligned


def tokenize_and_align_records(
    records: Sequence[LidWordRecord],
    tokenizer: Any,
    config: LidConfig,
) -> list[dict[str, list[int]]]:
    """Tokenize word sequences with `is_split_into_words=True` and align labels cleanly."""
    encoded_samples: list[dict[str, list[int]]] = []
    texts = [rec.tokens for rec in records]
    tokenized = tokenizer(
        texts,
        is_split_into_words=True,
        truncation=True,
        max_length=config.model.max_seq_length,
    )

    for idx, rec in enumerate(records):
        word_ids = tokenized.word_ids(batch_index=idx)
        aligned_labels = align_labels_with_word_ids(
            rec.labels,
            word_ids,
            config.labels.label_to_id,
            policy=config.labels.subtoken_alignment_policy,
            ignore_index=config.labels.ignore_index,
        )
        item = {key: list(tokenized[key][idx]) for key in tokenized.keys()}
        item["labels"] = aligned_labels
        encoded_samples.append(item)

    return encoded_samples


def compute_lid_metrics(
    y_true: Sequence[str],
    y_pred: Sequence[str],
    *,
    labels: Sequence[str] = LID_LABELS,
) -> dict[str, Any]:
    """
    Compute per-class precision/recall/F1/support and macro-F1 across present classes.
    """
    if len(y_true) != len(y_pred):
        raise ValueError("y_true and y_pred must have equal length")
    if not y_true:
        raise ValueError("Cannot compute LID metrics on empty label sequences")

    per_class: dict[str, dict[str, Optional[float] | int]] = {}
    eligible_f1s: list[float] = []
    eligible_classes: list[str] = []

    for label in labels:
        tp = sum(1 for yt, yp in zip(y_true, y_pred) if yt == label and yp == label)
        fp = sum(1 for yt, yp in zip(y_true, y_pred) if yt != label and yp == label)
        fn = sum(1 for yt, yp in zip(y_true, y_pred) if yt == label and yp != label)
        support = tp + fn

        precision: Optional[float] = tp / (tp + fp) if (tp + fp) > 0 else None
        recall: Optional[float] = tp / support if support > 0 else None
        if precision is None or recall is None:
            f1: Optional[float] = None
        elif (precision + recall) == 0.0:
            f1 = 0.0
        else:
            f1 = (2.0 * precision * recall) / (precision + recall)

        per_class[label] = {
            "precision": precision,
            "recall": recall,
            "f1": f1,
            "support": support,
            "tp": tp,
            "fp": fp,
            "fn": fn,
        }
        if support > 0:
            eligible_classes.append(label)
            # Treat positive class with zero precision (0 TP and 0 FP) as 0.0 F1 for macro over supported classes.
            eligible_f1s.append(f1 if f1 is not None else 0.0)

    macro_f1 = sum(eligible_f1s) / len(eligible_f1s) if eligible_f1s else None
    accuracy = sum(1 for yt, yp in zip(y_true, y_pred) if yt == yp) / len(y_true)

    return {
        "accuracy": accuracy,
        "macro_f1": macro_f1,
        "eligible_classes": eligible_classes,
        "total_tokens": len(y_true),
        "per_class": per_class,
    }


def make_hf_compute_metrics(
    id_to_label: Mapping[int, str] = LID_ID_TO_LABEL,
    *,
    ignore_index: int = -100,
):
    """Build Hugging Face Trainer `compute_metrics` callback ignoring `-100` positions."""

    def _compute(eval_pred: Any) -> dict[str, float]:
        logits, label_ids = eval_pred
        pred_ids = np.argmax(logits, axis=-1)

        y_true: list[str] = []
        y_pred: list[str] = []
        for true_seq, pred_seq in zip(label_ids, pred_ids):
            for t_id, p_id in zip(true_seq, pred_seq):
                t_int = int(t_id)
                if t_int == ignore_index:
                    continue
                y_true.append(id_to_label[t_int])
                y_pred.append(id_to_label[int(p_id)])

        report = compute_lid_metrics(y_true, y_pred)
        flat: dict[str, float] = {
            "macro_f1": float(report["macro_f1"] or 0.0),
            "accuracy": float(report["accuracy"]),
        }
        for lbl, stats in report["per_class"].items():
            if stats["f1"] is not None:
                flat[f"f1_{lbl}"] = float(stats["f1"])
        return flat

    return _compute


def _extract_char_ngrams(
    token: str,
    *,
    min_n: int,
    max_n: int,
    lowercase: bool,
    include_word_boundaries: bool,
) -> list[str]:
    norm = token.lower() if lowercase else token
    text = f"<{norm}>" if include_word_boundaries else norm
    grams: list[str] = []
    for n in range(min_n, max_n + 1):
        if len(text) < n:
            continue
        for idx in range(len(text) - n + 1):
            grams.append(text[idx : idx + n])
    if not grams:
        grams.append(text)
    return grams


class CharNgramNaiveBayesLID:
    """
    Independent character n-gram Multinomial Naive Bayes LID baseline
    (trainable with Python stdlib + NumPy, no MuRIL dependency).
    """

    def __init__(
        self,
        *,
        ngram_range: tuple[int, int] = (2, 5),
        alpha: float = 1.0,
        lowercase: bool = True,
        include_word_boundaries: bool = True,
        labels: Sequence[str] = LID_LABELS,
    ) -> None:
        if ngram_range[0] < 1 or ngram_range[1] < ngram_range[0]:
            raise ValueError("Invalid character ngram_range")
        if type(alpha) is bool or not isinstance(alpha, (int, float)) or not math.isfinite(alpha) or alpha <= 0.0:
            raise ValueError("alpha must be finite and > 0")

        self.ngram_range = ngram_range
        self.alpha = float(alpha)
        self.lowercase = lowercase
        self.include_word_boundaries = include_word_boundaries
        self.labels = tuple(labels)

        self._class_log_priors: dict[str, float] = {}
        self._ngram_log_probs: dict[str, dict[str, float]] = {}
        self._unk_log_probs: dict[str, float] = {}
        self._vocab: set[str] = set()
        self._is_fitted = False

    def fit(self, train_records: Sequence[LidWordRecord]) -> "CharNgramNaiveBayesLID":
        """Fit character n-gram frequencies exclusively on training records."""
        if not train_records:
            raise ValueError("Cannot fit CharNgramNaiveBayesLID on empty train_records")

        token_counts_by_class: Counter[str] = Counter()
        ngram_counts_by_class: dict[str, Counter[str]] = defaultdict(Counter)
        total_ngrams_by_class: Counter[str] = Counter()
        vocab: set[str] = set()

        for rec in train_records:
            for tok, lbl in zip(rec.tokens, rec.labels):
                if lbl not in self.labels:
                    raise ValueError(f"Unsupported label {lbl!r}")
                token_counts_by_class[lbl] += 1
                grams = _extract_char_ngrams(
                    tok,
                    min_n=self.ngram_range[0],
                    max_n=self.ngram_range[1],
                    lowercase=self.lowercase,
                    include_word_boundaries=self.include_word_boundaries,
                )
                ngram_counts_by_class[lbl].update(grams)
                total_ngrams_by_class[lbl] += len(grams)
                vocab.update(grams)

        total_tokens = sum(token_counts_by_class.values())
        if total_tokens == 0 or not vocab:
            raise ValueError("Training records yielded zero tokens/ngrams")

        observed_classes = [lbl for lbl in self.labels if token_counts_by_class[lbl] > 0]
        vocab_size = len(vocab)

        self._vocab = vocab
        self._class_log_priors = {}
        self._ngram_log_probs = {}
        self._unk_log_probs = {}

        for lbl in observed_classes:
            self._class_log_priors[lbl] = math.log(
                token_counts_by_class[lbl] / total_tokens
            )
            denom = total_ngrams_by_class[lbl] + (self.alpha * vocab_size)
            self._unk_log_probs[lbl] = math.log(self.alpha / denom)
            counts = ngram_counts_by_class[lbl]
            self._ngram_log_probs[lbl] = {
                gram: math.log((cnt + self.alpha) / denom)
                for gram, cnt in counts.items()
            }

        self._is_fitted = True
        return self

    def predict_token(self, token: str) -> str:
        """Predict most likely LID class for one token cleanly."""
        if not self._is_fitted:
            raise RuntimeError("CharNgramNaiveBayesLID must be fitted before prediction")

        grams = _extract_char_ngrams(
            token,
            min_n=self.ngram_range[0],
            max_n=self.ngram_range[1],
            lowercase=self.lowercase,
            include_word_boundaries=self.include_word_boundaries,
        )
        best_label = ""
        best_score = -math.inf

        for lbl, prior in self._class_log_priors.items():
            table = self._ngram_log_probs[lbl]
            unk = self._unk_log_probs[lbl]
            score = prior + sum(table.get(g, unk) for g in grams)
            if score > best_score:
                best_score = score
                best_label = lbl

        return best_label

    def predict_records(self, records: Sequence[LidWordRecord]) -> list[list[str]]:
        return [[self.predict_token(tok) for tok in rec.tokens] for rec in records]

    def evaluate(self, records: Sequence[LidWordRecord]) -> dict[str, Any]:
        """Evaluate on dev/test records returning macro-F1 and per-class metrics."""
        if not records:
            raise ValueError("Cannot evaluate on empty records")
        y_true: list[str] = []
        y_pred: list[str] = []
        for rec in records:
            preds = [self.predict_token(tok) for tok in rec.tokens]
            y_true.extend(rec.labels)
            y_pred.extend(preds)
        return compute_lid_metrics(y_true, y_pred, labels=self.labels)


def run_naive_bayes_baseline(
    config: LidConfig,
    *,
    train_records: Optional[Sequence[LidWordRecord]] = None,
    dev_records: Optional[Sequence[LidWordRecord]] = None,
) -> dict[str, Any]:
    """Train character n-gram Naive Bayes on train split and evaluate on dev split only."""
    tr = (
        list(train_records)
        if train_records is not None
        else load_lid_jsonl(Path(config.data.train_path))
    )
    dv = (
        list(dev_records)
        if dev_records is not None
        else load_lid_jsonl(Path(config.data.dev_path))
    )

    nb = CharNgramNaiveBayesLID(
        ngram_range=(
            config.naive_bayes.char_ngram_min,
            config.naive_bayes.char_ngram_max,
        ),
        alpha=config.naive_bayes.alpha,
        lowercase=config.naive_bayes.lowercase,
        include_word_boundaries=config.naive_bayes.include_word_boundaries,
        labels=config.labels.names,
    )
    nb.fit(tr)
    dev_metrics = nb.evaluate(dv)

    return {
        "baseline": "char_ngram_naive_bayes",
        "ngram_range": [
            config.naive_bayes.char_ngram_min,
            config.naive_bayes.char_ngram_max,
        ],
        "alpha": config.naive_bayes.alpha,
        "train_sentences": len(tr),
        "dev_sentences": len(dv),
        "dev_metrics": dev_metrics,
    }


def _require_hf_dependencies() -> tuple[Any, Any]:
    """Verify `torch` and `transformers` are installed without attempting downloads/installs."""
    missing: list[str] = []
    mods: dict[str, Any] = {}
    for pkg in ("torch", "transformers"):
        try:
            mods[pkg] = importlib.import_module(pkg)
        except ImportError:
            missing.append(pkg)
    if missing:
        raise ImportError(
            "Missing required libraries for MuRIL LID training: "
            f"{missing}. Install torch and transformers in the target GPU/Kaggle environment."
        )
    return mods["torch"], mods["transformers"]


class _EncodedTokenDataset:
    """Minimal torch-compatible map-style Dataset wrapping tokenized LID examples."""

    def __init__(self, items: Sequence[dict[str, list[int]]]) -> None:
        self._items = list(items)

    def __len__(self) -> int:
        return len(self._items)

    def __getitem__(self, idx: int) -> dict[str, list[int]]:
        return self._items[idx]


def train_muril_lid(config: LidConfig) -> dict[str, Any]:
    """
    Fine-tune `google/muril-base-cased` for token-level LID using Hugging Face Trainer.

    Strictly separates splits:
      - `train` fits model parameters
      - `dev` drives early stopping and best-checkpoint selection (`macro_f1`)
      - `test` (optional) is evaluated once at the end on the saved best model only
    """
    torch, transformers = _require_hf_dependencies()

    random.seed(config.random_seed)
    np.random.seed(config.random_seed)
    torch.manual_seed(config.random_seed)
    transformers.set_seed(config.random_seed)

    train_records = load_lid_jsonl(Path(config.data.train_path))
    dev_records = load_lid_jsonl(Path(config.data.dev_path))

    tokenizer = transformers.AutoTokenizer.from_pretrained(config.model.pretrained_name)
    model = transformers.AutoModelForTokenClassification.from_pretrained(
        config.model.pretrained_name,
        num_labels=len(config.labels.names),
        id2label={idx: name for name, idx in config.labels.label_to_id.items()},
        label2id=dict(config.labels.label_to_id),
    )

    train_dataset = _EncodedTokenDataset(
        tokenize_and_align_records(train_records, tokenizer, config)
    )
    dev_dataset = _EncodedTokenDataset(
        tokenize_and_align_records(dev_records, tokenizer, config)
    )
    data_collator = transformers.DataCollatorForTokenClassification(
        tokenizer=tokenizer,
        label_pad_token_id=config.labels.ignore_index,
    )

    checkpoint_dir = Path(config.outputs.trainer_checkpoint_dir)
    model_dir = Path(config.outputs.model_dir)
    metrics_path = Path(config.outputs.metrics_path)
    checkpoint_dir.mkdir(parents=True, exist_ok=True)
    model_dir.mkdir(parents=True, exist_ok=True)
    metrics_path.parent.mkdir(parents=True, exist_ok=True)

    training_args = transformers.TrainingArguments(
        output_dir=str(checkpoint_dir),
        num_train_epochs=config.training.num_train_epochs,
        per_device_train_batch_size=config.training.per_device_train_batch_size,
        per_device_eval_batch_size=config.training.per_device_eval_batch_size,
        learning_rate=config.training.learning_rate,
        weight_decay=config.training.weight_decay,
        warmup_ratio=config.training.warmup_ratio,
        logging_steps=config.training.logging_steps,
        eval_strategy="epoch",
        save_strategy="epoch",
        save_total_limit=config.training.save_total_limit,
        load_best_model_at_end=True,
        metric_for_best_model=config.training.metric_for_best_model,
        greater_is_better=config.training.greater_is_better,
        seed=config.random_seed,
        fp16=config.training.fp16,
        report_to=[],
    )

    early_stopping = transformers.EarlyStoppingCallback(
        early_stopping_patience=config.training.early_stopping_patience,
        early_stopping_threshold=config.training.early_stopping_threshold,
    )

    trainer = transformers.Trainer(
        model=model,
        args=training_args,
        train_dataset=train_dataset,
        eval_dataset=dev_dataset,
        processing_class=tokenizer,
        data_collator=data_collator,
        compute_metrics=make_hf_compute_metrics(
            {idx: name for name, idx in config.labels.label_to_id.items()},
            ignore_index=config.labels.ignore_index,
        ),
        callbacks=[early_stopping],
    )

    trainer.train()

    # Best checkpoint (by dev macro_f1) is already loaded due to load_best_model_at_end=True.
    trainer.save_model(str(model_dir))
    tokenizer.save_pretrained(str(model_dir))

    dev_eval = trainer.evaluate(eval_dataset=dev_dataset, metric_key_prefix="dev")

    test_eval: Optional[dict[str, Any]] = None
    if config.data.test_path:
        test_file = Path(config.data.test_path)
        if test_file.exists():
            test_records = load_lid_jsonl(test_file)
            test_dataset = _EncodedTokenDataset(
                tokenize_and_align_records(test_records, tokenizer, config)
            )
            test_eval = trainer.evaluate(eval_dataset=test_dataset, metric_key_prefix="test")

    metrics_payload = {
        "task": "kaaval_d4_lid",
        "pretrained_model": config.model.pretrained_name,
        "labels": list(config.labels.names),
        "alignment_policy": config.labels.subtoken_alignment_policy,
        "random_seed": config.random_seed,
        "early_stopping_patience": config.training.early_stopping_patience,
        "model_dir": str(model_dir),
        "dev_metrics": dev_eval,
        "test_metrics": test_eval,
    }
    metrics_path.write_text(
        json.dumps(metrics_payload, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    return metrics_payload


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="KAAVAL-AI D4 LID Training Runner")
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_CONFIG_PATH,
        help="Path to D4 lid.yaml configuration file.",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate YAML config without loading datasets or training.",
    )
    parser.add_argument(
        "--baseline-only",
        action="store_true",
        help="Run character n-gram Naive Bayes baseline on configured train/dev JSONL files.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    config = load_lid_config(args.config)
    if args.validate_only:
        return 0
    if args.baseline_only:
        summary = run_naive_bayes_baseline(config)
        metrics_path = Path(config.outputs.metrics_path)
        metrics_path.parent.mkdir(parents=True, exist_ok=True)
        metrics_path.write_text(
            json.dumps(summary, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        return 0

    train_muril_lid(config)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
