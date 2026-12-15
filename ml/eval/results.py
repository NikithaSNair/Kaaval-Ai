"""Reproducible JSON evaluation result serialization under ml/results/."""

from __future__ import annotations

from datetime import datetime, timezone
import json
from pathlib import Path
import re
from typing import Any, Literal, Mapping, Optional

from pydantic import Field, field_validator

from ml.data.schemas import GroomingStage, StrictModel
from ml.eval.metrics import DatasetEvaluationSummary


DEFAULT_RESULTS_DIR = Path(__file__).resolve().parent.parent / "results"
_SAFE_BASELINE_NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]*$")
FORBIDDEN_METADATA_KEYS = frozenset(
    {"text", "text_original", "content", "messages", "notes", "email"}
)


def _validate_safe_baseline_name(name: str) -> str:
    if "\x00" in name or "/" in name or "\\" in name or ".." in name:
        raise ValueError(f"Unsafe baseline_name {name!r}: path separators/traversal not allowed")
    if not _SAFE_BASELINE_NAME_RE.fullmatch(name) or name in {".", ".."}:
        raise ValueError(
            f"Unsafe baseline_name {name!r}: must match ^[A-Za-z0-9][A-Za-z0-9._-]*$ without traversal"
        )
    return name


def _scan_forbidden_metadata(value: Any, path: str = "model_metadata") -> None:
    if isinstance(value, Mapping):
        for key, item in value.items():
            key_str = str(key)
            if key_str.lower() in FORBIDDEN_METADATA_KEYS:
                raise ValueError(
                    f"model_metadata contains forbidden key {key_str!r} at {path}.{key_str}"
                )
            _scan_forbidden_metadata(item, f"{path}.{key_str}")
    elif isinstance(value, (list, tuple, set, frozenset)):
        for idx, item in enumerate(value):
            _scan_forbidden_metadata(item, f"{path}[{idx}]")


class EvaluationResultArtifact(StrictModel):
    """Structured baseline evaluation output; contains metrics and metadata only (no text/PII)."""

    baseline_name: str
    dataset_id: str
    manifest_content_sha256: Optional[str] = None
    split_evaluated: Literal["train", "dev", "test"]
    thresholds_used: dict[GroomingStage, Optional[float]]
    random_seed: int
    model_metadata: dict[str, Any] = Field(default_factory=dict)
    evaluation: DatasetEvaluationSummary
    recorded_at: datetime = Field(default_factory=lambda: datetime.now(timezone.utc))

    @field_validator("baseline_name")
    @classmethod
    def _check_baseline_name(cls, value: str) -> str:
        return _validate_safe_baseline_name(value)


def build_evaluation_result(
    *,
    baseline_name: str,
    dataset_id: str,
    split_evaluated: Literal["train", "dev", "test"],
    thresholds_used: dict[GroomingStage, Optional[float]],
    evaluation: DatasetEvaluationSummary,
    manifest_content_sha256: Optional[str] = None,
    model_metadata: Optional[dict[str, Any]] = None,
) -> EvaluationResultArtifact:
    """Create a validated EvaluationResultArtifact ensuring forbidden keys are recursively rejected."""
    _validate_safe_baseline_name(baseline_name)
    metadata = dict(model_metadata or {})
    _scan_forbidden_metadata(metadata)

    return EvaluationResultArtifact(
        baseline_name=baseline_name,
        dataset_id=dataset_id,
        manifest_content_sha256=manifest_content_sha256,
        split_evaluated=split_evaluated,
        thresholds_used=dict(thresholds_used),
        random_seed=evaluation.random_seed,
        model_metadata=metadata,
        evaluation=evaluation,
    )


def save_evaluation_result(
    result: EvaluationResultArtifact,
    output_path: Optional[Path] = None,
    *,
    results_dir: Path = DEFAULT_RESULTS_DIR,
) -> Path:
    """
    Write canonical JSON evaluation artifact safely inside `results_dir` without
    overwriting existing destinations or following escaping paths/symlinks.
    """
    _validate_safe_baseline_name(result.baseline_name)
    _scan_forbidden_metadata(result.model_metadata)

    base_dir = results_dir.resolve()
    if output_path is None:
        candidate = results_dir / f"{result.baseline_name}_{result.split_evaluated}.json"
    else:
        if "\x00" in str(output_path) or ".." in output_path.parts:
            raise ValueError(f"Unsafe output_path {str(output_path)!r}: path traversal rejected")
        candidate = output_path if output_path.is_absolute() else (results_dir / output_path)

    resolved_target = candidate.resolve()
    if not resolved_target.is_relative_to(base_dir) or resolved_target == base_dir:
        raise ValueError(
            f"Output path {str(candidate)!r} escapes configured results_dir {str(base_dir)!r}"
        )

    if candidate.exists() or candidate.is_symlink():
        raise FileExistsError(
            f"Evaluation result destination already exists (no-overwrite): {candidate}"
        )

    candidate.parent.mkdir(parents=True, exist_ok=True)
    payload = json.dumps(
        result.model_dump(mode="json"),
        sort_keys=True,
        indent=2,
        ensure_ascii=False,
    ) + "\n"
    with candidate.open("xb") as handle:
        handle.write(payload.encode("utf-8"))
        handle.flush()
    return candidate
