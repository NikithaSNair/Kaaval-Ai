"""Keyword-lexicon and TF-IDF + Logistic Regression baselines for KAAVAL-AI D3."""

from __future__ import annotations

from collections import Counter
import json
import math
from pathlib import Path
import re
from typing import Literal, Mapping, Optional, Sequence

import numpy as np
from pydantic import Field, field_validator

from ml.data.export import ExportManifest, ExportedConversationRecord
from ml.data.schemas import AnnotationLabel, GroomingStage, StrictModel
from ml.eval.metrics import StageEvaluationSample


_WORD_RE = re.compile(r"\w+", flags=re.UNICODE)


class LexiconTerm(StrictModel):
    pattern: str = Field(min_length=1)
    weight: float = Field(default=1.0, gt=0.0)

    @field_validator("weight")
    @classmethod
    def _validate_finite_weight(cls, value: float) -> float:
        if type(value) is bool or not math.isfinite(value) or value <= 0.0:
            raise ValueError("weight must be finite and > 0")
        return float(value)


class StageLexiconConfig(StrictModel):
    terms: list[LexiconTerm] = Field(default_factory=list)
    threshold: float = Field(default=1.0, ge=0.0)

    @field_validator("threshold")
    @classmethod
    def _validate_finite_threshold(cls, value: float) -> float:
        if type(value) is bool or not math.isfinite(value) or value < 0.0:
            raise ValueError("threshold must be finite and >= 0")
        return float(value)


class LexiconSchema(StrictModel):
    """Schema for user-supplied keyword lexicon JSON files (no default lexicon shipped)."""

    schema_version: Literal["1.0"] = "1.0"
    case_sensitive: bool = False
    whole_word: bool = True
    score_scale: float = Field(default=1.0, gt=0.0)
    stages: dict[GroomingStage, StageLexiconConfig] = Field(default_factory=dict)

    @field_validator("score_scale")
    @classmethod
    def _validate_finite_scale(cls, value: float) -> float:
        if not math.isfinite(value) or value <= 0.0:
            raise ValueError("score_scale must be finite and > 0")
        return float(value)


def load_lexicon_file(path: Path) -> LexiconSchema:
    """Load and validate a user-provided keyword lexicon JSON file."""
    with path.open("r", encoding="utf-8") as handle:
        raw = json.load(handle)
    return LexiconSchema.model_validate(raw)


def load_exported_manifest(export_dir: Path) -> Optional[ExportManifest]:
    """Load D2 manifest.json from export_dir if present."""
    manifest_path = export_dir / "manifest.json"
    if not manifest_path.exists():
        return None
    with manifest_path.open("r", encoding="utf-8") as handle:
        return ExportManifest.model_validate(json.load(handle))


def load_exported_partition(
    export_dir: Path,
    split: Literal["train", "dev", "test"],
) -> list[ExportedConversationRecord]:
    """Load D2 `<split>.jsonl` into validated ExportedConversationRecord objects."""
    jsonl_path = export_dir / f"{split}.jsonl"
    if not jsonl_path.exists():
        raise FileNotFoundError(f"Exported partition file not found: {jsonl_path}")
    records: list[ExportedConversationRecord] = []
    with jsonl_path.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if not stripped:
                continue
            records.append(ExportedConversationRecord.model_validate_json(stripped))
    return records


def _resolve_group_id(conv: ExportedConversationRecord) -> str:
    if conv.template_family is not None:
        return f"family:{conv.template_family}"
    if conv.root_conversation_id is not None:
        return f"root:{conv.root_conversation_id}"
    return f"conv:{conv.conversation_id}"


def _resolve_hard_negative_flag(
    conversation_id: str,
    message_id: str,
    stage: GroomingStage,
    hard_negative_ids: Optional[
        set[tuple[str, str]] | set[tuple[str, str, GroomingStage]]
    ],
) -> bool:
    if not hard_negative_ids:
        return False
    return (
        (conversation_id, message_id) in hard_negative_ids  # type: ignore[operator]
        or (conversation_id, message_id, stage) in hard_negative_ids  # type: ignore[operator]
    )


class LexiconBaseline:
    """
    Deterministic user-configured keyword-lexicon baseline.

    Distinctly separates raw weighted match score, uncalibrated monotonic score mapping
    (`heuristic_probability`), and explicit binary prediction (`raw_score >= threshold`).
    """

    def __init__(self, lexicon: LexiconSchema) -> None:
        self.lexicon = lexicon
        flags = 0 if lexicon.case_sensitive else re.IGNORECASE
        self._compiled: dict[
            GroomingStage,
            tuple[list[tuple[re.Pattern[str], float]], float],
        ] = {}

        for stage in GroomingStage:
            stage_cfg = lexicon.stages.get(stage)
            if stage_cfg is None:
                self._compiled[stage] = ([], 1.0)
                continue
            compiled_terms: list[tuple[re.Pattern[str], float]] = []
            for term in stage_cfg.terms:
                escaped = re.escape(term.pattern)
                if lexicon.whole_word:
                    prefix = r"\b" if re.match(r"^\w", term.pattern, flags=re.UNICODE) else ""
                    suffix = r"\b" if re.search(r"\w$", term.pattern, flags=re.UNICODE) else ""
                    expr = f"{prefix}{escaped}{suffix}"
                else:
                    expr = escaped
                compiled_terms.append((re.compile(expr, flags=flags), float(term.weight)))
            self._compiled[stage] = (compiled_terms, float(stage_cfg.threshold))

    @classmethod
    def from_json_file(cls, path: Path) -> "LexiconBaseline":
        return cls(load_lexicon_file(path))

    @property
    def thresholds(self) -> dict[GroomingStage, float]:
        return {stage: self._compiled[stage][1] for stage in GroomingStage}

    def score_text(
        self,
        text: str,
        stage: GroomingStage,
        *,
        threshold_override: Optional[float] = None,
    ) -> tuple[float, float, bool]:
        """Return `(raw_score, heuristic_probability, predicted)` for one text and stage."""
        compiled_terms, default_thresh = self._compiled[stage]
        threshold = default_thresh if threshold_override is None else float(threshold_override)
        if threshold < 0.0 or not math.isfinite(threshold):
            raise ValueError("threshold must be finite and >= 0")

        if not compiled_terms:
            return 0.0, 0.0, False

        raw_score = sum(
            weight for pattern, weight in compiled_terms if pattern.search(text) is not None
        )
        predicted = raw_score >= threshold

        if raw_score <= 0.0:
            prob = 0.0
        else:
            logit = max(-30.0, min(30.0, (raw_score - threshold) / self.lexicon.score_scale))
            prob = 1.0 / (1.0 + math.exp(-logit))

        return raw_score, prob, predicted

    def predict_conversations(
        self,
        conversations: Sequence[ExportedConversationRecord],
        *,
        thresholds: Optional[Mapping[GroomingStage, float]] = None,
        hard_negative_ids: Optional[
            set[tuple[str, str]] | set[tuple[str, str, GroomingStage]]
        ] = None,
    ) -> list[StageEvaluationSample]:
        """Score non-system exported messages cleanly across all five approved stages."""
        samples: list[StageEvaluationSample] = []
        for conv in conversations:
            group_id = _resolve_group_id(conv)
            for msg in conv.messages:
                if msg.is_system:
                    continue
                for stage in GroomingStage:
                    ann = msg.stage_labels[stage]
                    thresh = thresholds.get(stage) if thresholds else None
                    raw_score, prob, pred = self.score_text(
                        msg.text_original,
                        stage,
                        threshold_override=thresh,
                    )
                    samples.append(
                        StageEvaluationSample(
                            conversation_id=conv.conversation_id,
                            message_id=msg.message_id,
                            stage=stage,
                            true_label=ann.label,
                            probability=prob,
                            predicted=pred,
                            raw_score=raw_score,
                            group_id=group_id,
                            is_hard_negative=_resolve_hard_negative_flag(
                                conv.conversation_id,
                                msg.message_id,
                                stage,
                                hard_negative_ids,
                            ),
                        )
                    )
        return samples


def _tokenize_tfidf(text: str, *, ngram_range: tuple[int, int]) -> list[str]:
    tokens = _WORD_RE.findall(text.lower())
    min_n, max_n = ngram_range
    features: list[str] = []
    for n in range(min_n, max_n + 1):
        if len(tokens) < n:
            continue
        for idx in range(len(tokens) - n + 1):
            features.append(" ".join(tokens[idx : idx + n]))
    return features


class _StageTfidfLogisticModel:
    """Stage-scoped TF-IDF vectorizer + L2-regularized binary Logistic Regression (NumPy)."""

    def __init__(
        self,
        *,
        vocab: dict[str, int],
        idf: np.ndarray,
        weights: np.ndarray,
        bias: float,
        ngram_range: tuple[int, int],
    ) -> None:
        self.vocab = vocab
        self.idf = idf
        self.weights = weights
        self.bias = bias
        self.ngram_range = ngram_range

    def _transform(self, texts: Sequence[str]) -> np.ndarray:
        n_rows = len(texts)
        n_cols = len(self.vocab)
        mat = np.zeros((n_rows, n_cols), dtype=np.float64)
        for row_idx, text in enumerate(texts):
            counts = Counter(_tokenize_tfidf(text, ngram_range=self.ngram_range))
            for tok, cnt in counts.items():
                col_idx = self.vocab.get(tok)
                if col_idx is not None:
                    mat[row_idx, col_idx] = float(cnt) * self.idf[col_idx]
            norm = float(np.linalg.norm(mat[row_idx]))
            if norm > 0.0:
                mat[row_idx] /= norm
        return mat

    def predict_proba(self, texts: Sequence[str]) -> np.ndarray:
        if not texts:
            return np.zeros(0, dtype=np.float64)
        x = self._transform(texts)
        logits = np.clip(x @ self.weights + self.bias, -30.0, 30.0)
        return 1.0 / (1.0 + np.exp(-logits))


class StageTrainingStatus(StrictModel):
    stage: GroomingStage
    status: Literal["fitted", "skipped_insufficient_samples", "skipped_single_class"]
    train_eligible_count: int
    train_positive_count: int
    train_negative_count: int
    excluded_unknown_count: int
    excluded_not_applicable_count: int
    vocab_size: int = 0
    converged: Optional[bool] = None
    n_iter: int = 0


def _fit_stage_tfidf_logistic(
    texts: Sequence[str],
    y_bin: np.ndarray,
    *,
    min_df: int,
    max_features: int,
    ngram_range: tuple[int, int],
    l2_reg: float,
    max_iter: int,
    tol: float,
) -> tuple[_StageTfidfLogisticModel, bool, int]:
    # Build TF-IDF vocabulary strictly from training texts.
    doc_freq: Counter[str] = Counter()
    tokenized: list[Counter[str]] = []
    for text in texts:
        counts = Counter(_tokenize_tfidf(text, ngram_range=ngram_range))
        tokenized.append(counts)
        doc_freq.update(counts.keys())

    eligible_terms = [
        (term, freq)
        for term, freq in doc_freq.items()
        if freq >= min_df
    ]
    # Deterministic ordering: highest doc frequency, tie-broken lexicographically.
    eligible_terms.sort(key=lambda item: (-item[1], item[0]))
    if max_features > 0:
        eligible_terms = eligible_terms[:max_features]

    vocab = {term: idx for idx, (term, _) in enumerate(eligible_terms)}
    n_docs = len(texts)
    n_features = len(vocab)
    idf = np.zeros(n_features, dtype=np.float64)
    for term, col_idx in vocab.items():
        # Smooth sklearn-equivalent IDF: log((1 + n) / (1 + df)) + 1
        idf[col_idx] = math.log((1.0 + n_docs) / (1.0 + doc_freq[term])) + 1.0

    x = np.zeros((n_docs, n_features), dtype=np.float64)
    for row_idx, counts in enumerate(tokenized):
        for term, cnt in counts.items():
            col_idx = vocab.get(term)
            if col_idx is not None:
                x[row_idx, col_idx] = float(cnt) * idf[col_idx]
        norm = float(np.linalg.norm(x[row_idx]))
        if norm > 0.0:
            x[row_idx] /= norm

    weights = np.zeros(n_features, dtype=np.float64)
    pos_rate = float(np.mean(y_bin))
    pos_rate = max(1e-6, min(1.0 - 1e-6, pos_rate))
    bias = math.log(pos_rate / (1.0 - pos_rate))

    def _loss_and_grad(w: np.ndarray, b: float) -> tuple[float, np.ndarray, float]:
        logits = np.clip(x @ w + b, -30.0, 30.0)
        probs = 1.0 / (1.0 + np.exp(-logits))
        eps = 1e-12
        bce = -float(
            np.mean(
                y_bin * np.log(np.clip(probs, eps, 1.0))
                + (1.0 - y_bin) * np.log(np.clip(1.0 - probs, eps, 1.0))
            )
        )
        reg = 0.5 * (l2_reg / n_docs) * float(np.dot(w, w))
        diff = probs - y_bin
        grad_w = (x.T @ diff) / n_docs + (l2_reg / n_docs) * w
        grad_b = float(np.mean(diff))
        return bce + reg, grad_w, grad_b

    # Deterministic backtracking gradient descent on strictly convex L2 objective.
    converged = False
    n_iter = 0
    step = 1.0
    for it in range(1, max_iter + 1):
        loss_curr, grad_w, grad_b = _loss_and_grad(weights, bias)
        grad_norm = math.sqrt(float(np.dot(grad_w, grad_w)) + grad_b * grad_b)
        if grad_norm <= tol:
            converged = True
            break

        lr = step
        accepted = False
        while lr >= 1e-8:
            w_try = weights - lr * grad_w
            b_try = bias - lr * grad_b
            loss_try, _, _ = _loss_and_grad(w_try, b_try)
            if loss_try <= loss_curr - 1e-4 * lr * (grad_norm * grad_norm):
                weights = w_try
                bias = b_try
                n_iter = it
                step = min(4.0, lr * 1.5)
                accepted = True
                break
            lr *= 0.5
        if not accepted:
            break

    if not converged and n_iter == max_iter:
        _, final_gw, final_gb = _loss_and_grad(weights, bias)
        final_grad_norm = math.sqrt(float(np.dot(final_gw, final_gw)) + final_gb * final_gb)
        if final_grad_norm <= tol:
            converged = True

    model = _StageTfidfLogisticModel(
        vocab=vocab,
        idf=idf,
        weights=weights,
        bias=bias,
        ngram_range=ngram_range,
    )
    return model, converged, n_iter


class TfidfLogisticBaseline:
    """
    Stage-wise binary TF-IDF + L2 Logistic Regression baseline trained strictly
    on `train` exported D2 conversations (`present` vs `absent` only).
    """

    def __init__(
        self,
        *,
        min_df: int = 1,
        max_features: int = 5000,
        ngram_range: tuple[int, int] = (1, 2),
        l2_reg: float = 1.0,
        max_iter: int = 300,
        tol: float = 1e-6,
        min_train_samples: int = 2,
        random_seed: int = 42,
    ) -> None:
        if min_df < 1:
            raise ValueError("min_df must be >= 1")
        if ngram_range[0] < 1 or ngram_range[1] < ngram_range[0]:
            raise ValueError("Invalid ngram_range")
        if (
            type(l2_reg) is bool
            or not isinstance(l2_reg, (int, float))
            or not math.isfinite(l2_reg)
            or l2_reg <= 0.0
        ):
            raise ValueError("l2_reg must be finite and > 0")
        if type(max_iter) is bool or not isinstance(max_iter, int) or max_iter < 1:
            raise ValueError("max_iter must be >= 1")
        if (
            type(tol) is bool
            or not isinstance(tol, (int, float))
            or not math.isfinite(tol)
            or tol <= 0.0
        ):
            raise ValueError("tol must be finite and > 0")
        if min_train_samples < 2:
            raise ValueError("min_train_samples must be >= 2")

        self.min_df = min_df
        self.max_features = max_features
        self.ngram_range = ngram_range
        self.l2_reg = l2_reg
        self.max_iter = max_iter
        self.tol = tol
        self.min_train_samples = min_train_samples
        self.random_seed = random_seed

        self._models: dict[GroomingStage, _StageTfidfLogisticModel] = {}
        self.stage_statuses: dict[GroomingStage, StageTrainingStatus] = {}
        self.thresholds: dict[GroomingStage, float] = {
            stage: 0.5 for stage in GroomingStage
        }
        self._is_fitted = False

    def fit(
        self,
        train_conversations: Sequence[ExportedConversationRecord],
    ) -> "TfidfLogisticBaseline":
        """Fit per-stage TF-IDF + Logistic Regression strictly on `train` split records."""
        if not train_conversations:
            raise ValueError("Cannot fit baseline on empty train_conversations")
        for conv in train_conversations:
            if conv.partition != "train":
                raise ValueError(
                    f"Data leakage blocked: fit() only accepts partition='train', "
                    f"received conversation {conv.conversation_id!r} with partition={conv.partition!r}"
                )

        self._models = {}
        self.stage_statuses = {}
        self.thresholds = {stage: 0.5 for stage in GroomingStage}

        for stage in GroomingStage:
            texts: list[str] = []
            labels: list[int] = []
            excluded_unknown = 0
            excluded_na = 0

            for conv in train_conversations:
                for msg in conv.messages:
                    if msg.is_system:
                        continue
                    ann = msg.stage_labels[stage]
                    if ann.label == AnnotationLabel.PRESENT:
                        texts.append(msg.text_original)
                        labels.append(1)
                    elif ann.label == AnnotationLabel.ABSENT:
                        texts.append(msg.text_original)
                        labels.append(0)
                    elif ann.label == AnnotationLabel.UNKNOWN:
                        excluded_unknown += 1
                    elif ann.label == AnnotationLabel.NOT_APPLICABLE:
                        excluded_na += 1

            pos_count = sum(labels)
            neg_count = len(labels) - pos_count

            if len(labels) < self.min_train_samples:
                self.stage_statuses[stage] = StageTrainingStatus(
                    stage=stage,
                    status="skipped_insufficient_samples",
                    train_eligible_count=len(labels),
                    train_positive_count=pos_count,
                    train_negative_count=neg_count,
                    excluded_unknown_count=excluded_unknown,
                    excluded_not_applicable_count=excluded_na,
                )
                continue

            if pos_count == 0 or neg_count == 0:
                self.stage_statuses[stage] = StageTrainingStatus(
                    stage=stage,
                    status="skipped_single_class",
                    train_eligible_count=len(labels),
                    train_positive_count=pos_count,
                    train_negative_count=neg_count,
                    excluded_unknown_count=excluded_unknown,
                    excluded_not_applicable_count=excluded_na,
                )
                continue

            model, converged, n_iter = _fit_stage_tfidf_logistic(
                texts,
                np.asarray(labels, dtype=np.float64),
                min_df=self.min_df,
                max_features=self.max_features,
                ngram_range=self.ngram_range,
                l2_reg=self.l2_reg,
                max_iter=self.max_iter,
                tol=self.tol,
            )
            self._models[stage] = model
            self.stage_statuses[stage] = StageTrainingStatus(
                stage=stage,
                status="fitted",
                train_eligible_count=len(labels),
                train_positive_count=pos_count,
                train_negative_count=neg_count,
                excluded_unknown_count=excluded_unknown,
                excluded_not_applicable_count=excluded_na,
                vocab_size=len(model.vocab),
                converged=converged,
                n_iter=n_iter,
            )

        self._is_fitted = True
        return self

    def select_thresholds_on_dev(
        self,
        dev_conversations: Sequence[ExportedConversationRecord],
        *,
        candidate_thresholds: Optional[Sequence[float]] = None,
    ) -> dict[GroomingStage, float]:
        """Tune binary decision thresholds strictly using `dev` split labels (never `test`)."""
        if not self._is_fitted:
            raise RuntimeError("Baseline must be fitted before threshold selection")
        for conv in dev_conversations:
            if conv.partition != "dev":
                raise ValueError(
                    f"Data leakage blocked: threshold selection requires partition='dev', "
                    f"received {conv.partition!r}"
                )

        grid = (
            list(candidate_thresholds)
            if candidate_thresholds is not None
            else [round(i * 0.05, 2) for i in range(1, 20)]
        )
        for thresh in grid:
            if thresh < 0.0 or thresh > 1.0 or not math.isfinite(thresh):
                raise ValueError(f"Invalid candidate threshold {thresh!r}")

        for stage, model in self._models.items():
            texts: list[str] = []
            y_true: list[int] = []
            for conv in dev_conversations:
                for msg in conv.messages:
                    if msg.is_system:
                        continue
                    ann = msg.stage_labels[stage]
                    if ann.label == AnnotationLabel.PRESENT:
                        texts.append(msg.text_original)
                        y_true.append(1)
                    elif ann.label == AnnotationLabel.ABSENT:
                        texts.append(msg.text_original)
                        y_true.append(0)

            if not y_true or sum(y_true) == 0 or sum(y_true) == len(y_true):
                continue

            probs = model.predict_proba(texts)
            best_f1 = -1.0
            best_thresh = 0.5
            for thresh in grid:
                tp = fp = fn = 0
                for yt, p in zip(y_true, probs):
                    pred = float(p) >= thresh
                    if yt == 1 and pred:
                        tp += 1
                    elif yt == 0 and pred:
                        fp += 1
                    elif yt == 1 and not pred:
                        fn += 1
                denom = (2 * tp) + fp + fn
                f1 = (2.0 * tp / denom) if denom > 0 else 0.0
                if f1 > best_f1 or (
                    math.isclose(f1, best_f1, rel_tol=1e-12)
                    and abs(thresh - 0.5) < abs(best_thresh - 0.5)
                ):
                    best_f1 = f1
                    best_thresh = float(thresh)

            self.thresholds[stage] = best_thresh

        return dict(self.thresholds)

    def predict_stage_proba(
        self,
        texts: Sequence[str],
        stage: GroomingStage,
    ) -> list[float]:
        """Return predicted probabilities for one fitted stage."""
        if not self._is_fitted:
            raise RuntimeError("Baseline must be fitted before prediction")
        model = self._models.get(stage)
        if model is None:
            status = self.stage_statuses[stage].status
            raise ValueError(f"Stage {stage.value!r} has no fitted model ({status})")
        return [float(p) for p in model.predict_proba(texts)]

    def predict_conversations(
        self,
        conversations: Sequence[ExportedConversationRecord],
        *,
        thresholds: Optional[Mapping[GroomingStage, float]] = None,
        hard_negative_ids: Optional[
            set[tuple[str, str]] | set[tuple[str, str, GroomingStage]]
        ] = None,
    ) -> list[StageEvaluationSample]:
        """Predict stage probabilities across fitted stages for evaluation."""
        if not self._is_fitted:
            raise RuntimeError("Baseline must be fitted before prediction")

        active_thresholds = dict(self.thresholds)
        if thresholds:
            active_thresholds.update(thresholds)

        samples: list[StageEvaluationSample] = []
        for conv in conversations:
            group_id = _resolve_group_id(conv)
            non_system_msgs = [m for m in conv.messages if not m.is_system]
            if not non_system_msgs:
                continue
            texts = [m.text_original for m in non_system_msgs]

            for stage, model in self._models.items():
                probs = model.predict_proba(texts)
                thresh = active_thresholds[stage]
                for msg, prob_val in zip(non_system_msgs, probs):
                    prob = float(max(0.0, min(1.0, prob_val)))
                    ann = msg.stage_labels[stage]
                    samples.append(
                        StageEvaluationSample(
                            conversation_id=conv.conversation_id,
                            message_id=msg.message_id,
                            stage=stage,
                            true_label=ann.label,
                            probability=prob,
                            predicted=(prob >= thresh),
                            group_id=group_id,
                            is_hard_negative=_resolve_hard_negative_flag(
                                conv.conversation_id,
                                msg.message_id,
                                stage,
                                hard_negative_ids,
                            ),
                        )
                    )
        return samples
