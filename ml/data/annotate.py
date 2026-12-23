"""Lightweight offline spreadsheet workflow for KAAVAL-AI human annotation."""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from datetime import datetime, timezone
import json
import math
from pathlib import Path
import random
import shutil
from typing import Any, Optional, Sequence

from .export import (
    DatasetKind,
    ExportAuthorization,
    ExportManifest,
    OverwritePolicy,
    export_dataset,
)
from .kappa import AgreementReport, compute_stage_agreement
from .schemas import (
    AdjudicationRecord,
    AnnotationLabel,
    AnnotationSource,
    AnnotatorSubmission,
    ConversationRecord,
    GroomingStage,
    MessageRecord,
    MessageStageAnnotation,
    UnknownReason,
    validate_identifier,
    verify_text_sha256,
)
from .split import split_conversations
from .validate import (
    _expected_pairs,
    find_disagreed_message_stages,
    validate_conversation,
)


TEMPLATE_COLUMNS: tuple[str, ...] = (
    "conversation_id",
    "message_id",
    "speaker_id",
    "actor_role",
    "guideline_version",
    "text_original",
    "text_sha256",
    "dimension",
    "label",
    "unknown_reason",
    "notes",
)

ADJUDICATION_COLUMNS: tuple[str, ...] = (
    "conversation_id",
    "message_id",
    "speaker_id",
    "actor_role",
    "guideline_version",
    "text_original",
    "text_sha256",
    "dimension",
    "annotator_decisions",
    "adjudicated_label",
    "adjudicated_unknown_reason",
    "adjudication_notes",
)

ALLOWED_LANGUAGE_STYLES: frozenset[str] = frozenset({"EN", "MANGLISH", "ML_SCRIPT", "MIXED_EN_ML"})
FORBIDDEN_ANNOTATOR_MANIFEST_FILENAME = "authoring_manifest.json"
DEFAULT_GUIDELINE_VERSION = "docs/annotation_guidelines.md@v1"


class AnnotationWorkflowError(ValueError):
    """Raised when template generation, isolation, or CSV conversion fails validation."""


def _load_source_conversations(
    batch_dir: Path,
) -> list[tuple[Path, ConversationRecord, str]]:
    """
    Load `(file_path, ConversationRecord, guideline_version)` from `pilot_conv_*.json` files.
    Never reads or exposes `authoring_manifest.json` or coordinator-only scenario fields.
    """
    if not batch_dir.is_dir():
        raise FileNotFoundError(f"Batch directory not found: {batch_dir}")

    conv_files = sorted(batch_dir.glob("pilot_conv_*.json"))
    if not conv_files:
        raise FileNotFoundError(f"No pilot_conv_*.json files found in {batch_dir}")

    loaded: list[tuple[Path, ConversationRecord, str]] = []
    seen_cids: set[str] = set()

    for path in conv_files:
        if path.name == FORBIDDEN_ANNOTATOR_MANIFEST_FILENAME:
            continue
        payload = json.loads(path.read_text(encoding="utf-8"))
        if not isinstance(payload, dict) or "d2_conversation" not in payload:
            raise AnnotationWorkflowError(
                f"{path.name}: expected authoring envelope containing 'd2_conversation'"
            )
        meta = payload.get("authoring_metadata") or {}
        if "scenario_category" in meta or "intended_scenario_design" in meta:
            raise AnnotationWorkflowError(
                f"{path.name}: annotator-facing file must not contain coordinator scenario metadata"
            )

        conv = ConversationRecord.model_validate(payload["d2_conversation"])
        if conv.conversation_id in seen_cids:
            raise AnnotationWorkflowError(
                f"Duplicate conversation_id {conv.conversation_id!r} in {batch_dir}"
            )
        seen_cids.add(conv.conversation_id)

        guideline_version = validate_identifier(
            str(meta.get("guideline_version") or DEFAULT_GUIDELINE_VERSION)
        )
        for msg in conv.messages:
            if not verify_text_sha256(msg.content, msg.dataset_text_sha256):
                raise AnnotationWorkflowError(
                    f"{path.name}/{msg.message_id}: source dataset_text_sha256 verification failed"
                )
        loaded.append((path, conv, guideline_version))

    return loaded


def generate_annotation_template_csv(
    batch_dir: Path,
    output_csv: Path,
    *,
    overwrite: bool = False,
) -> int:
    """
    Generate a blank spreadsheet annotation template (`utf-8-sig` CSV) containing one row
    per non-system message and behavioural dimension, with immutable source fields and blank
    `label`, `unknown_reason`, and `notes`. Returns row count written.
    """
    if output_csv.exists() and not overwrite:
        raise FileExistsError(f"Annotation template already exists: {output_csv}")

    conversations = _load_source_conversations(batch_dir)
    output_csv.parent.mkdir(parents=True, exist_ok=True)

    rows: list[dict[str, str]] = []
    for _, conv, guideline_version in conversations:
        for msg in conv.messages:
            if msg.is_system:
                continue
            actor_role = (
                "target_actor" if msg.speaker_id == conv.target_actor_id else "non_target"
            )
            assert msg.dataset_text_sha256 is not None
            for stage in GroomingStage:
                rows.append(
                    {
                        "conversation_id": conv.conversation_id,
                        "message_id": msg.message_id,
                        "speaker_id": msg.speaker_id or "",
                        "actor_role": actor_role,
                        "guideline_version": guideline_version,
                        "text_original": msg.content,
                        "text_sha256": msg.dataset_text_sha256,
                        "dimension": stage.value,
                        "label": "",
                        "unknown_reason": "",
                        "notes": "",
                    }
                )

    with output_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(
            handle,
            fieldnames=list(TEMPLATE_COLUMNS),
            quoting=csv.QUOTE_MINIMAL,
        )
        writer.writeheader()
        writer.writerows(rows)

    return len(rows)


def prepare_annotator_workspace(
    batch_dir: Path,
    annotator_dir: Path,
    *,
    annotator_id: str,
    copy_conversations: bool = True,
    overwrite: bool = False,
) -> Path:
    """
    Create an isolated per-annotator workspace containing only their blank CSV template
    and (optionally) blind `pilot_conv_*.json` files. Never exposes `authoring_manifest.json`
    or sibling annotators' workspaces.
    """
    clean_id = validate_identifier(annotator_id)
    if batch_dir.resolve() == annotator_dir.resolve():
        raise AnnotationWorkflowError(
            "Annotator workspace must be separate from source batch directory"
        )
    if (annotator_dir / FORBIDDEN_ANNOTATOR_MANIFEST_FILENAME).exists():
        raise AnnotationWorkflowError(
            "Refusing workspace containing coordinator authoring_manifest.json"
        )

    annotator_dir.mkdir(parents=True, exist_ok=True)
    csv_path = annotator_dir / f"{clean_id}_annotation_template.csv"
    generate_annotation_template_csv(batch_dir, csv_path, overwrite=overwrite)

    if copy_conversations:
        conv_out = annotator_dir / "conversations"
        conv_out.mkdir(parents=True, exist_ok=True)
        for src_path, _, _ in _load_source_conversations(batch_dir):
            dest = conv_out / src_path.name
            if dest.exists() and not overwrite:
                continue
            shutil.copy2(src_path, dest)

    return csv_path


def csv_to_annotator_submissions(
    csv_path: Path,
    batch_dir: Path,
    *,
    annotator_id: str,
    label_source: AnnotationSource = AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR,
    annotated_at: Optional[datetime] = None,
) -> tuple[list[AnnotatorSubmission], list[dict[str, str]]]:
    """
    Convert a completed annotator CSV into validated D2 `AnnotatorSubmission` objects plus
    separate optional qualitative notes records (never modifying source text or D2 schemas).
    """
    if not csv_path.exists():
        raise FileNotFoundError(f"Completed CSV not found: {csv_path}")

    clean_annotator = validate_identifier(annotator_id)
    ts = annotated_at if annotated_at is not None else datetime.now(timezone.utc)
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise AnnotationWorkflowError("annotated_at must be timezone-aware")

    source_items = _load_source_conversations(batch_dir)
    conv_by_id: dict[str, tuple[ConversationRecord, str]] = {
        conv.conversation_id: (conv, gver) for _, conv, gver in source_items
    }

    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or tuple(reader.fieldnames) != TEMPLATE_COLUMNS:
            raise AnnotationWorkflowError(
                f"CSV header mismatch: expected {TEMPLATE_COLUMNS!r}, got {reader.fieldnames!r}"
            )
        raw_rows = list(reader)

    if not raw_rows:
        raise AnnotationWorkflowError("Completed annotation CSV contains no rows")

    anns_by_conv: dict[str, list[MessageStageAnnotation]] = defaultdict(list)
    seen_triples: set[tuple[str, str, GroomingStage]] = set()
    qualitative_notes: list[dict[str, str]] = []

    for row_idx, row in enumerate(raw_rows, start=2):
        cid, conv, msg, stage, _ = _validate_csv_message_row(row_idx, row, conv_by_id)
        mid = msg.message_id
        triple = (cid, mid, stage)
        if triple in seen_triples:
            raise AnnotationWorkflowError(
                f"Row {row_idx}: duplicate (conversation_id, message_id, dimension)={triple!r}"
            )
        seen_triples.add(triple)

        lbl_raw = (row.get("label") or "").strip()
        reason_raw = (row.get("unknown_reason") or "").strip()
        note_raw = (row.get("notes") or "").strip()
        label, unknown_reason = _parse_label_and_reason(
            row_idx, cid, msg, conv, stage, lbl_raw, reason_raw
        )

        anns_by_conv[cid].append(
            MessageStageAnnotation(
                message_id=mid,
                stage=stage,
                label=label,
                unknown_reason=unknown_reason,
            )
        )

        if note_raw:
            qualitative_notes.append(
                {
                    "annotator_id": clean_annotator,
                    "conversation_id": cid,
                    "message_id": mid,
                    "dimension": stage.value,
                    "notes": note_raw,
                }
            )

    missing_convs = sorted(set(conv_by_id.keys()) - set(anns_by_conv.keys()))
    if missing_convs:
        raise AnnotationWorkflowError(
            f"Incomplete CSV: missing conversation(s) {missing_convs}"
        )

    submissions: list[AnnotatorSubmission] = []
    for cid in sorted(conv_by_id.keys()):
        conv, gver = conv_by_id[cid]
        expected_pairs = _expected_pairs(conv)
        actual_pairs = {(a.message_id, a.stage) for a in anns_by_conv[cid]}
        missing = expected_pairs - actual_pairs
        if missing:
            raise AnnotationWorkflowError(
                f"{cid}: missing {len(missing)} message-dimension pair(s)"
            )

        sub = AnnotatorSubmission(
            conversation_id=cid,
            annotator_id=clean_annotator,
            label_source=label_source,
            guideline_version=gver,
            annotated_at=ts,
            annotations=anns_by_conv[cid],
        )
        errors = validate_conversation(conv, [sub], [], split="train")
        if errors:
            raise AnnotationWorkflowError(
                f"{cid}: D2 validation failed: {'; '.join(errors)}"
            )
        submissions.append(sub)

    return submissions, qualitative_notes


def write_annotator_submissions(
    submissions: Sequence[AnnotatorSubmission],
    output_dir: Path,
    *,
    qualitative_notes: Sequence[dict[str, str]] = (),
    overwrite: bool = False,
) -> list[Path]:
    """
    Write one `AnnotatorSubmission` JSON per conversation into an isolated annotator
    output directory, refusing to mix multiple annotator IDs inside one directory.
    """
    if not submissions:
        raise AnnotationWorkflowError("Cannot write empty submission set")

    annotator_ids = {s.annotator_id for s in submissions}
    if len(annotator_ids) != 1:
        raise AnnotationWorkflowError(
            f"Separate output directories required per annotator; got {sorted(annotator_ids)}"
        )
    annotator_id = next(iter(annotator_ids))

    if (output_dir / FORBIDDEN_ANNOTATOR_MANIFEST_FILENAME).exists():
        raise AnnotationWorkflowError(
            "Refusing to write annotator submissions into coordinator directory"
        )

    output_dir.mkdir(parents=True, exist_ok=True)
    for existing in output_dir.glob("*_submission.json"):
        prev = json.loads(existing.read_text(encoding="utf-8"))
        if prev.get("annotator_id") and prev["annotator_id"] != annotator_id:
            raise AnnotationWorkflowError(
                f"Output directory {output_dir} already holds submissions for {prev['annotator_id']!r}"
            )

    planned: list[tuple[Path, str]] = []
    for sub in submissions:
        dest = output_dir / f"{sub.conversation_id}_submission.json"
        if dest.exists() and not overwrite:
            raise FileExistsError(f"Submission already exists: {dest}")
        planned.append(
            (dest, json.dumps(sub.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n")
        )
    if qualitative_notes:
        notes_path = output_dir / f"{annotator_id}_qualitative_notes.json"
        if notes_path.exists() and not overwrite:
            raise FileExistsError(f"Qualitative notes file already exists: {notes_path}")
        planned.append(
            (notes_path, json.dumps(list(qualitative_notes), indent=2, ensure_ascii=False) + "\n")
        )

    written: list[Path] = []
    for dest, body in planned:
        dest.write_text(body, encoding="utf-8")
        written.append(dest)
    return written


def _load_submissions_from_dirs(
    submissions_dirs: Sequence[Path],
) -> list[AnnotatorSubmission]:
    """Load validated AnnotatorSubmission JSON files from one or more directories."""
    if not submissions_dirs:
        raise AnnotationWorkflowError("At least one submissions directory is required")
    submissions: list[AnnotatorSubmission] = []
    seen_conv_annotator: set[tuple[str, str]] = set()
    for folder in submissions_dirs:
        if not folder.is_dir():
            raise FileNotFoundError(f"Submissions directory not found: {folder}")
        files = sorted(folder.glob("*_submission.json"))
        if not files:
            raise AnnotationWorkflowError(f"No *_submission.json files found in {folder}")
        for path in files:
            sub = AnnotatorSubmission.model_validate_json(path.read_text(encoding="utf-8"))
            key = (sub.conversation_id, sub.annotator_id)
            if key in seen_conv_annotator:
                raise AnnotationWorkflowError(
                    f"Duplicate submission for conversation={sub.conversation_id!r}, annotator={sub.annotator_id!r}"
                )
            seen_conv_annotator.add(key)
            submissions.append(sub)
    return submissions


def _load_adjudications_from_dir(adjudications_dir: Optional[Path]) -> list[AdjudicationRecord]:
    """Load validated AdjudicationRecord JSON files from an optional directory."""
    if adjudications_dir is None:
        return []
    if not adjudications_dir.is_dir():
        raise FileNotFoundError(f"Adjudications directory not found: {adjudications_dir}")
    records: list[AdjudicationRecord] = []
    for path in sorted(adjudications_dir.glob("*_adjudication.json")):
        records.append(AdjudicationRecord.model_validate_json(path.read_text(encoding="utf-8")))
    return records


def _validate_csv_message_row(
    row_idx: int,
    row: dict[str, str],
    conv_by_id: dict[str, tuple[ConversationRecord, str]],
) -> tuple[str, ConversationRecord, MessageRecord, GroomingStage, str]:
    """Validate immutable conversation/message/hash/dimension fields of a CSV row."""
    cid = (row.get("conversation_id") or "").strip()
    mid = (row.get("message_id") or "").strip()
    spk = (row.get("speaker_id") or "").strip()
    role = (row.get("actor_role") or "").strip()
    gver = (row.get("guideline_version") or "").strip()
    text_orig = row.get("text_original")
    text_sha = (row.get("text_sha256") or "").strip().lower()
    dim_raw = (row.get("dimension") or "").strip()

    if cid not in conv_by_id:
        raise AnnotationWorkflowError(f"Row {row_idx}: unknown conversation_id {cid!r}")
    conv, expected_gver = conv_by_id[cid]
    if gver != expected_gver:
        raise AnnotationWorkflowError(f"Row {row_idx}: guideline_version {gver!r} != {expected_gver!r}")

    msg = next((m for m in conv.messages if m.message_id == mid), None)
    if msg is None:
        raise AnnotationWorkflowError(f"Row {row_idx}: unknown message_id {mid!r} in {cid!r}")
    if msg.is_system:
        raise AnnotationWorkflowError(f"Row {row_idx}: system message {mid!r} cannot appear in annotations")
    if spk != (msg.speaker_id or ""):
        raise AnnotationWorkflowError(
            f"Row {row_idx}: speaker_id {spk!r} tampered (expected {msg.speaker_id!r})"
        )
    expected_role = "target_actor" if msg.speaker_id == conv.target_actor_id else "non_target"
    if role != expected_role:
        raise AnnotationWorkflowError(
            f"Row {row_idx}: actor_role {role!r} tampered (expected {expected_role!r})"
        )
    if text_orig != msg.content or not verify_text_sha256(text_orig or "", msg.dataset_text_sha256):
        raise AnnotationWorkflowError(f"Row {row_idx} ({cid}/{mid}): original message text was altered")
    if text_sha != msg.dataset_text_sha256:
        raise AnnotationWorkflowError(f"Row {row_idx} ({cid}/{mid}): text_sha256 tampered or mismatched")

    try:
        stage = GroomingStage(dim_raw)
    except ValueError as exc:
        raise AnnotationWorkflowError(f"Row {row_idx}: invalid dimension {dim_raw!r}") from exc

    return cid, conv, msg, stage, expected_role


def _parse_label_and_reason(
    row_idx: int,
    cid: str,
    msg: MessageRecord,
    conv: ConversationRecord,
    stage: GroomingStage,
    lbl_raw: str,
    reason_raw: str,
) -> tuple[AnnotationLabel, Optional[UnknownReason]]:
    """Validate label enum, target/non-target rule, and mandatory unknown_reason."""
    if not lbl_raw:
        raise AnnotationWorkflowError(f"Row {row_idx} ({cid}/{msg.message_id}/{stage.value}): missing label")
    try:
        label = AnnotationLabel(lbl_raw)
    except ValueError as exc:
        raise AnnotationWorkflowError(f"Row {row_idx}: invalid label {lbl_raw!r}") from exc

    if msg.speaker_id == conv.target_actor_id:
        if label == AnnotationLabel.NOT_APPLICABLE:
            raise AnnotationWorkflowError(
                f"Row {row_idx} ({cid}/{msg.message_id}/{stage.value}): target actor cannot use not_applicable"
            )
    elif label != AnnotationLabel.NOT_APPLICABLE:
        raise AnnotationWorkflowError(
            f"Row {row_idx} ({cid}/{msg.message_id}/{stage.value}): non-target actor must use not_applicable"
        )

    unknown_reason: Optional[UnknownReason] = None
    if label == AnnotationLabel.UNKNOWN:
        if not reason_raw:
            raise AnnotationWorkflowError(
                f"Row {row_idx} ({cid}/{msg.message_id}/{stage.value}): unknown label requires unknown_reason"
            )
        try:
            unknown_reason = UnknownReason(reason_raw)
        except ValueError as exc:
            raise AnnotationWorkflowError(f"Row {row_idx}: invalid unknown_reason {reason_raw!r}") from exc
    elif reason_raw:
        raise AnnotationWorkflowError(
            f"Row {row_idx} ({cid}/{msg.message_id}/{stage.value}): unknown_reason only permitted for label='unknown'"
        )
    return label, unknown_reason


def assign_annotation_packets(
    batch_dir: Path,
    annotators: Sequence[str],
    output_manifest: Path,
    *,
    double_annotate_train_ratio: float = 0.20,
    seed: int = 42,
    sexualization_approved: bool = False,
    overwrite: bool = False,
) -> dict[str, Any]:
    """
    Create an auditable annotator assignment manifest enforcing >= 20% independent double
    annotation on `train` (and 100% on `dev`/`test` when split >= 3 family groups).
    """
    clean_annotators = [validate_identifier(a) for a in annotators]
    if len(clean_annotators) < 2 or len(set(clean_annotators)) != len(clean_annotators):
        raise AnnotationWorkflowError("At least 2 distinct annotator IDs are required")
    if not (0.20 <= double_annotate_train_ratio <= 1.0):
        raise AnnotationWorkflowError("double_annotate_train_ratio must be in [0.20, 1.0]")
    if output_manifest.exists() and not overwrite:
        raise FileExistsError(f"Assignment manifest already exists: {output_manifest}")

    items = _load_source_conversations(batch_dir)
    convs = [conv for _, conv, _ in items]
    gver_by_cid = {conv.conversation_id: gver for _, conv, gver in items}

    try:
        split_map = split_conversations(convs, seed=seed)
        split_mode = "d2_70_15_15"
    except ValueError:
        split_map = {conv.conversation_id: "train" for conv in convs}
        split_mode = "train_only_small_batch"

    rng = random.Random(seed)
    train_cids = [c.conversation_id for c in convs if split_map[c.conversation_id] == "train"]
    rng.shuffle(train_cids)
    double_train_count = min(len(train_cids), math.ceil(len(train_cids) * double_annotate_train_ratio))
    double_train_set = set(train_cids[:double_train_count])

    assignments: list[dict[str, Any]] = []
    for idx, conv in enumerate(convs):
        cid = conv.conversation_id
        split = split_map[cid]
        is_double = split in ("dev", "test") or cid in double_train_set
        primary = clean_annotators[idx % len(clean_annotators)]
        if is_double:
            secondary = clean_annotators[(idx + 1) % len(clean_annotators)]
            assigned = [primary, secondary]
        else:
            assigned = [primary]
        assignments.append(
            {
                "conversation_id": cid,
                "template_family": conv.template_family,
                "split": split,
                "guideline_version": gver_by_cid[cid],
                "double_annotated": is_double,
                "assigned_annotators": assigned,
            }
        )

    manifest = {
        "schema_version": "1.0",
        "batch_dir": str(batch_dir),
        "generated_at": datetime.now(timezone.utc).isoformat(),
        "seed": seed,
        "split_mode": split_mode,
        "double_annotate_train_ratio": double_annotate_train_ratio,
        "sexualization_approval_confirmed": sexualization_approved,
        "sexualization_blocked": not sexualization_approved,
        "annotators": clean_annotators,
        "total_conversations": len(convs),
        "double_annotated_conversations": sum(1 for a in assignments if a["double_annotated"]),
        "assignments": assignments,
    }
    output_manifest.parent.mkdir(parents=True, exist_ok=True)
    output_manifest.write_text(json.dumps(manifest, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
    return manifest


def _validate_submissions_for_conversations(
    convs: Sequence[ConversationRecord],
    submissions: Sequence[AnnotatorSubmission],
) -> dict[str, list[AnnotatorSubmission]]:
    """Group submissions by conversation and reject foreign, duplicate, incomplete, or invalid ones."""
    conv_by_id = {conv.conversation_id: conv for conv in convs}
    subs_by_cid: dict[str, list[AnnotatorSubmission]] = defaultdict(list)
    for sub in submissions:
        if sub.conversation_id not in conv_by_id:
            raise AnnotationWorkflowError(
                f"Submission references unknown conversation {sub.conversation_id!r}"
            )
        conv = conv_by_id[sub.conversation_id]
        errors = validate_conversation(conv, [sub], [], split="train")
        if errors:
            raise AnnotationWorkflowError(
                f"{sub.conversation_id}: invalid/incomplete submission from {sub.annotator_id!r}: {'; '.join(errors)}"
            )
        subs_by_cid[sub.conversation_id].append(sub)
    for cid, conv_subs in subs_by_cid.items():
        ann_ids = [s.annotator_id for s in conv_subs]
        if len(ann_ids) != len(set(ann_ids)):
            raise AnnotationWorkflowError(f"{cid}: duplicate annotator submission detected")
    return subs_by_cid


def prepare_adjudication_csv(
    batch_dir: Path,
    submissions_dirs: Sequence[Path],
    output_csv: Path,
    *,
    kappa_report_path: Optional[Path] = None,
    split_seed: int = 42,
    overwrite: bool = False,
) -> tuple[int, Optional[AgreementReport]]:
    """
    Identify all disputed `(conversation_id, message_id, stage)` pairs across independent
    annotator submissions, optionally compute Cohen's kappa/Krippendorff's alpha, and write
    a blinded adjudication CSV for an independent third-party adjudicator.
    """
    if output_csv.exists() and not overwrite:
        raise FileExistsError(f"Adjudication CSV already exists: {output_csv}")

    source_items = _load_source_conversations(batch_dir)
    convs = [conv for _, conv, _ in source_items]
    gver_by_cid = {conv.conversation_id: gver for _, conv, gver in source_items}
    submissions = _load_submissions_from_dirs(submissions_dirs)
    subs_by_cid = _validate_submissions_for_conversations(convs, submissions)

    try:
        split_map = split_conversations(convs, seed=split_seed)
    except ValueError:
        split_map = None

    kappa_report: Optional[AgreementReport] = (
        compute_stage_agreement(convs, submissions, split_map)
        if split_map is not None
        else None
    )

    if kappa_report_path is not None and kappa_report is not None:
        kappa_report_path.parent.mkdir(parents=True, exist_ok=True)
        kappa_report_path.write_text(
            json.dumps(kappa_report.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )

    rows: list[dict[str, str]] = []
    for conv in convs:
        cid = conv.conversation_id
        conv_subs = subs_by_cid.get(cid, [])
        if len(conv_subs) < 2:
            continue
        disputed = find_disagreed_message_stages(conv_subs)
        if not disputed:
            continue
        ann_lookup: dict[tuple[str, GroomingStage], list[str]] = defaultdict(list)
        for idx, sub in enumerate(sorted(conv_subs, key=lambda s: s.annotator_id), start=1):
            for ann in sub.annotations:
                reason_txt = f" ({ann.unknown_reason.value})" if ann.unknown_reason else ""
                ann_lookup[(ann.message_id, ann.stage)].append(
                    f"opt{idx}={ann.label.value}{reason_txt}"
                )

        for msg in conv.messages:
            if msg.is_system:
                continue
            actor_role = "target_actor" if msg.speaker_id == conv.target_actor_id else "non_target"
            assert msg.dataset_text_sha256 is not None
            for stage in GroomingStage:
                if (msg.message_id, stage) not in disputed:
                    continue
                rows.append(
                    {
                        "conversation_id": cid,
                        "message_id": msg.message_id,
                        "speaker_id": msg.speaker_id or "",
                        "actor_role": actor_role,
                        "guideline_version": gver_by_cid[cid],
                        "text_original": msg.content,
                        "text_sha256": msg.dataset_text_sha256,
                        "dimension": stage.value,
                        "annotator_decisions": "; ".join(ann_lookup[(msg.message_id, stage)]),
                        "adjudicated_label": "",
                        "adjudicated_unknown_reason": "",
                        "adjudication_notes": "",
                    }
                )

    output_csv.parent.mkdir(parents=True, exist_ok=True)
    with output_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ADJUDICATION_COLUMNS), quoting=csv.QUOTE_MINIMAL)
        writer.writeheader()
        writer.writerows(rows)

    return len(rows), kappa_report


def csv_to_adjudications(
    csv_path: Path,
    batch_dir: Path,
    submissions_dirs: Sequence[Path],
    *,
    adjudicator_id: str,
    adjudicated_at: Optional[datetime] = None,
) -> tuple[list[AdjudicationRecord], list[dict[str, str]]]:
    """
    Validate a completed adjudication CSV into D2 `AdjudicationRecord` objects, ensuring
    strict adjudicator independence, immutable source hashes, and complete dispute coverage.
    """
    if not csv_path.exists():
        raise FileNotFoundError(f"Completed adjudication CSV not found: {csv_path}")

    clean_adj = validate_identifier(adjudicator_id)
    ts = adjudicated_at if adjudicated_at is not None else datetime.now(timezone.utc)
    if ts.tzinfo is None or ts.utcoffset() is None:
        raise AnnotationWorkflowError("adjudicated_at must be timezone-aware")

    source_items = _load_source_conversations(batch_dir)
    convs = [conv for _, conv, _ in source_items]
    conv_by_id = {conv.conversation_id: (conv, gver) for _, conv, gver in source_items}
    submissions = _load_submissions_from_dirs(submissions_dirs)
    if clean_adj in {s.annotator_id for s in submissions}:
        raise AnnotationWorkflowError(
            f"Adjudicator {clean_adj!r} cannot also be an original annotator"
        )
    subs_by_cid = _validate_submissions_for_conversations(convs, submissions)

    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        reader = csv.DictReader(handle)
        if reader.fieldnames is None or tuple(reader.fieldnames) != ADJUDICATION_COLUMNS:
            raise AnnotationWorkflowError(
                f"Adjudication CSV header mismatch: expected {ADJUDICATION_COLUMNS!r}, got {reader.fieldnames!r}"
            )
        raw_rows = list(reader)

    anns_by_conv: dict[str, list[MessageStageAnnotation]] = defaultdict(list)
    seen_triples: set[tuple[str, str, GroomingStage]] = set()
    adj_notes: list[dict[str, str]] = []

    for row_idx, row in enumerate(raw_rows, start=2):
        cid, conv, msg, stage, _ = _validate_csv_message_row(row_idx, row, conv_by_id)
        triple = (cid, msg.message_id, stage)
        if triple in seen_triples:
            raise AnnotationWorkflowError(f"Row {row_idx}: duplicate adjudication triple {triple!r}")
        seen_triples.add(triple)

        lbl_raw = (row.get("adjudicated_label") or "").strip()
        reason_raw = (row.get("adjudicated_unknown_reason") or "").strip()
        note_raw = (row.get("adjudication_notes") or "").strip()
        label, unknown_reason = _parse_label_and_reason(
            row_idx, cid, msg, conv, stage, lbl_raw, reason_raw
        )
        anns_by_conv[cid].append(
            MessageStageAnnotation(
                message_id=msg.message_id,
                stage=stage,
                label=label,
                unknown_reason=unknown_reason,
            )
        )
        if note_raw:
            adj_notes.append(
                {
                    "adjudicator_id": clean_adj,
                    "conversation_id": cid,
                    "message_id": msg.message_id,
                    "dimension": stage.value,
                    "notes": note_raw,
                }
            )

    adjudications: list[AdjudicationRecord] = []
    for cid, (conv, gver) in sorted(conv_by_id.items()):
        conv_subs = subs_by_cid.get(cid, [])
        disputed = find_disagreed_message_stages(conv_subs) if len(conv_subs) >= 2 else set()
        actual_pairs = {(a.message_id, a.stage) for a in anns_by_conv.get(cid, [])}
        if not disputed and not actual_pairs:
            continue
        if actual_pairs != disputed:
            missing = disputed - actual_pairs
            extra = actual_pairs - disputed
            raise AnnotationWorkflowError(
                f"{cid}: adjudication mismatch (missing={len(missing)}, non_disputed={len(extra)})"
            )
        rec = AdjudicationRecord(
            conversation_id=cid,
            adjudicator_id=clean_adj,
            guideline_version=gver,
            adjudicated_at=ts,
            annotations=anns_by_conv[cid],
        )
        adjudications.append(rec)

    return adjudications, adj_notes


def write_adjudications(
    adjudications: Sequence[AdjudicationRecord],
    output_dir: Path,
    *,
    adjudication_notes: Sequence[dict[str, str]] = (),
    overwrite: bool = False,
) -> list[Path]:
    """Write validated `AdjudicationRecord` JSON files into a dedicated directory."""
    output_dir.mkdir(parents=True, exist_ok=True)
    if (output_dir / FORBIDDEN_ANNOTATOR_MANIFEST_FILENAME).exists():
        raise AnnotationWorkflowError("Refusing to write adjudications into coordinator directory")
    planned: list[tuple[Path, str]] = []
    for adj in adjudications:
        dest = output_dir / f"{adj.conversation_id}_adjudication.json"
        if dest.exists() and not overwrite:
            raise FileExistsError(f"Adjudication already exists: {dest}")
        planned.append(
            (dest, json.dumps(adj.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n")
        )
    if adjudication_notes:
        adj_id = adjudications[0].adjudicator_id if adjudications else "adjudicator"
        notes_path = output_dir / f"{adj_id}_adjudication_notes.json"
        if notes_path.exists() and not overwrite:
            raise FileExistsError(f"Adjudication notes already exists: {notes_path}")
        planned.append(
            (notes_path, json.dumps(list(adjudication_notes), indent=2, ensure_ascii=False) + "\n")
        )

    written: list[Path] = []
    for dest, body in planned:
        dest.write_text(body, encoding="utf-8")
        written.append(dest)
    return written


def _collect_language_metadata_lines(
    source_items: Sequence[tuple[Path, ConversationRecord, str]],
) -> list[str]:
    """Build and validate D5 `language_metadata.jsonl` lines before export."""
    lines: list[str] = []
    for path, conv, _ in source_items:
        payload = json.loads(path.read_text(encoding="utf-8"))
        lang_style = (payload.get("authoring_metadata") or {}).get("language_style")
        if lang_style is None:
            continue
        cleaned_style = validate_identifier(str(lang_style))
        if cleaned_style not in ALLOWED_LANGUAGE_STYLES:
            raise AnnotationWorkflowError(
                f"{path.name}: unsupported language_style {cleaned_style!r}; "
                f"expected one of {sorted(ALLOWED_LANGUAGE_STYLES)}"
            )
        lines.append(
            json.dumps(
                {
                    "conversation_id": conv.conversation_id,
                    "message_id": None,
                    "language_script": cleaned_style,
                    "source": "human_metadata",
                },
                ensure_ascii=False,
            )
        )
    return lines


def export_gold_batch(
    batch_dir: Path,
    submissions_dirs: Sequence[Path],
    output_dir: Path,
    *,
    adjudications_dir: Optional[Path] = None,
    authorization_ref: str,
    authorized_by: str,
    justification: str,
    split_seed: int = 42,
    sexualization_approved: bool = False,
    emit_language_metadata: bool = True,
) -> ExportManifest:
    """Validate, split by `template_family`, export gold JSONL/manifest, and emit D5 language sidecar."""
    source_items = _load_source_conversations(batch_dir)
    convs = [conv for _, conv, _ in source_items]
    submissions = _load_submissions_from_dirs(submissions_dirs)
    adjudications = _load_adjudications_from_dir(adjudications_dir)

    if not sexualization_approved:
        for rec in (*submissions, *adjudications):
            for ann in rec.annotations:
                if (
                    ann.stage == GroomingStage.SEXUALIZATION
                    and ann.label == AnnotationLabel.PRESENT
                ):
                    raise AnnotationWorkflowError(
                        f"{rec.conversation_id}/{ann.message_id}: positive 'sexualization' export is "
                        "blocked until written approval is confirmed (--sexualization-approved)"
                    )

    lang_lines = _collect_language_metadata_lines(source_items) if emit_language_metadata else []
    split_assignments = split_conversations(convs, seed=split_seed)
    auth = ExportAuthorization(
        dataset_kind=DatasetKind.SYNTHETIC,
        authorization_ref=authorization_ref,
        authorized_by=authorized_by,
        justification=justification,
    )
    result = export_dataset(
        convs,
        submissions,
        adjudications,
        split_assignments,
        output_dir,
        authorization=auth,
        overwrite_policy=OverwritePolicy.FAIL,
    )
    if lang_lines:
        (output_dir / "language_metadata.jsonl").write_text(
            "\n".join(lang_lines) + "\n", encoding="utf-8"
        )
    return result


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="KAAVAL-AI Offline Human Annotation Helper (D2 compatible)"
    )
    sub = parser.add_subparsers(dest="command", required=True)

    prep = sub.add_parser(
        "prepare-packet",
        help="Create an isolated blind template & conversation packet for one annotator.",
    )
    prep.add_argument("--batch-dir", type=Path, required=True)
    prep.add_argument("--annotator-dir", type=Path, required=True)
    prep.add_argument("--annotator-id", type=str, required=True)
    prep.add_argument("--no-copy-conversations", action="store_true")
    prep.add_argument("--overwrite", action="store_true")

    conv = sub.add_parser(
        "convert-csv",
        help="Validate a completed annotator CSV and write D2 AnnotatorSubmission JSON files.",
    )
    conv.add_argument("--csv", type=Path, required=True)
    conv.add_argument("--batch-dir", type=Path, required=True)
    conv.add_argument("--output-dir", type=Path, required=True)
    conv.add_argument("--annotator-id", type=str, required=True)
    conv.add_argument(
        "--label-source",
        type=str,
        default=AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR.value,
        choices=[s.value for s in AnnotationSource],
    )
    conv.add_argument("--overwrite", action="store_true")

    assign = sub.add_parser(
        "assign-packets",
        help="Create an annotator assignment manifest enforcing >=20% train and 100% dev/test double annotation.",
    )
    assign.add_argument("--batch-dir", type=Path, required=True)
    assign.add_argument("--annotator-id", dest="annotators", action="append", required=True)
    assign.add_argument("--output-manifest", type=Path, required=True)
    assign.add_argument("--double-train-ratio", type=float, default=0.20)
    assign.add_argument("--seed", type=int, default=42)
    assign.add_argument("--sexualization-approved", action="store_true")
    assign.add_argument("--overwrite", action="store_true")

    padj = sub.add_parser(
        "prepare-adjudication",
        help="Compare annotator submissions, optionally report Cohen's kappa, and emit a blinded adjudication CSV.",
    )
    padj.add_argument("--batch-dir", type=Path, required=True)
    padj.add_argument("--submissions-dir", dest="submissions_dirs", type=Path, action="append", required=True)
    padj.add_argument("--output-csv", type=Path, required=True)
    padj.add_argument("--kappa-report", type=Path, default=None)
    padj.add_argument("--split-seed", type=int, default=42)
    padj.add_argument("--overwrite", action="store_true")

    cadj = sub.add_parser(
        "convert-adjudication",
        help="Validate a completed adjudication CSV and write D2 AdjudicationRecord JSON files.",
    )
    cadj.add_argument("--csv", type=Path, required=True)
    cadj.add_argument("--batch-dir", type=Path, required=True)
    cadj.add_argument("--submissions-dir", dest="submissions_dirs", type=Path, action="append", required=True)
    cadj.add_argument("--output-dir", type=Path, required=True)
    cadj.add_argument("--adjudicator-id", type=str, required=True)
    cadj.add_argument("--overwrite", action="store_true")

    exp = sub.add_parser(
        "export-gold",
        help="Run D2 validation, leakage checks, and atomic synthetic gold export.",
    )
    exp.add_argument("--batch-dir", type=Path, required=True)
    exp.add_argument("--submissions-dir", dest="submissions_dirs", type=Path, action="append", required=True)
    exp.add_argument("--adjudications-dir", type=Path, default=None)
    exp.add_argument("--output-dir", type=Path, required=True)
    exp.add_argument("--authorization-ref", type=str, required=True)
    exp.add_argument("--authorized-by", type=str, required=True)
    exp.add_argument("--justification", type=str, required=True)
    exp.add_argument("--split-seed", type=int, default=42)
    exp.add_argument("--sexualization-approved", action="store_true")
    exp.add_argument("--no-language-metadata", action="store_true")

    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    if args.command == "prepare-packet":
        prepare_annotator_workspace(
            args.batch_dir,
            args.annotator_dir,
            annotator_id=args.annotator_id,
            copy_conversations=not args.no_copy_conversations,
            overwrite=args.overwrite,
        )
        return 0
    if args.command == "convert-csv":
        subs, notes = csv_to_annotator_submissions(
            args.csv,
            args.batch_dir,
            annotator_id=args.annotator_id,
            label_source=AnnotationSource(args.label_source),
        )
        write_annotator_submissions(
            subs,
            args.output_dir,
            qualitative_notes=notes,
            overwrite=args.overwrite,
        )
        return 0
    if args.command == "assign-packets":
        assign_annotation_packets(
            args.batch_dir,
            args.annotators,
            args.output_manifest,
            double_annotate_train_ratio=args.double_train_ratio,
            seed=args.seed,
            sexualization_approved=args.sexualization_approved,
            overwrite=args.overwrite,
        )
        return 0
    if args.command == "prepare-adjudication":
        prepare_adjudication_csv(
            args.batch_dir,
            args.submissions_dirs,
            args.output_csv,
            kappa_report_path=args.kappa_report,
            split_seed=args.split_seed,
            overwrite=args.overwrite,
        )
        return 0
    if args.command == "convert-adjudication":
        adjs, notes = csv_to_adjudications(
            args.csv,
            args.batch_dir,
            args.submissions_dirs,
            adjudicator_id=args.adjudicator_id,
        )
        write_adjudications(
            adjs,
            args.output_dir,
            adjudication_notes=notes,
            overwrite=args.overwrite,
        )
        return 0
    if args.command == "export-gold":
        export_gold_batch(
            args.batch_dir,
            args.submissions_dirs,
            args.output_dir,
            adjudications_dir=args.adjudications_dir,
            authorization_ref=args.authorization_ref,
            authorized_by=args.authorized_by,
            justification=args.justification,
            split_seed=args.split_seed,
            sexualization_approved=args.sexualization_approved,
            emit_language_metadata=not args.no_language_metadata,
        )
        return 0
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
