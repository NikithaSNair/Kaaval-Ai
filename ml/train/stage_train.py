"""D5 Multilingual, Multi-Label Stage Classification Pipeline for KAAVAL-AI.

Investigator decision-support pipeline only: model outputs are never presented as
proof of grooming or criminal activity.

Reuses D2 schemas, validators, split logic, and leakage checks (`ml.data.*`) as well as
D3 metrics and result serialization (`ml.eval.*`, `ml.train.baselines`).
"""

from __future__ import annotations

import argparse
from collections import defaultdict
from enum import Enum
import importlib
import json
import logging
import math
from pathlib import Path
import random
import re
import subprocess
from typing import Any, Literal, Mapping, Optional, Protocol, Sequence
import unicodedata

import numpy as np
from pydantic import BaseModel, ConfigDict, Field, field_validator, model_validator
import yaml

from ml.data.export import (
    ExportedConversationRecord,
    ExportedMessageRecord,
)
from ml.data.leakage import LeakageReport, detect_leakage
from ml.data.schemas import (
    AnnotationLabel,
    AnnotationSource,
    ConversationRecord,
    GroomingStage,
    MessageRecord,
    StrictModel,
    compute_text_sha256,
    validate_identifier,
    verify_text_sha256,
)
from ml.data.split import (
    PARTITIONS,
    build_conversation_groups,
    split_conversations,
)
from ml.eval.metrics import (
    DatasetEvaluationSummary,
    StageEvaluationSample,
    evaluate_predictions,
    evaluate_stage_samples,
)
from ml.eval.results import (
    EvaluationResultArtifact,
    build_evaluation_result,
)
from ml.train.baselines import (
    _resolve_group_id,
    load_exported_manifest,
    load_exported_partition,
)


logger = logging.getLogger("kaaval.d5.stage_train")

STAGE_NAMES: tuple[GroomingStage, ...] = (
    GroomingStage.TRUST,
    GroomingStage.ISOLATION,
    GroomingStage.SECRECY,
    GroomingStage.SEXUALIZATION,
    GroomingStage.COERCION,
)
ALLOWED_HUMAN_SOURCES: frozenset[AnnotationSource] = frozenset(
    {
        AnnotationSource.HUMAN_ANNOTATOR,
        AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR,
        AnnotationSource.QUALIFIED_HUMAN_EXPERT,
    }
)
INVESTIGATOR_SUPPORT_DISCLAIMER = (
    "Investigator decision-support signal only; model predictions do not constitute "
    "proof of grooming or criminal activity."
)
DEFAULT_STAGE_CONFIG_PATH = (
    Path(__file__).resolve().parent.parent / "configs" / "stage.yaml"
)

InputMode = Literal["original", "normalized", "both"]
UnicodeNormForm = Literal["NFC", "NFKC"]
LanguageMetadataSource = Literal["human_metadata", "lid_metadata_artifact"]
UNSPECIFIED_LANGUAGE_FORM = "unspecified"

_HORIZONTAL_WS_RE = re.compile(r"[^\S\r\n]+")
_LINE_BREAK_RE = re.compile(r"\r\n|\r")
_BLANK_LINES_RE = re.compile(r"\n{3,}")


class PartitionLeakageError(ValueError):
    """Raised when template-family leakage, D2 leakage failure, or dev/test augmentation occurs."""


class _StrictStageModel(BaseModel):
    """Base schema without string whitespace stripping (preserves text_original exactness)."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)


# ---------------------------------------------------------------------------
# Configuration Schemas
# ---------------------------------------------------------------------------


class StageModelConfig(_StrictStageModel):
    """Configurable HF backbone supporting MuRIL, XLM-R, IndicBERT, mBERT, etc."""

    pretrained_name: str = Field(default="google/muril-base-cased", min_length=1)
    comparison_candidates: list[str] = Field(
        default_factory=lambda: [
            "google/muril-base-cased",
            "FacebookAI/xlm-roberta-base",
        ]
    )
    architecture: Literal["sequence_classification"] = "sequence_classification"
    max_seq_length: int = Field(default=256, ge=16)
    dropout: float = Field(default=0.1, ge=0.0, lt=1.0)

    @field_validator("pretrained_name")
    @classmethod
    def _clean_backbone_name(cls, value: str) -> str:
        cleaned = value.strip()
        if not cleaned:
            raise ValueError("model.pretrained_name cannot be empty")
        return cleaned

    @field_validator("dropout")
    @classmethod
    def _validate_dropout(cls, value: float) -> float:
        if type(value) is bool or not math.isfinite(value) or value < 0.0 or value >= 1.0:
            raise ValueError("model.dropout must be finite in [0.0, 1.0)")
        return float(value)


class StageDataConfig(_StrictStageModel):
    export_dir: str = "data/exported"
    train_filename: str = "train.jsonl"
    dev_filename: str = "dev.jsonl"
    test_filename: Optional[str] = "test.jsonl"
    language_metadata_filename: Optional[str] = None
    exclude_system_messages: Literal[True] = True
    context_before: int = Field(default=0, ge=0)
    context_after: int = Field(default=0, ge=0)
    target_speaker_token: str = Field(default="[A]", min_length=1)
    other_speaker_token: str = Field(default="[B]", min_length=1)


class SplitPolicyConfig(_StrictStageModel):
    """D2-compatible 70/15/15 template-family split policy."""

    train_ratio: float = 0.70
    dev_ratio: float = 0.15
    test_ratio: float = 0.15
    split_seed: int = 42
    enforce_d2_leakage_check: bool = True

    @model_validator(mode="after")
    def _validate_ratios(self) -> "SplitPolicyConfig":
        if (
            abs(self.train_ratio - 0.70) > 1e-9
            or abs(self.dev_ratio - 0.15) > 1e-9
            or abs(self.test_ratio - 0.15) > 1e-9
        ):
            raise ValueError("split_policy ratios must match D2 70/15/15 (0.70/0.15/0.15)")
        if type(self.split_seed) is bool:
            raise ValueError("split_policy.split_seed must be an integer")
        return self


class PreprocessingConfig(StrictModel):
    """
    Conservative multilingual preprocessing configuration.
    Original evidence text, hashes, punctuation, emojis, message order, and speaker
    identities are never altered or removed. No invented Manglish slang lexicon.
    """

    input_mode: InputMode = "original"
    unicode_form: UnicodeNormForm = "NFC"
    normalize_whitespace: bool = True
    preserve_line_boundaries: bool = True
    lowercase_ascii: bool = False
    reduce_repeated_chars: bool = False
    max_char_repetition: int = Field(default=3, ge=2)
    reduce_repeated_words: bool = False
    max_word_repetition: int = Field(default=2, ge=1)
    manglish_variant_map: dict[str, str] = Field(default_factory=dict)
    manglish_case_sensitive: bool = False
    combined_separator: str = " [SEP_NORM] "

    @field_validator("combined_separator")
    @classmethod
    def _validate_separator(cls, value: str) -> str:
        if not value:
            raise ValueError("combined_separator must be non-empty")
        return value

    @field_validator("manglish_variant_map")
    @classmethod
    def _validate_variant_map(cls, value: Mapping[str, str]) -> dict[str, str]:
        cleaned: dict[str, str] = {}
        for k, v in value.items():
            key = k.strip()
            val = v.strip()
            if not key or not val:
                raise ValueError("manglish_variant_map keys and values must be non-empty")
            cleaned[key] = val
        return cleaned


class MachineTranslationHookConfig(_StrictStageModel):
    enabled: bool = False
    require_human_review: Literal[True] = True
    train_partition_only: Literal[True] = True


class DomainAdaptiveMLMHookConfig(_StrictStageModel):
    """MLM is domain-adaptive pretraining only, never labelled stage augmentation."""

    enabled: bool = False
    is_labeled_task_augmentation: Literal[False] = False
    train_partition_only: Literal[True] = True


class FewShotProtocolSpec(_StrictStageModel):
    """Few-shot learning is kept separate from ordinary training augmentation."""

    enabled: bool = False
    allowed_exemplar_partition: Literal["train"] = "train"
    k_shots: int = Field(default=0, ge=0)
    is_training_augmentation: Literal[False] = False


class AugmentationExperimentsConfig(_StrictStageModel):
    machine_translation: MachineTranslationHookConfig = Field(
        default_factory=MachineTranslationHookConfig
    )
    domain_adaptive_mlm: DomainAdaptiveMLMHookConfig = Field(
        default_factory=DomainAdaptiveMLMHookConfig
    )
    few_shot: FewShotProtocolSpec = Field(default_factory=FewShotProtocolSpec)


class StageTrainingConfig(_StrictStageModel):
    random_seed: int = 42
    seeds: list[int] = Field(default_factory=lambda: [42, 13, 2026], min_length=1)
    num_train_epochs: int = Field(default=8, ge=1)
    per_device_train_batch_size: int = Field(default=8, ge=1)
    per_device_eval_batch_size: int = Field(default=16, ge=1)
    learning_rate: float = Field(default=2.0e-5, gt=0.0)
    weight_decay: float = Field(default=0.01, ge=0.0)
    warmup_ratio: float = Field(default=0.1, ge=0.0, le=1.0)
    logging_steps: int = Field(default=25, ge=1)
    save_total_limit: int = Field(default=2, ge=1)
    early_stopping_patience: int = Field(default=2, ge=1)
    early_stopping_threshold: float = Field(default=0.001, ge=0.0)
    metric_for_best_model: Literal["eval_macro_f1", "eval_loss"] = "eval_macro_f1"
    greater_is_better: bool = True
    fp16: bool = False

    @field_validator("random_seed")
    @classmethod
    def _validate_random_seed(cls, value: int) -> int:
        if type(value) is bool:
            raise ValueError("training.random_seed must be an integer")
        return value

    @field_validator("seeds")
    @classmethod
    def _validate_seeds(cls, value: list[int]) -> list[int]:
        if len(set(value)) != len(value):
            raise ValueError("training.seeds must be unique")
        for seed in value:
            if type(seed) is bool:
                raise ValueError("training.seeds entries must be integers")
        return value

    @model_validator(mode="after")
    def _validate_metric_direction(self) -> "StageTrainingConfig":
        expected = self.metric_for_best_model == "eval_macro_f1"
        if self.greater_is_better != expected:
            raise ValueError(
                f"greater_is_better={self.greater_is_better} is inconsistent with "
                f"metric_for_best_model={self.metric_for_best_model!r}"
            )
        return self


class StageEvaluationConfig(_StrictStageModel):
    n_bootstrap: int = Field(default=1000, ge=0)
    ece_bins: int = Field(default=10, ge=1)
    language_forms: list[str] = Field(
        default_factory=lambda: ["MANGLISH", "ML_SCRIPT", "MIXED_EN_ML", "EN"]
    )


class StageThresholdTuningConfig(_StrictStageModel):
    tune_on_partition: Literal["dev"] = "dev"
    default_threshold: float = Field(default=0.5, gt=0.0, lt=1.0)
    grid_min: float = Field(default=0.05, gt=0.0, lt=1.0)
    grid_max: float = Field(default=0.95, gt=0.0, lt=1.0)
    grid_step: float = Field(default=0.05, gt=0.0, lt=1.0)

    @model_validator(mode="after")
    def _validate_grid(self) -> "StageThresholdTuningConfig":
        if self.grid_max < self.grid_min:
            raise ValueError("threshold_tuning.grid_max must be >= grid_min")
        return self


class StageOutputsConfig(_StrictStageModel):
    model_dir: str = "models/stage_muril"
    checkpoint_dir: str = "models/stage_muril_checkpoints"
    metrics_path: str = "models/stage_muril/metrics.json"
    config_snapshot_path: str = "models/stage_muril/training_config.json"
    model_card_path: str = "models/stage_muril/model_card.md"
    results_dir: str = "ml/results"


class StageConfig(_StrictStageModel):
    """Complete validated YAML configuration for D5 stage classification."""

    schema_version: Literal["1.0"] = "1.0"
    model: StageModelConfig
    stages: list[GroomingStage]
    data: StageDataConfig
    split_policy: SplitPolicyConfig = Field(default_factory=SplitPolicyConfig)
    preprocessing: PreprocessingConfig = Field(default_factory=PreprocessingConfig)
    augmentation_experiments: AugmentationExperimentsConfig = Field(
        default_factory=AugmentationExperimentsConfig
    )
    training: StageTrainingConfig
    evaluation: StageEvaluationConfig = Field(default_factory=StageEvaluationConfig)
    threshold_tuning: StageThresholdTuningConfig
    outputs: StageOutputsConfig

    @field_validator("stages")
    @classmethod
    def _validate_stages(cls, value: list[GroomingStage]) -> list[GroomingStage]:
        if tuple(value) != STAGE_NAMES:
            raise ValueError(f"stages must match {[s.value for s in STAGE_NAMES]!r}")
        return value


def load_stage_config(path: Path = DEFAULT_STAGE_CONFIG_PATH) -> StageConfig:
    """Load and strictly validate D5 YAML configuration."""
    with path.open("r", encoding="utf-8") as handle:
        raw = yaml.safe_load(handle)
    if not isinstance(raw, Mapping):
        raise ValueError(f"Configuration file {path} must contain a YAML mapping")
    return StageConfig.model_validate(raw)


# ---------------------------------------------------------------------------
# Non-Destructive Conservative Multilingual Preprocessing
# ---------------------------------------------------------------------------


class PreprocessedMessage(BaseModel):
    """Non-destructive representation keeping original text and hashes byte-for-byte intact."""

    model_config = ConfigDict(extra="forbid", validate_assignment=True)

    text_original: str
    text_normalized: str
    model_input_text: str
    input_mode: InputMode
    original_evidence_sha256: Optional[str] = None
    dataset_text_sha256: str

    @model_validator(mode="after")
    def _verify_original_integrity(self) -> "PreprocessedMessage":
        if not verify_text_sha256(self.text_original, self.dataset_text_sha256):
            raise ValueError(
                "dataset_text_sha256 does not match untouched SHA-256 of text_original"
            )
        return self


def _collapse_repeated_base_letters(text: str, *, max_repeat: int) -> str:
    """
    Cap consecutive identical standalone Unicode letters (`L*`) without touching
    combining marks (`M*` e.g. Malayalam vowel signs/virama), digits, punctuation,
    emojis, or whitespace.
    """
    out: list[str] = []
    run_char: Optional[str] = None
    run_len = 0
    for ch in text:
        is_letter = unicodedata.category(ch).startswith("L")
        if is_letter and ch == run_char:
            run_len += 1
            if run_len <= max_repeat:
                out.append(ch)
        else:
            run_char = ch if is_letter else None
            run_len = 1 if is_letter else 0
            out.append(ch)
    return "".join(out)


def _is_word_char(ch: str) -> bool:
    """True for Unicode letters, digits, combining marks (Indic matras/virama), and ZWJ/ZWNJ."""
    return unicodedata.category(ch)[0] in ("L", "N", "M") or ch in ("\u200c", "\u200d")


def _tokenize_line_unicode(line: str) -> list[str]:
    """Split a line into word tokens (preserving Indic combining marks), whitespace runs, or punctuation."""
    tokens: list[str] = []
    idx = 0
    n = len(line)
    while idx < n:
        ch = line[idx]
        if ch.isspace():
            end = idx + 1
            while end < n and line[end].isspace():
                end += 1
            tokens.append(line[idx:end])
            idx = end
        elif _is_word_char(ch):
            end = idx + 1
            while end < n and _is_word_char(line[end]):
                end += 1
            tokens.append(line[idx:end])
            idx = end
        else:
            tokens.append(ch)
            idx += 1
    return tokens


def _is_word_only_token(token: str) -> bool:
    """True when token contains letters/digits/combining marks and no punctuation/symbol chars."""
    return bool(token) and not token.isspace() and all(_is_word_char(ch) for ch in token)


def _collapse_repeated_words(text: str, *, max_word_repeat: int) -> str:
    """
    Cap consecutive identical whole-word tokens separated solely by horizontal whitespace
    within each line, preserving punctuation boundaries, emojis, Indic combining marks,
    and line breaks.
    """
    lines_out: list[str] = []
    for line in text.split("\n"):
        chunks = _tokenize_line_unicode(line)
        kept: list[str] = []
        last_word: Optional[str] = None
        run_len = 0
        pending_ws: Optional[str] = None

        for chunk in chunks:
            if chunk.isspace():
                if kept:
                    pending_ws = chunk
                continue

            if _is_word_only_token(chunk):
                if chunk == last_word and pending_ws is not None:
                    run_len += 1
                    if run_len <= max_word_repeat:
                        kept.append(pending_ws)
                        kept.append(chunk)
                else:
                    if pending_ws is not None and kept:
                        kept.append(pending_ws)
                    kept.append(chunk)
                    last_word = chunk
                    run_len = 1
                pending_ws = None
            else:
                if pending_ws is not None and kept:
                    kept.append(pending_ws)
                kept.append(chunk)
                last_word = None
                run_len = 0
                pending_ws = None

        lines_out.append("".join(kept))
    return "\n".join(lines_out)


def _apply_variant_map(
    text: str,
    variant_map: Mapping[str, str],
    *,
    case_sensitive: bool,
) -> str:
    if not variant_map:
        return text
    lookup = (
        dict(variant_map)
        if case_sensitive
        else {k.lower(): v for k, v in variant_map.items()}
    )
    out: list[str] = []
    for tok in _tokenize_line_unicode(text):
        key = tok if case_sensitive else tok.lower()
        out.append(lookup.get(key, tok))
    return "".join(out)


def normalize_text(text: str, config: PreprocessingConfig) -> str:
    """
    Deterministically compute normalized text without modifying caller inputs.
    Preserves punctuation, emojis, negation, line boundaries, and does not auto-translate.
    """
    normalized = unicodedata.normalize(config.unicode_form, text)

    if config.normalize_whitespace:
        normalized = _LINE_BREAK_RE.sub("\n", normalized)
        if config.preserve_line_boundaries:
            lines = [
                _HORIZONTAL_WS_RE.sub(" ", line).strip()
                for line in normalized.split("\n")
            ]
            normalized = "\n".join(lines).strip()
            normalized = _BLANK_LINES_RE.sub("\n\n", normalized)
        else:
            normalized = _HORIZONTAL_WS_RE.sub(" ", normalized.replace("\n", " ")).strip()

    if config.lowercase_ascii:
        normalized = "".join(
            ch.lower() if ("A" <= ch <= "Z") else ch for ch in normalized
        )

    if config.reduce_repeated_chars:
        normalized = _collapse_repeated_base_letters(
            normalized, max_repeat=config.max_char_repetition
        )

    if config.reduce_repeated_words:
        normalized = _collapse_repeated_words(
            normalized, max_word_repeat=config.max_word_repetition
        )

    if config.manglish_variant_map:
        normalized = _apply_variant_map(
            normalized,
            config.manglish_variant_map,
            case_sensitive=config.manglish_case_sensitive,
        )

    if text.strip() and not normalized.strip():
        raise ValueError("Normalization produced empty output for non-empty input text")

    return normalized


def format_model_input_text(
    text_original: str,
    text_normalized: str,
    config: PreprocessingConfig,
) -> str:
    """Select original, normalized, or original+normalized input representation."""
    if config.input_mode == "original":
        return text_original
    if config.input_mode == "normalized":
        return text_normalized
    if config.input_mode == "both":
        return f"{text_original}{config.combined_separator}{text_normalized}"
    raise ValueError(f"Unsupported input_mode {config.input_mode!r}")


def preprocess_text(
    text: str,
    config: PreprocessingConfig,
    *,
    original_evidence_sha256: Optional[str] = None,
    dataset_text_sha256: Optional[str] = None,
) -> PreprocessedMessage:
    """Create a PreprocessedMessage while preserving original evidence text and hashes."""
    expected_sha = compute_text_sha256(text)
    if dataset_text_sha256 is not None and dataset_text_sha256 != expected_sha:
        raise ValueError(
            "Existing dataset_text_sha256 does not match untouched text_original"
        )
    text_norm = normalize_text(text, config)
    model_text = format_model_input_text(text, text_norm, config)
    return PreprocessedMessage(
        text_original=text,
        text_normalized=text_norm,
        model_input_text=model_text,
        input_mode=config.input_mode,
        original_evidence_sha256=original_evidence_sha256,
        dataset_text_sha256=expected_sha,
    )


def preprocess_exported_message(
    message: ExportedMessageRecord,
    config: PreprocessingConfig,
) -> PreprocessedMessage:
    """Preprocess an ExportedMessageRecord without mutating original evidence or hashes."""
    return preprocess_text(
        message.text_original,
        config,
        original_evidence_sha256=message.original_evidence_sha256,
        dataset_text_sha256=message.dataset_text_sha256,
    )


# ---------------------------------------------------------------------------
# Leakage-Resistant Splitting, Augmentation Hooks, and D2 Pre-Training Guards
# ---------------------------------------------------------------------------


class AugmentationMethod(str, Enum):
    """Supported provenance tags for future training-only augmentation experiments."""

    PARAPHRASE = "paraphrase"
    SPELLING_VARIANT = "spelling_variant"
    MACHINE_TRANSLATION_REVIEWED = "machine_translation_reviewed"
    DOMAIN_ADAPTIVE_MLM = "domain_adaptive_mlm"


class AugmentationProvenance(StrictModel):
    """
    Required provenance record for every training-only derivative conversation.
    Enforces:
      - source family belongs to `train`;
      - MT requires `human_reviewed=True`;
      - MLM is domain-adaptive pretraining only, never labelled task augmentation;
      - few-shot is never registered as ordinary training augmentation.
    """

    augmented_conversation_id: str
    source_conversation_id: str
    source_template_family: str
    source_root_conversation_id: Optional[str] = None
    source_partition: Literal["train", "dev", "test"]
    target_partition: Literal["train"] = "train"
    method: AugmentationMethod
    human_reviewed: bool = False
    is_few_shot: Literal[False] = False

    @field_validator(
        "augmented_conversation_id",
        "source_conversation_id",
        "source_template_family",
    )
    @classmethod
    def _clean_ids(cls, value: str) -> str:
        return validate_identifier(value)

    @model_validator(mode="after")
    def _validate_experiment_semantics(self) -> "AugmentationProvenance":
        if self.method == AugmentationMethod.DOMAIN_ADAPTIVE_MLM:
            raise PartitionLeakageError(
                "Domain-adaptive MLM is pretraining only and cannot be registered as "
                "labelled stage-classification task augmentation"
            )
        if (
            self.method == AugmentationMethod.MACHINE_TRANSLATION_REVIEWED
            and not self.human_reviewed
        ):
            raise PartitionLeakageError(
                f"Machine translation augmentation {self.augmented_conversation_id!r} "
                "must be human-reviewed (`human_reviewed=True`) before training use"
            )
        return self


class AugmentationAdapter(Protocol):
    """Hook interface for future training-only augmentation generators (unimplemented in D5)."""

    def generate_training_derivatives(
        self,
        train_conversations: Sequence[ConversationRecord | ExportedConversationRecord],
        split_plan: "SourceSplitPlan",
    ) -> tuple[
        list[ConversationRecord | ExportedConversationRecord],
        list[AugmentationProvenance],
    ]:
        ...


class SourceSplitPlan(StrictModel):
    """Pre-augmentation 70/15/15 split built via D2 `split_conversations`."""

    conversation_to_partition: dict[str, Literal["train", "dev", "test"]]
    family_to_partition: dict[str, Literal["train", "dev", "test"]]
    conversation_to_family: dict[str, Optional[str]]
    groups: list[list[str]]


class FamilyLeakageCheckResult(StrictModel):
    passed: bool
    train_families: list[str]
    dev_families: list[str]
    test_families: list[str]
    overlapping_families: list[str]
    augmented_count: int
    d2_leakage_error_count: int = 0
    d2_leakage_warning_count: int = 0


class UnseenFamilySummary(StrictModel):
    seen_train_families: list[str]
    seen_eval_families: list[str]
    unseen_eval_families: list[str]
    seen_conversation_ids: list[str]
    unseen_conversation_ids: list[str]
    missing_family_conversation_ids: list[str]


def split_source_conversations_before_augmentation(
    conversations: Sequence[ConversationRecord],
    *,
    seed: int = 42,
) -> SourceSplitPlan:
    """Split source conversations into 70/15/15 train/dev/test BEFORE any augmentation via D2."""
    groups = build_conversation_groups(conversations)
    assignments = split_conversations(conversations, seed=seed)

    family_to_part: dict[str, Literal["train", "dev", "test"]] = {}
    conv_to_family: dict[str, Optional[str]] = {}
    typed_assign: dict[str, Literal["train", "dev", "test"]] = {}

    for conv in conversations:
        cid = conv.conversation_id
        part = assignments[cid]
        if part not in PARTITIONS:
            raise PartitionLeakageError(f"Invalid partition {part!r} for {cid!r}")
        typed_part: Literal["train", "dev", "test"] = part  # type: ignore[assignment]
        typed_assign[cid] = typed_part
        conv_to_family[cid] = conv.template_family

        if conv.template_family is not None:
            existing = family_to_part.get(conv.template_family)
            if existing is not None and existing != typed_part:
                raise PartitionLeakageError(
                    f"Template family {conv.template_family!r} spans {existing} and {typed_part}"
                )
            family_to_part[conv.template_family] = typed_part

    return SourceSplitPlan(
        conversation_to_partition=typed_assign,
        family_to_partition=family_to_part,
        conversation_to_family=conv_to_family,
        groups=groups,
    )


def validate_augmented_records_for_training(
    split_plan: SourceSplitPlan,
    augmented_conversations: Sequence[ConversationRecord | ExportedConversationRecord],
    provenances: Sequence[AugmentationProvenance],
) -> list[AugmentationProvenance]:
    """
    Enforce training-only augmentation and zero dev/test leakage:
      - rejects augmented records targeting `dev` or `test`;
      - rejects missing or non-train source conversations/families;
      - ensures derivatives retain their source `template_family`.
    """
    prov_by_id: dict[str, AugmentationProvenance] = {}
    for prov in provenances:
        if prov.augmented_conversation_id in prov_by_id:
            raise PartitionLeakageError(
                f"Duplicate provenance for {prov.augmented_conversation_id!r}"
            )
        prov_by_id[prov.augmented_conversation_id] = prov

    validated: list[AugmentationProvenance] = []
    for conv in augmented_conversations:
        cid = conv.conversation_id
        if isinstance(conv, ExportedConversationRecord) and conv.partition != "train":
            raise PartitionLeakageError(
                f"Augmentation forbidden in partition {conv.partition!r} ({cid!r})"
            )
        if cid in split_plan.conversation_to_partition:
            raise PartitionLeakageError(
                f"Augmented conversation {cid!r} collides with source ID"
            )

        prov = prov_by_id.get(cid)
        if prov is None:
            raise PartitionLeakageError(
                f"Augmented conversation {cid!r} missing AugmentationProvenance"
            )
        if prov.source_partition != "train":
            raise PartitionLeakageError(
                f"Augmentation {cid!r} references non-train source partition {prov.source_partition!r}"
            )
        actual_src_part = split_plan.conversation_to_partition.get(prov.source_conversation_id)
        if actual_src_part != "train":
            raise PartitionLeakageError(
                f"Augmentation {cid!r} source {prov.source_conversation_id!r} belongs to "
                f"{actual_src_part!r}, not 'train'"
            )
        family_part = split_plan.family_to_partition.get(prov.source_template_family)
        if family_part != "train":
            raise PartitionLeakageError(
                f"Augmentation {cid!r} source template_family {prov.source_template_family!r} "
                f"belongs to {family_part!r}, not 'train'"
            )
        src_fam = split_plan.conversation_to_family.get(prov.source_conversation_id)
        if src_fam is not None and src_fam != prov.source_template_family:
            raise PartitionLeakageError(
                f"Augmentation {cid!r} family {prov.source_template_family!r} does not match "
                f"source conversation family {src_fam!r}"
            )
        if conv.template_family != prov.source_template_family:
            raise PartitionLeakageError(
                f"Derivative {cid!r} template_family {conv.template_family!r} must match "
                f"source_template_family {prov.source_template_family!r}"
            )
        validated.append(prov)

    if len(validated) != len(prov_by_id):
        matched = {p.augmented_conversation_id for p in validated}
        extra = sorted(set(prov_by_id) - matched)
        raise PartitionLeakageError(f"Orphan AugmentationProvenance entries: {extra}")

    return validated


def _collect_families(
    conversations: Sequence[ConversationRecord | ExportedConversationRecord],
) -> set[str]:
    return {c.template_family for c in conversations if c.template_family is not None}


def _exported_to_d2_conversation(conv: ExportedConversationRecord) -> ConversationRecord:
    """Convert ExportedConversationRecord to D2 ConversationRecord for D2 leakage checks."""
    msgs = [
        MessageRecord(
            message_id=m.message_id,
            speaker_id=m.speaker_id,
            content=m.text_original,
            is_system=m.is_system,
            original_evidence_sha256=m.original_evidence_sha256,
            dataset_text_sha256=m.dataset_text_sha256,
        )
        for m in conv.messages
    ]
    return ConversationRecord(
        conversation_id=conv.conversation_id,
        target_actor_id=conv.target_actor_id,
        template_family=conv.template_family,
        root_conversation_id=conv.root_conversation_id,
        messages=msgs,
    )


def verify_no_family_leakage(
    train_conversations: Sequence[ConversationRecord | ExportedConversationRecord],
    dev_conversations: Sequence[ConversationRecord | ExportedConversationRecord],
    test_conversations: Sequence[ConversationRecord | ExportedConversationRecord],
    *,
    augmented_provenances: Sequence[AugmentationProvenance] = (),
    run_d2_leakage_check: bool = True,
) -> FamilyLeakageCheckResult:
    """
    Fail-closed verification of:
      1. Disjoint `template_family` partitions across train/dev/test.
      2. Augmentation provenance restricted strictly to train source families.
      3. D2 `detect_leakage()` cross-partition checks when Exported/Conversation records allow.
    """
    for conv in dev_conversations:
        if isinstance(conv, ExportedConversationRecord) and conv.partition != "dev":
            raise PartitionLeakageError(
                f"Expected dev partition for {conv.conversation_id!r}, got {conv.partition!r}"
            )
    for conv in test_conversations:
        if isinstance(conv, ExportedConversationRecord) and conv.partition != "test":
            raise PartitionLeakageError(
                f"Expected test partition for {conv.conversation_id!r}, got {conv.partition!r}"
            )

    train_fams = _collect_families(train_conversations)
    dev_fams = _collect_families(dev_conversations)
    test_fams = _collect_families(test_conversations)

    overlap = sorted(
        (train_fams & dev_fams) | (train_fams & test_fams) | (dev_fams & test_fams)
    )
    if overlap:
        raise PartitionLeakageError(
            f"Overlapping template_family across partitions: {overlap}"
        )

    for prov in augmented_provenances:
        if prov.source_partition != "train":
            raise PartitionLeakageError(
                f"Augmentation {prov.augmented_conversation_id!r} has non-train source_partition "
                f"{prov.source_partition!r}"
            )
        if prov.source_template_family in dev_fams or prov.source_template_family in test_fams:
            raise PartitionLeakageError(
                f"Augmentation {prov.augmented_conversation_id!r} source family "
                f"{prov.source_template_family!r} appears in dev/test"
            )
        if prov.source_template_family not in train_fams:
            raise PartitionLeakageError(
                f"Augmentation {prov.augmented_conversation_id!r} source family "
                f"{prov.source_template_family!r} missing from train partition"
            )

    d2_errors = 0
    d2_warnings = 0
    if run_d2_leakage_check:
        d2_convs: list[ConversationRecord] = []
        split_map: dict[str, str] = {}
        for part_name, seq in (
            ("train", train_conversations),
            ("dev", dev_conversations),
            ("test", test_conversations),
        ):
            for c in seq:
                rec = (
                    _exported_to_d2_conversation(c)
                    if isinstance(c, ExportedConversationRecord)
                    else c
                )
                d2_convs.append(rec)
                split_map[rec.conversation_id] = part_name

        if d2_convs:
            report: LeakageReport = detect_leakage(d2_convs, split_map)
            d2_errors = report.error_count
            d2_warnings = report.warning_count
            if not report.passed:
                rule_ids = sorted({f.rule_id for f in report.findings})
                raise PartitionLeakageError(
                    f"D2 leakage check failed with {report.error_count} error(s): {rule_ids}"
                )

    return FamilyLeakageCheckResult(
        passed=True,
        train_families=sorted(train_fams),
        dev_families=sorted(dev_fams),
        test_families=sorted(test_fams),
        overlapping_families=[],
        augmented_count=len(augmented_provenances),
        d2_leakage_error_count=d2_errors,
        d2_leakage_warning_count=d2_warnings,
    )


def identify_unseen_template_families(
    train_conversations: Sequence[ConversationRecord | ExportedConversationRecord],
    eval_conversations: Sequence[ConversationRecord | ExportedConversationRecord],
    *,
    train_augmented_provenances: Sequence[AugmentationProvenance] = (),
) -> UnseenFamilySummary:
    """Identify evaluation conversations whose template_family was unseen during training."""
    seen_train = _collect_families(train_conversations) | {
        prov.source_template_family for prov in train_augmented_provenances
    }
    seen_eval_fams: set[str] = set()
    unseen_eval_fams: set[str] = set()
    seen_ids: list[str] = []
    unseen_ids: list[str] = []
    missing_ids: list[str] = []

    for conv in eval_conversations:
        fam = conv.template_family
        if fam is None:
            missing_ids.append(conv.conversation_id)
            continue
        if fam in seen_train:
            seen_eval_fams.add(fam)
            seen_ids.append(conv.conversation_id)
        else:
            unseen_eval_fams.add(fam)
            unseen_ids.append(conv.conversation_id)

    return UnseenFamilySummary(
        seen_train_families=sorted(seen_train),
        seen_eval_families=sorted(seen_eval_fams),
        unseen_eval_families=sorted(unseen_eval_fams),
        seen_conversation_ids=sorted(seen_ids),
        unseen_conversation_ids=sorted(unseen_ids),
        missing_family_conversation_ids=sorted(missing_ids),
    )


# ---------------------------------------------------------------------------
# D2 Contract Enforcement & Message-Level Multi-Label Dataset Construction
# ---------------------------------------------------------------------------


class StageMessageExample(_StrictStageModel):
    """
    One message-level multi-label training/evaluation item grounded in D2 exports.
    `unknown` and `not_applicable` labels have `label_mask == 0.0` (masked from loss).
    """

    conversation_id: str
    message_id: str
    group_id: str
    template_family: Optional[str] = None
    partition: Literal["train", "dev", "test"]
    is_target_actor: bool
    input_text: str
    preprocessed: PreprocessedMessage
    targets: list[float] = Field(min_length=5, max_length=5)
    label_mask: list[float] = Field(min_length=5, max_length=5)
    true_labels: dict[GroomingStage, AnnotationLabel]


def _encode_message_stage_label(label: AnnotationLabel) -> tuple[float, float]:
    """Map D2 label to `(target, mask)` masking `unknown` and `not_applicable`."""
    if label == AnnotationLabel.PRESENT:
        return 1.0, 1.0
    if label == AnnotationLabel.ABSENT:
        return 0.0, 1.0
    if label in (AnnotationLabel.UNKNOWN, AnnotationLabel.NOT_APPLICABLE):
        return 0.0, 0.0
    raise ValueError(f"Unsupported AnnotationLabel: {label!r}")


def _validate_exported_message_contract(
    conv: ExportedConversationRecord,
    msg: ExportedMessageRecord,
) -> None:
    """Enforce D2 target-actor rules and human-only provenance on exported messages."""
    expected_target = msg.speaker_id == conv.target_actor_id
    if msg.is_target_actor != expected_target:
        raise ValueError(
            f"{conv.conversation_id}/{msg.message_id}: is_target_actor={msg.is_target_actor} "
            f"conflicts with speaker_id={msg.speaker_id!r} vs target_actor_id={conv.target_actor_id!r}"
        )

    for stage in STAGE_NAMES:
        ann = msg.stage_labels[stage]
        if msg.is_target_actor:
            if ann.label == AnnotationLabel.NOT_APPLICABLE:
                raise ValueError(
                    f"{conv.conversation_id}/{msg.message_id}/{stage.value}: "
                    "target actor messages cannot use NOT_APPLICABLE"
                )
        else:
            if ann.label != AnnotationLabel.NOT_APPLICABLE:
                raise ValueError(
                    f"{conv.conversation_id}/{msg.message_id}/{stage.value}: "
                    "non-target actor messages must use NOT_APPLICABLE"
                )

        if not ann.provenance.label_sources:
            raise ValueError(
                f"{conv.conversation_id}/{msg.message_id}/{stage.value}: missing label_sources"
            )
        for src in ann.provenance.label_sources:
            if src not in ALLOWED_HUMAN_SOURCES:
                raise ValueError(
                    f"{conv.conversation_id}/{msg.message_id}/{stage.value}: "
                    f"disallowed non-human label source {src!r}"
                )


def _format_speaker_message_line(
    msg: ExportedMessageRecord,
    preprocessed: PreprocessedMessage,
    *,
    target_speaker_token: str,
    other_speaker_token: str,
) -> str:
    speaker_tok = (
        target_speaker_token if msg.is_target_actor else other_speaker_token
    )
    return f"{speaker_tok} {preprocessed.model_input_text}"


def build_stage_message_examples(
    conversations: Sequence[ExportedConversationRecord],
    data_cfg: StageDataConfig,
    preproc_cfg: PreprocessingConfig,
    *,
    drop_fully_masked: bool = False,
) -> list[StageMessageExample]:
    """
    Build message-level multi-label examples from validated D2 exported conversations.
    Excludes system messages, enforces D2 contract, preserves order & original hashes.
    """
    if not data_cfg.exclude_system_messages:
        raise ValueError("System messages must remain excluded")

    examples: list[StageMessageExample] = []

    for conv in conversations:
        non_system = [m for m in conv.messages if not m.is_system]
        if not non_system:
            continue

        group_id = _resolve_group_id(conv)
        preprocessed_msgs = [
            preprocess_exported_message(msg, preproc_cfg) for msg in non_system
        ]

        for idx, (msg, pre) in enumerate(zip(non_system, preprocessed_msgs)):
            _validate_exported_message_contract(conv, msg)

            targets: list[float] = []
            mask: list[float] = []
            true_labels: dict[GroomingStage, AnnotationLabel] = {}

            for stage in STAGE_NAMES:
                lbl = msg.stage_labels[stage].label
                tgt, msk = _encode_message_stage_label(lbl)
                targets.append(tgt)
                mask.append(msk)
                true_labels[stage] = lbl

            if drop_fully_masked and sum(mask) == 0.0:
                continue

            target_line = _format_speaker_message_line(
                msg,
                pre,
                target_speaker_token=data_cfg.target_speaker_token,
                other_speaker_token=data_cfg.other_speaker_token,
            )

            if data_cfg.context_before == 0 and data_cfg.context_after == 0:
                input_text = target_line
            else:
                parts: list[str] = []
                start = max(0, idx - data_cfg.context_before)
                end = min(len(non_system), idx + data_cfg.context_after + 1)
                for ctx_idx in range(start, idx):
                    ctx_line = _format_speaker_message_line(
                        non_system[ctx_idx],
                        preprocessed_msgs[ctx_idx],
                        target_speaker_token=data_cfg.target_speaker_token,
                        other_speaker_token=data_cfg.other_speaker_token,
                    )
                    parts.append(f"[CTX] {ctx_line}")
                parts.append(f"[TARGET_MSG] {target_line} [/TARGET_MSG]")
                for ctx_idx in range(idx + 1, end):
                    ctx_line = _format_speaker_message_line(
                        non_system[ctx_idx],
                        preprocessed_msgs[ctx_idx],
                        target_speaker_token=data_cfg.target_speaker_token,
                        other_speaker_token=data_cfg.other_speaker_token,
                    )
                    parts.append(f"[CTX] {ctx_line}")
                input_text = "\n".join(parts)

            examples.append(
                StageMessageExample(
                    conversation_id=conv.conversation_id,
                    message_id=msg.message_id,
                    group_id=group_id,
                    template_family=conv.template_family,
                    partition=conv.partition,
                    is_target_actor=msg.is_target_actor,
                    input_text=input_text,
                    preprocessed=pre,
                    targets=targets,
                    label_mask=mask,
                    true_labels=true_labels,
                )
            )

    return examples


def compute_masked_bce_loss_numpy(
    logits: np.ndarray,
    targets: np.ndarray,
    label_mask: np.ndarray,
) -> float:
    """
    Numerically stable masked BCE with logits over eligible (`mask == 1.0`) entries only.
    Unknown and not_applicable (`mask == 0.0`) contribute zero loss and zero weight.
    """
    if logits.shape != targets.shape or logits.shape != label_mask.shape:
        raise ValueError("logits, targets, and label_mask must have identical shape")
    per_elem = np.maximum(logits, 0.0) - logits * targets + np.log1p(
        np.exp(-np.abs(logits))
    )
    masked = per_elem * label_mask
    denom = float(np.sum(label_mask))
    if denom <= 0.0:
        return 0.0
    return float(np.sum(masked) / denom)


# ---------------------------------------------------------------------------
# D3-Backed Evaluation, Language Subgroup, and Unseen-Family Reporting
# ---------------------------------------------------------------------------


class MessageLanguageMetadata(StrictModel):
    """External language/script metadata (kept strictly separate from D4 dataset & stage labels)."""

    conversation_id: str
    message_id: Optional[str] = None
    language_script: str
    source: LanguageMetadataSource = "human_metadata"

    @field_validator("conversation_id", "language_script")
    @classmethod
    def _clean_required(cls, value: str) -> str:
        return validate_identifier(value)

    @field_validator("message_id")
    @classmethod
    def _clean_optional_msg(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return validate_identifier(value)


class StageLabelCounts(StrictModel):
    present: int = 0
    absent: int = 0
    unknown: int = 0
    not_applicable: int = 0
    total: int = 0


class LabelPolicyCounts(StrictModel):
    overall: StageLabelCounts
    by_stage: dict[GroomingStage, StageLabelCounts]


class StageSubgroupEvaluationReport(StrictModel):
    """Complete evaluation report backed entirely by D3 `evaluate_predictions`."""

    overall: DatasetEvaluationSummary
    label_policy_counts: LabelPolicyCounts
    by_language_script: dict[str, DatasetEvaluationSummary] = Field(default_factory=dict)
    language_script_sample_counts: dict[str, int] = Field(default_factory=dict)
    unspecified_language_sample_count: int = 0
    unseen_template_families: Optional[DatasetEvaluationSummary] = None
    seen_template_families: Optional[DatasetEvaluationSummary] = None
    seen_family_names: list[str] = Field(default_factory=list)
    unseen_family_names: list[str] = Field(default_factory=list)


def compute_label_policy_counts(
    samples: Sequence[StageEvaluationSample],
) -> LabelPolicyCounts:
    per_stage_raw: dict[GroomingStage, dict[str, int]] = {
        stage: {"present": 0, "absent": 0, "unknown": 0, "not_applicable": 0, "total": 0}
        for stage in GroomingStage
    }
    overall_raw = {"present": 0, "absent": 0, "unknown": 0, "not_applicable": 0, "total": 0}

    for sample in samples:
        bucket = per_stage_raw[sample.stage]
        key = sample.true_label.value
        bucket[key] += 1
        bucket["total"] += 1
        overall_raw[key] += 1
        overall_raw["total"] += 1

    return LabelPolicyCounts(
        overall=StageLabelCounts(**overall_raw),
        by_stage={stage: StageLabelCounts(**vals) for stage, vals in per_stage_raw.items()},
    )


def build_language_lookup(
    metadata_records: Sequence[MessageLanguageMetadata],
) -> tuple[dict[tuple[str, str], str], dict[str, str]]:
    by_message: dict[tuple[str, str], str] = {}
    by_conversation: dict[str, str] = {}
    for rec in metadata_records:
        if rec.message_id is not None:
            key = (rec.conversation_id, rec.message_id)
            if key in by_message and by_message[key] != rec.language_script:
                raise ValueError(f"Conflicting language_script metadata for {key}")
            by_message[key] = rec.language_script
        else:
            if (
                rec.conversation_id in by_conversation
                and by_conversation[rec.conversation_id] != rec.language_script
            ):
                raise ValueError(
                    f"Conflicting conversation language_script metadata for {rec.conversation_id!r}"
                )
            by_conversation[rec.conversation_id] = rec.language_script
    return by_message, by_conversation


def message_predictions_to_eval_samples(
    examples: Sequence[StageMessageExample],
    probabilities: np.ndarray,
    *,
    hard_negative_ids: Optional[
        set[tuple[str, str]] | set[tuple[str, str, GroomingStage]]
    ] = None,
) -> list[StageEvaluationSample]:
    """Convert `(N, 5)` probabilities into D3 `StageEvaluationSample` rows (no raw text)."""
    if len(examples) != probabilities.shape[0]:
        raise ValueError("examples length must match probabilities row count")
    if probabilities.ndim != 2 or probabilities.shape[1] != len(STAGE_NAMES):
        raise ValueError(f"probabilities must have shape (N, {len(STAGE_NAMES)})")

    samples: list[StageEvaluationSample] = []
    for row_idx, ex in enumerate(examples):
        for stage_idx, stage in enumerate(STAGE_NAMES):
            is_hn = bool(
                hard_negative_ids
                and (
                    (ex.conversation_id, ex.message_id) in hard_negative_ids  # type: ignore[operator]
                    or (ex.conversation_id, ex.message_id, stage) in hard_negative_ids  # type: ignore[operator]
                )
            )
            samples.append(
                StageEvaluationSample(
                    conversation_id=ex.conversation_id,
                    message_id=ex.message_id,
                    stage=stage,
                    true_label=ex.true_labels[stage],
                    probability=float(probabilities[row_idx, stage_idx]),
                    group_id=ex.group_id,
                    is_hard_negative=is_hn,
                )
            )
    return samples


def build_threshold_grid(cfg: StageThresholdTuningConfig) -> list[float]:
    thresholds: list[float] = []
    cur = cfg.grid_min
    while cur <= cfg.grid_max + 1e-9:
        thresholds.append(round(cur, 4))
        cur += cfg.grid_step
    return thresholds


def tune_stage_thresholds_on_dev(
    dev_examples: Sequence[StageMessageExample],
    dev_probs: np.ndarray,
    tuning_cfg: StageThresholdTuningConfig,
) -> dict[GroomingStage, float]:
    """
    Tune per-stage F1-maximizing thresholds strictly on `dev` using D3 `evaluate_stage_samples`.
    Rejects `train` and `test` partitions to prevent evaluation leakage.
    """
    for ex in dev_examples:
        if ex.partition != "dev":
            raise ValueError(
                f"Data leakage blocked: threshold tuning requires partition='dev', "
                f"received {ex.partition!r} ({ex.conversation_id!r})"
            )

    dev_samples = message_predictions_to_eval_samples(dev_examples, dev_probs)
    grid = build_threshold_grid(tuning_cfg)
    tuned: dict[GroomingStage, float] = {
        stage: tuning_cfg.default_threshold for stage in STAGE_NAMES
    }

    for stage in STAGE_NAMES:
        best_f1 = -1.0
        best_thresh = tuning_cfg.default_threshold
        for thresh in grid:
            report = evaluate_stage_samples(
                dev_samples,
                stage,
                threshold=thresh,
                n_bootstrap=0,
            )
            if report.f1 is None:
                continue
            if report.f1 > best_f1 or (
                report.f1 == best_f1
                and abs(thresh - tuning_cfg.default_threshold)
                < abs(best_thresh - tuning_cfg.default_threshold)
            ):
                best_f1 = report.f1
                best_thresh = thresh
        if best_f1 >= 0.0:
            tuned[stage] = best_thresh

    return tuned


def evaluate_stage_predictions_with_subgroups(
    samples: Sequence[StageEvaluationSample],
    *,
    thresholds: Optional[Mapping[GroomingStage, float]] = None,
    language_metadata: Sequence[MessageLanguageMetadata] = (),
    language_by_message: Optional[Mapping[tuple[str, str], str]] = None,
    language_by_conversation: Optional[Mapping[str, str]] = None,
    unseen_summary: Optional[UnseenFamilySummary] = None,
    n_bootstrap: int = 1000,
    random_seed: int = 42,
    ece_bins: int = 10,
) -> StageSubgroupEvaluationReport:
    """
    Evaluate D5 predictions via D3 `evaluate_predictions`, with separate subgroup reports
    for language/script metadata and unseen template families, plus excluded label counts.
    """
    overall = evaluate_predictions(
        samples,
        thresholds=thresholds,
        n_bootstrap=n_bootstrap,
        random_seed=random_seed,
        ece_bins=ece_bins,
    )
    policy_counts = compute_label_policy_counts(samples)

    msg_map, conv_map = build_language_lookup(language_metadata)
    if language_by_message:
        for k, v in language_by_message.items():
            msg_map[k] = validate_identifier(v)
    if language_by_conversation:
        for k, v in language_by_conversation.items():
            conv_map[k] = validate_identifier(v)

    samples_by_lang: dict[str, list[StageEvaluationSample]] = defaultdict(list)
    unspecified_count = 0
    for sample in samples:
        tag = msg_map.get((sample.conversation_id, sample.message_id))
        if tag is None:
            tag = conv_map.get(sample.conversation_id)
        if tag is None:
            tag = UNSPECIFIED_LANGUAGE_FORM
            unspecified_count += 1
        samples_by_lang[tag].append(sample)

    by_language_script: dict[str, DatasetEvaluationSummary] = {}
    lang_counts: dict[str, int] = {}
    for lang_tag in sorted(samples_by_lang.keys()):
        group_samples = samples_by_lang[lang_tag]
        lang_counts[lang_tag] = len(group_samples)
        by_language_script[lang_tag] = evaluate_predictions(
            group_samples,
            thresholds=thresholds,
            n_bootstrap=n_bootstrap,
            random_seed=random_seed,
            ece_bins=ece_bins,
        )

    unseen_eval: Optional[DatasetEvaluationSummary] = None
    seen_eval: Optional[DatasetEvaluationSummary] = None
    seen_fams: list[str] = []
    unseen_fams: list[str] = []

    if unseen_summary is not None:
        seen_fams = list(unseen_summary.seen_eval_families)
        unseen_fams = list(unseen_summary.unseen_eval_families)
        unseen_id_set = set(unseen_summary.unseen_conversation_ids)
        seen_id_set = set(unseen_summary.seen_conversation_ids)

        unseen_samples = [s for s in samples if s.conversation_id in unseen_id_set]
        seen_samples = [s for s in samples if s.conversation_id in seen_id_set]

        if unseen_samples:
            unseen_eval = evaluate_predictions(
                unseen_samples,
                thresholds=thresholds,
                n_bootstrap=n_bootstrap,
                random_seed=random_seed,
                ece_bins=ece_bins,
            )
        if seen_samples:
            seen_eval = evaluate_predictions(
                seen_samples,
                thresholds=thresholds,
                n_bootstrap=n_bootstrap,
                random_seed=random_seed,
                ece_bins=ece_bins,
            )

    return StageSubgroupEvaluationReport(
        overall=overall,
        label_policy_counts=policy_counts,
        by_language_script=by_language_script,
        language_script_sample_counts=lang_counts,
        unspecified_language_sample_count=unspecified_count,
        unseen_template_families=unseen_eval,
        seen_template_families=seen_eval,
        seen_family_names=seen_fams,
        unseen_family_names=unseen_fams,
    )


# ---------------------------------------------------------------------------
# Training Pipeline, Privacy-Safe Artifacts, and CLI
# ---------------------------------------------------------------------------


def _load_partition_file(
    export_dir: Path,
    split: Literal["train", "dev", "test"],
    filename: str,
) -> list[ExportedConversationRecord]:
    if filename == f"{split}.jsonl":
        return load_exported_partition(export_dir, split)
    target = export_dir / filename
    if not target.exists():
        raise FileNotFoundError(f"Exported partition file not found: {target}")
    records: list[ExportedConversationRecord] = []
    with target.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if stripped:
                records.append(ExportedConversationRecord.model_validate_json(stripped))
    return records


def _load_language_metadata(
    export_dir: Path,
    filename: Optional[str],
) -> list[MessageLanguageMetadata]:
    if not filename:
        return []
    path = export_dir / filename
    if not path.exists():
        raise FileNotFoundError(f"Language metadata file not found: {path}")
    items: list[MessageLanguageMetadata] = []
    with path.open("r", encoding="utf-8") as handle:
        for line in handle:
            stripped = line.strip()
            if stripped:
                items.append(MessageLanguageMetadata.model_validate_json(stripped))
    return items


def get_git_commit_hash(repo_dir: Optional[Path] = None) -> Optional[str]:
    try:
        proc = subprocess.run(
            ["git", "rev-parse", "HEAD"],
            cwd=str(repo_dir or Path(__file__).resolve().parent.parent),
            capture_output=True,
            text=True,
            check=True,
        )
        sha = proc.stdout.strip()
        return sha if sha else None
    except Exception:
        return None


def generate_model_card_stub(
    config: StageConfig,
    *,
    git_commit: Optional[str],
    dev_macro_f1: Optional[float] = None,
    has_test_eval: bool = False,
) -> str:
    """Create privacy-safe model_card.md metadata stub (no raw text or PII)."""
    lines = [
        "# KAAVAL-AI D5 Message-Level Stage Classifier",
        "",
        f"> **Scope Notice:** {INVESTIGATOR_SUPPORT_DISCLAIMER}",
        "",
        "## Model Configuration",
        f"- Backbone: `{config.model.pretrained_name}`",
        f"- Architecture: `{config.model.architecture}`",
        f"- Stages: `{', '.join(s.value for s in STAGE_NAMES)}`",
        f"- Input mode: `{config.preprocessing.input_mode}`",
        f"- Unicode normalization: `{config.preprocessing.unicode_form}`",
        f"- Max sequence length: `{config.model.max_seq_length}`",
        f"- Primary random seed: `{config.training.random_seed}`",
        f"- Git commit: `{git_commit or 'unavailable'}`",
        "",
        "## Data Contract & Safeguards",
        "- Human annotations only (`present`, `absent`, `unknown`, `not_applicable`).",
        "- `unknown` and `not_applicable` are masked (`label_mask = 0`) from BCE loss.",
        "- Original evidence text and SHA-256 hashes remain unaltered.",
        "- Template-family 70/15/15 splitting and D2 leakage checks enforced before training.",
        "- Dev and test partitions are never augmented or used for vocabulary/rule tuning.",
        "",
        "## Evaluation Summary",
        f"- Dev macro F1: `{dev_macro_f1 if dev_macro_f1 is not None else 'not_evaluated'}`",
        f"- Held-out test evaluated: `{has_test_eval}`",
        "",
    ]
    return "\n".join(lines)


def _require_stage_hf_dependencies() -> tuple[Any, Any, Any]:
    missing: list[str] = []
    loaded: dict[str, Any] = {}
    for mod in ("torch", "transformers"):
        try:
            loaded[mod] = importlib.import_module(mod)
        except ImportError:
            missing.append(mod)
    if missing:
        raise ImportError(
            "D5 Hugging Face Transformer training requires optional dependencies that are "
            f"not installed in this environment: {', '.join(missing)}. "
            "Install them explicitly before running training."
        )
    return loaded["torch"], loaded["torch"].nn, loaded["transformers"]


def build_masked_hf_model_and_trainer_components(config: StageConfig):
    """
    Lazily instantiate Hugging Face AutoTokenizer, AutoModelForSequenceClassification
    (5 independent sigmoid multi-label outputs), and MaskedMultiLabelTrainer.
    """
    torch, nn, transformers = _require_stage_hf_dependencies()

    class MaskedMultiLabelTrainer(transformers.Trainer):
        """Masked BCEWithLogits trainer ignoring `unknown` and `not_applicable`."""

        def compute_loss(self, model, inputs, return_outputs=False, **kwargs):
            labels = inputs.pop("labels")
            label_mask = inputs.pop("label_mask")
            outputs = model(**inputs)
            logits = outputs.logits
            loss_fct = nn.BCEWithLogitsLoss(reduction="none")
            per_elem = loss_fct(logits, labels.float())
            masked = per_elem * label_mask.float()
            loss = masked.sum() / label_mask.float().sum().clamp(min=1.0)
            return (loss, outputs) if return_outputs else loss

    tokenizer = transformers.AutoTokenizer.from_pretrained(config.model.pretrained_name)
    hf_cfg = transformers.AutoConfig.from_pretrained(
        config.model.pretrained_name,
        num_labels=len(STAGE_NAMES),
        problem_type="multi_label_classification",
        hidden_dropout_prob=config.model.dropout,
        id2label={idx: s.value for idx, s in enumerate(STAGE_NAMES)},
        label2id={s.value: idx for idx, s in enumerate(STAGE_NAMES)},
    )
    model = transformers.AutoModelForSequenceClassification.from_pretrained(
        config.model.pretrained_name,
        config=hf_cfg,
    )
    return torch, transformers, tokenizer, model, MaskedMultiLabelTrainer


class _StageTokenDataset:
    def __init__(
        self,
        examples: Sequence[StageMessageExample],
        tokenizer: Any,
        max_seq_length: int,
    ) -> None:
        texts = [ex.input_text for ex in examples]
        self._enc = tokenizer(
            texts,
            truncation=True,
            padding=False,
            max_length=max_seq_length,
        )
        self._targets = [ex.targets for ex in examples]
        self._masks = [ex.label_mask for ex in examples]

    def __len__(self) -> int:
        return len(self._targets)

    def __getitem__(self, idx: int) -> dict[str, Any]:
        item = {key: list(self._enc[key][idx]) for key in self._enc.keys()}
        item["labels"] = list(self._targets[idx])
        item["label_mask"] = list(self._masks[idx])
        return item


def _make_stage_data_collator(tokenizer: Any, torch: Any):
    def _collate(features: list[dict[str, Any]]) -> dict[str, Any]:
        labels = [f.pop("labels") for f in features]
        masks = [f.pop("label_mask") for f in features]
        batch = tokenizer.pad(features, return_tensors="pt")
        batch["labels"] = torch.tensor(labels, dtype=torch.float32)
        batch["label_mask"] = torch.tensor(masks, dtype=torch.float32)
        return batch

    return _collate


def _make_dev_compute_metrics(
    dev_examples: Sequence[StageMessageExample],
    default_threshold: float,
):
    def _compute_metrics(eval_pred: Any) -> dict[str, float]:
        logits = np.asarray(eval_pred.predictions, dtype=np.float64)
        probs = 1.0 / (1.0 + np.exp(-np.clip(logits, -30.0, 30.0)))
        samples = message_predictions_to_eval_samples(dev_examples, probs)
        thresholds = {stage: default_threshold for stage in STAGE_NAMES}
        summary = evaluate_predictions(
            samples,
            thresholds=thresholds,
            n_bootstrap=0,
        )
        out: dict[str, float] = {
            "macro_f1": float(summary.macro_f1) if summary.macro_f1 is not None else 0.0
        }
        for stage, rep in summary.stages.items():
            if rep.f1 is not None:
                out[f"f1_{stage.value}"] = float(rep.f1)
        return out

    return _compute_metrics


def _build_d3_result_artifact(
    *,
    config: StageConfig,
    split: Literal["dev", "test"],
    subgroup_report: StageSubgroupEvaluationReport,
    thresholds: Mapping[GroomingStage, float],
    dataset_id: str,
    manifest_sha256: Optional[str],
    active_seed: int,
) -> EvaluationResultArtifact:
    backbone_slug = config.model.pretrained_name.replace("/", "_")
    return build_evaluation_result(
        baseline_name=f"d5_{backbone_slug}_seed{active_seed}",
        dataset_id=dataset_id,
        split_evaluated=split,
        thresholds_used={s: thresholds[s] for s in STAGE_NAMES},
        evaluation=subgroup_report.overall,
        manifest_content_sha256=manifest_sha256,
        model_metadata={
            "backbone": config.model.pretrained_name,
            "architecture": config.model.architecture,
            "input_mode": config.preprocessing.input_mode,
            "disclaimer": INVESTIGATOR_SUPPORT_DISCLAIMER,
            "label_policy_counts": subgroup_report.label_policy_counts.model_dump(mode="json"),
            "language_script_sample_counts": dict(
                subgroup_report.language_script_sample_counts
            ),
            "seen_family_names": list(subgroup_report.seen_family_names),
            "unseen_family_names": list(subgroup_report.unseen_family_names),
        },
    )


def train_stage_model(
    config: StageConfig,
    *,
    seed: Optional[int] = None,
    augmented_provenances: Sequence[AugmentationProvenance] = (),
) -> dict[str, Any]:
    """
    Train the message-level 5-stage Transformer model, failing closed on any D2/family
    leakage before training, logging only aggregate metadata (never raw text or PII),
    and evaluating dev/test splits via D3 metrics.
    """
    active_seed = seed if seed is not None else config.training.random_seed
    torch, transformers, tokenizer, model, trainer_cls = (
        build_masked_hf_model_and_trainer_components(config)
    )

    random.seed(active_seed)
    np.random.seed(active_seed)
    torch.manual_seed(active_seed)
    transformers.set_seed(active_seed)

    export_dir = Path(config.data.export_dir)
    manifest = load_exported_manifest(export_dir)
    manifest_sha = manifest.dataset_content_sha256 if manifest is not None else None
    dataset_id = str(export_dir.name or "kaaval_d2_export")

    train_convs = _load_partition_file(export_dir, "train", config.data.train_filename)
    dev_convs = _load_partition_file(export_dir, "dev", config.data.dev_filename)
    test_convs: list[ExportedConversationRecord] = []
    if config.data.test_filename:
        test_path = export_dir / config.data.test_filename
        if test_path.exists():
            test_convs = _load_partition_file(export_dir, "test", config.data.test_filename)

    leakage_summary = verify_no_family_leakage(
        train_convs,
        dev_convs,
        test_convs,
        augmented_provenances=augmented_provenances,
        run_d2_leakage_check=config.split_policy.enforce_d2_leakage_check,
    )
    logger.info(
        "D5 leakage checks passed: train_families=%d dev_families=%d test_families=%d",
        len(leakage_summary.train_families),
        len(leakage_summary.dev_families),
        len(leakage_summary.test_families),
    )

    lang_metadata = _load_language_metadata(
        export_dir, config.data.language_metadata_filename
    )

    train_examples = build_stage_message_examples(
        train_convs,
        config.data,
        config.preprocessing,
        drop_fully_masked=True,
    )
    dev_examples = build_stage_message_examples(
        dev_convs,
        config.data,
        config.preprocessing,
        drop_fully_masked=False,
    )
    if not train_examples or not dev_examples:
        raise ValueError("Train and dev message example sets must both be non-empty")

    logger.info(
        "D5 examples prepared: train_count=%d dev_count=%d backbone=%s seed=%d",
        len(train_examples),
        len(dev_examples),
        config.model.pretrained_name,
        active_seed,
    )

    train_ds = _StageTokenDataset(train_examples, tokenizer, config.model.max_seq_length)
    dev_ds = _StageTokenDataset(dev_examples, tokenizer, config.model.max_seq_length)
    collator = _make_stage_data_collator(tokenizer, torch)

    model_dir = Path(config.outputs.model_dir)
    ckpt_dir = Path(config.outputs.checkpoint_dir)
    metrics_path = Path(config.outputs.metrics_path)
    config_snapshot_path = Path(config.outputs.config_snapshot_path)
    model_card_path = Path(config.outputs.model_card_path)
    for folder in (
        model_dir,
        ckpt_dir,
        metrics_path.parent,
        config_snapshot_path.parent,
        model_card_path.parent,
    ):
        folder.mkdir(parents=True, exist_ok=True)

    training_args = transformers.TrainingArguments(
        output_dir=str(ckpt_dir),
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
        remove_unused_columns=False,
        seed=active_seed,
        fp16=config.training.fp16,
        report_to=[],
    )

    early_stop = transformers.EarlyStoppingCallback(
        early_stopping_patience=config.training.early_stopping_patience,
        early_stopping_threshold=config.training.early_stopping_threshold,
    )
    compute_metrics_fn = (
        _make_dev_compute_metrics(
            dev_examples, config.threshold_tuning.default_threshold
        )
        if config.training.metric_for_best_model == "eval_macro_f1"
        else None
    )

    trainer = trainer_cls(
        model=model,
        args=training_args,
        train_dataset=train_ds,
        eval_dataset=dev_ds,
        data_collator=collator,
        compute_metrics=compute_metrics_fn,
        callbacks=[early_stop],
    )
    trainer.train()

    trainer.save_model(str(model_dir))
    tokenizer.save_pretrained(str(model_dir))

    dev_pred_out = trainer.predict(dev_ds)
    dev_logits = np.asarray(dev_pred_out.predictions, dtype=np.float64)
    dev_probs = 1.0 / (1.0 + np.exp(-np.clip(dev_logits, -30.0, 30.0)))
    tuned_thresholds = tune_stage_thresholds_on_dev(
        dev_examples,
        dev_probs,
        config.threshold_tuning,
    )
    dev_samples = message_predictions_to_eval_samples(dev_examples, dev_probs)
    dev_unseen = identify_unseen_template_families(
        train_convs,
        dev_convs,
        train_augmented_provenances=augmented_provenances,
    )
    dev_report = evaluate_stage_predictions_with_subgroups(
        dev_samples,
        thresholds=tuned_thresholds,
        language_metadata=lang_metadata,
        unseen_summary=dev_unseen,
        n_bootstrap=config.evaluation.n_bootstrap,
        random_seed=active_seed,
        ece_bins=config.evaluation.ece_bins,
    )
    dev_d3_artifact = _build_d3_result_artifact(
        config=config,
        split="dev",
        subgroup_report=dev_report,
        thresholds=tuned_thresholds,
        dataset_id=dataset_id,
        manifest_sha256=manifest_sha,
        active_seed=active_seed,
    )

    test_report_dict: Optional[dict[str, Any]] = None
    test_d3_dict: Optional[dict[str, Any]] = None
    if test_convs:
        test_examples = build_stage_message_examples(
            test_convs,
            config.data,
            config.preprocessing,
            drop_fully_masked=False,
        )
        if test_examples:
            test_ds = _StageTokenDataset(
                test_examples, tokenizer, config.model.max_seq_length
            )
            test_pred_out = trainer.predict(test_ds)
            test_logits = np.asarray(test_pred_out.predictions, dtype=np.float64)
            test_probs = 1.0 / (1.0 + np.exp(-np.clip(test_logits, -30.0, 30.0)))
            test_samples = message_predictions_to_eval_samples(test_examples, test_probs)
            test_unseen = identify_unseen_template_families(
                train_convs,
                test_convs,
                train_augmented_provenances=augmented_provenances,
            )
            test_report = evaluate_stage_predictions_with_subgroups(
                test_samples,
                thresholds=tuned_thresholds,
                language_metadata=lang_metadata,
                unseen_summary=test_unseen,
                n_bootstrap=config.evaluation.n_bootstrap,
                random_seed=active_seed,
                ece_bins=config.evaluation.ece_bins,
            )
            test_report_dict = test_report.model_dump(mode="json")
            test_d3_dict = _build_d3_result_artifact(
                config=config,
                split="test",
                subgroup_report=test_report,
                thresholds=tuned_thresholds,
                dataset_id=dataset_id,
                manifest_sha256=manifest_sha,
                active_seed=active_seed,
            ).model_dump(mode="json")

    git_commit = get_git_commit_hash()
    results_payload = {
        "task": "kaaval_d5_stage_classifier",
        "disclaimer": INVESTIGATOR_SUPPORT_DISCLAIMER,
        "backbone": config.model.pretrained_name,
        "architecture": config.model.architecture,
        "seed": active_seed,
        "input_mode": config.preprocessing.input_mode,
        "git_commit": git_commit,
        "manifest_content_sha256": manifest_sha,
        "leakage_check": leakage_summary.model_dump(mode="json"),
        "tuned_thresholds": {s.value: v for s, v in tuned_thresholds.items()},
        "dev_evaluation": dev_report.model_dump(mode="json"),
        "dev_d3_artifact": dev_d3_artifact.model_dump(mode="json"),
        "test_evaluation": test_report_dict,
        "test_d3_artifact": test_d3_dict,
    }

    metrics_path.write_text(
        json.dumps(results_payload, sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    config_snapshot_path.write_text(
        json.dumps(config.model_dump(mode="json"), sort_keys=True, indent=2) + "\n",
        encoding="utf-8",
    )
    model_card_path.write_text(
        generate_model_card_stub(
            config,
            git_commit=git_commit,
            dev_macro_f1=dev_report.overall.macro_f1,
            has_test_eval=(test_report_dict is not None),
        ),
        encoding="utf-8",
    )
    return results_payload


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="KAAVAL-AI D5 Stage Classifier")
    parser.add_argument(
        "--config",
        type=Path,
        default=DEFAULT_STAGE_CONFIG_PATH,
        help="Path to stage.yaml configuration.",
    )
    parser.add_argument(
        "--seed",
        type=int,
        default=None,
        help="Optional random seed override (defaults to training.random_seed).",
    )
    parser.add_argument(
        "--validate-only",
        action="store_true",
        help="Validate stage.yaml configuration without running training.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    config = load_stage_config(args.config)
    if args.validate_only:
        return 0
    train_stage_model(config, seed=args.seed)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
