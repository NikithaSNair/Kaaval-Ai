"""Lightweight offline spreadsheet workflow for KAAVAL-AI human annotation."""

from __future__ import annotations

import argparse
import csv
from collections import defaultdict
from datetime import datetime, timezone
import json
from pathlib import Path
import shutil
from typing import Iterable, Optional, Sequence

from .schemas import (
    AnnotationLabel,
    AnnotationSource,
    AnnotatorSubmission,
    ConversationRecord,
    GroomingStage,
    MessageStageAnnotation,
    UnknownReason,
    validate_identifier,
    verify_text_sha256,
)
from .validate import _expected_pairs, validate_conversation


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
        cid = (row.get("conversation_id") or "").strip()
        mid = (row.get("message_id") or "").strip()
        spk = (row.get("speaker_id") or "").strip()
        role = (row.get("actor_role") or "").strip()
        gver = (row.get("guideline_version") or "").strip()
        text_orig = row.get("text_original")
        text_sha = (row.get("text_sha256") or "").strip().lower()
        dim_raw = (row.get("dimension") or "").strip()
        lbl_raw = (row.get("label") or "").strip()
        reason_raw = (row.get("unknown_reason") or "").strip()
        note_raw = (row.get("notes") or "").strip()

        if cid not in conv_by_id:
            raise AnnotationWorkflowError(
                f"Row {row_idx}: unknown conversation_id {cid!r}"
            )
        conv, expected_gver = conv_by_id[cid]
        if gver != expected_gver:
            raise AnnotationWorkflowError(
                f"Row {row_idx}: guideline_version {gver!r} != {expected_gver!r}"
            )

        msg_lookup = {m.message_id: m for m in conv.messages}
        msg = msg_lookup.get(mid)
        if msg is None:
            raise AnnotationWorkflowError(
                f"Row {row_idx}: unknown message_id {mid!r} in {cid!r}"
            )
        if msg.is_system:
            raise AnnotationWorkflowError(
                f"Row {row_idx}: system message {mid!r} cannot appear in annotations"
            )
        if spk != (msg.speaker_id or ""):
            raise AnnotationWorkflowError(
                f"Row {row_idx}: speaker_id {spk!r} tampered (expected {msg.speaker_id!r})"
            )

        expected_role = (
            "target_actor" if msg.speaker_id == conv.target_actor_id else "non_target"
        )
        if role != expected_role:
            raise AnnotationWorkflowError(
                f"Row {row_idx}: actor_role {role!r} tampered (expected {expected_role!r})"
            )

        if text_orig != msg.content or not verify_text_sha256(
            text_orig or "", msg.dataset_text_sha256
        ):
            raise AnnotationWorkflowError(
                f"Row {row_idx} ({cid}/{mid}): original message text was altered"
            )
        if text_sha != msg.dataset_text_sha256:
            raise AnnotationWorkflowError(
                f"Row {row_idx} ({cid}/{mid}): text_sha256 tampered or mismatched"
            )

        try:
            stage = GroomingStage(dim_raw)
        except ValueError as exc:
            raise AnnotationWorkflowError(
                f"Row {row_idx}: invalid dimension {dim_raw!r}"
            ) from exc

        triple = (cid, mid, stage)
        if triple in seen_triples:
            raise AnnotationWorkflowError(
                f"Row {row_idx}: duplicate (conversation_id, message_id, dimension)={triple!r}"
            )
        seen_triples.add(triple)

        if not lbl_raw:
            raise AnnotationWorkflowError(
                f"Row {row_idx} ({cid}/{mid}/{stage.value}): missing label"
            )
        try:
            label = AnnotationLabel(lbl_raw)
        except ValueError as exc:
            raise AnnotationWorkflowError(
                f"Row {row_idx}: invalid label {lbl_raw!r}"
            ) from exc

        if msg.speaker_id == conv.target_actor_id:
            if label == AnnotationLabel.NOT_APPLICABLE:
                raise AnnotationWorkflowError(
                    f"Row {row_idx} ({cid}/{mid}/{stage.value}): target actor cannot use not_applicable"
                )
        elif label != AnnotationLabel.NOT_APPLICABLE:
            raise AnnotationWorkflowError(
                f"Row {row_idx} ({cid}/{mid}/{stage.value}): non-target actor must use not_applicable"
            )

        unknown_reason: Optional[UnknownReason] = None
        if label == AnnotationLabel.UNKNOWN:
            if not reason_raw:
                raise AnnotationWorkflowError(
                    f"Row {row_idx} ({cid}/{mid}/{stage.value}): unknown label requires unknown_reason"
                )
            try:
                unknown_reason = UnknownReason(reason_raw)
            except ValueError as exc:
                raise AnnotationWorkflowError(
                    f"Row {row_idx}: invalid unknown_reason {reason_raw!r}"
                ) from exc
        elif reason_raw:
            raise AnnotationWorkflowError(
                f"Row {row_idx} ({cid}/{mid}/{stage.value}): unknown_reason only permitted for label='unknown'"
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

    written: list[Path] = []
    for sub in submissions:
        dest = output_dir / f"{sub.conversation_id}_submission.json"
        if dest.exists() and not overwrite:
            raise FileExistsError(f"Submission already exists: {dest}")
        dest.write_text(
            json.dumps(sub.model_dump(mode="json"), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        written.append(dest)

    if qualitative_notes:
        notes_path = output_dir / f"{annotator_id}_qualitative_notes.json"
        if notes_path.exists() and not overwrite:
            raise FileExistsError(f"Qualitative notes file already exists: {notes_path}")
        notes_path.write_text(
            json.dumps(list(qualitative_notes), indent=2, ensure_ascii=False) + "\n",
            encoding="utf-8",
        )
        written.append(notes_path)

    return written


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
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
