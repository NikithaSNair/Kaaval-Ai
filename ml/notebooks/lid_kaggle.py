# %% [markdown]
# KAAVAL-AI D4 Language Identification — Kaggle Runner
# Thin Kaggle-compatible wrapper calling ml.train.lid_train without duplicating training logic.

# %%
from __future__ import annotations

import argparse
import json
from pathlib import Path
from typing import Optional, Sequence

from ml.train.lid_train import (
    DEFAULT_CONFIG_PATH,
    LidConfig,
    load_lid_config,
    run_naive_bayes_baseline,
    train_muril_lid,
)


KAGGLE_INPUT_ROOT = Path("/kaggle/input")
KAGGLE_WORKING_ROOT = Path("/kaggle/working")


def discover_kaggle_dataset_dir(
    input_root: Path = KAGGLE_INPUT_ROOT,
    dataset_subdir: Optional[str] = None,
) -> Path:
    """
    Locate a Kaggle dataset folder under `/kaggle/input` containing `train.jsonl` and `dev.jsonl`.
    """
    if dataset_subdir is not None:
        candidate = input_root / dataset_subdir
        if not candidate.exists() or not candidate.is_dir():
            raise FileNotFoundError(
                f"Configured Kaggle dataset directory does not exist: {candidate}"
            )
        return candidate

    if not input_root.exists():
        raise FileNotFoundError(
            f"Kaggle input directory not found: {input_root}. "
            "Run inside Kaggle or pass --input-root explicitly."
        )

    matches: list[Path] = []
    for child in sorted(input_root.iterdir()):
        if child.is_dir() and (child / "train.jsonl").exists() and (child / "dev.jsonl").exists():
            matches.append(child)

    if not matches:
        raise FileNotFoundError(
            f"No dataset subdirectory containing train.jsonl and dev.jsonl found under {input_root}"
        )
    if len(matches) > 1:
        raise RuntimeError(
            f"Multiple candidate dataset directories found under {input_root}: "
            f"{[m.name for m in matches]}. Pass --dataset-dir explicitly."
        )
    return matches[0]


def build_kaggle_config(
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
    input_root: Path = KAGGLE_INPUT_ROOT,
    working_root: Path = KAGGLE_WORKING_ROOT,
    dataset_subdir: Optional[str] = None,
    train_filename: str = "train.jsonl",
    dev_filename: str = "dev.jsonl",
    test_filename: str = "test.jsonl",
) -> LidConfig:
    """Resolve YAML config with `/kaggle/input` data paths and `/kaggle/working` outputs."""
    base_cfg = load_lid_config(config_path)
    dataset_dir = discover_kaggle_dataset_dir(input_root, dataset_subdir=dataset_subdir)

    train_path = dataset_dir / train_filename
    dev_path = dataset_dir / dev_filename
    test_candidate = dataset_dir / test_filename
    test_path = str(test_candidate) if test_candidate.exists() else None

    return base_cfg.model_copy(
        update={
            "data": base_cfg.data.model_copy(
                update={
                    "train_path": str(train_path),
                    "dev_path": str(dev_path),
                    "test_path": test_path,
                }
            ),
            "outputs": base_cfg.outputs.model_copy(
                update={
                    "model_dir": str(working_root / "models" / "lid_muril"),
                    "metrics_path": str(working_root / "metrics.json"),
                    "trainer_checkpoint_dir": str(
                        working_root / "models" / "lid_muril_checkpoints"
                    ),
                }
            ),
        }
    )


def run_kaggle_lid(
    *,
    config_path: Path = DEFAULT_CONFIG_PATH,
    input_root: Path = KAGGLE_INPUT_ROOT,
    working_root: Path = KAGGLE_WORKING_ROOT,
    dataset_subdir: Optional[str] = None,
    run_naive_bayes: bool = True,
    run_muril: bool = True,
) -> dict[str, object]:
    """Execute D4 LID Naive Bayes and/or MuRIL training using Kaggle directories."""
    cfg = build_kaggle_config(
        config_path=config_path,
        input_root=input_root,
        working_root=working_root,
        dataset_subdir=dataset_subdir,
    )
    working_root.mkdir(parents=True, exist_ok=True)
    results: dict[str, object] = {}

    if run_naive_bayes:
        nb_summary = run_naive_bayes_baseline(cfg)
        nb_path = working_root / "naive_bayes_metrics.json"
        nb_path.write_text(
            json.dumps(nb_summary, sort_keys=True, indent=2) + "\n",
            encoding="utf-8",
        )
        results["naive_bayes"] = nb_summary

    if run_muril:
        muril_summary = train_muril_lid(cfg)
        results["muril"] = muril_summary

    return results


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description="KAAVAL-AI D4 Kaggle LID Runner")
    parser.add_argument("--config", type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument("--input-root", type=Path, default=KAGGLE_INPUT_ROOT)
    parser.add_argument("--working-root", type=Path, default=KAGGLE_WORKING_ROOT)
    parser.add_argument("--dataset-dir", type=str, default=None)
    parser.add_argument("--skip-naive-bayes", action="store_true")
    parser.add_argument("--skip-muril", action="store_true")
    return parser.parse_args(argv)


if __name__ == "__main__":
    cli_args = _parse_args()
    run_kaggle_lid(
        config_path=cli_args.config,
        input_root=cli_args.input_root,
        working_root=cli_args.working_root,
        dataset_subdir=cli_args.dataset_dir,
        run_naive_bayes=not cli_args.skip_naive_bayes,
        run_muril=not cli_args.skip_muril,
    )
