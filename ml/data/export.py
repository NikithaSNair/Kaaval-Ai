"""Gold-label resolution and canonical dataset export for KAAVAL-AI D2."""

from __future__ import annotations

from collections import Counter, defaultdict
import ctypes
import ctypes.util
from datetime import datetime, timezone
from enum import Enum
import errno
import hashlib
import json
import os
from pathlib import Path
import shutil
import sys
import tempfile
from typing import Any, Literal, Mapping, Optional, Sequence

from pydantic import Field, field_validator, model_validator

from .kappa import AgreementReport, compute_stage_agreement
from .leakage import LeakageReport, detect_leakage
from .schemas import (
    AdjudicationRecord,
    AnnotationLabel,
    AnnotationSource,
    AnnotatorSubmission,
    ConversationRecord,
    ExpertReviewRecord,
    GroomingStage,
    MessageRecord,
    MessageStageAnnotation,
    ReviewOutcome,
    StrictModel,
    UnknownReason,
    compute_text_sha256,
    validate_identifier,
    with_dataset_text_hash,
)
from .split import PARTITIONS
from .validate import (
    load_config,
    validate_config,
    validate_dataset,
)


class ExportError(Exception):
    """Base error raised when a dataset export violates policy or integrity gates."""


class ExportAuthorizationError(ExportError):
    """Raised when export authorization is missing, implicit, or requests disabled data classes."""


class ExportValidationError(ExportError):
    """Raised when configuration, dataset integrity, or split coverage fails."""


class ExportBlockedError(ExportError):
    """Raised when leakage errors or unresolved disagreements block export."""


class DatasetKind(str, Enum):
    SYNTHETIC = "synthetic"
    REAL_EVIDENCE = "real_evidence"


class OverwritePolicy(str, Enum):
    FAIL = "fail"


class ExportAuthorization(StrictModel):
    """Explicit dataset classification required for every export (no implicit default)."""

    dataset_kind: DatasetKind
    authorization_ref: Optional[str] = None
    authorized_by: Optional[str] = None
    justification: Optional[str] = None

    @field_validator("authorization_ref", "authorized_by", "justification")
    @classmethod
    def _clean_optional_text(cls, value: Optional[str]) -> Optional[str]:
        if value is None:
            return None
        return validate_identifier(value)


class GoldLabelProvenance(StrictModel):
    resolution_source: Literal[
        "adjudication",
        "unanimous_independent",
        "single_annotator_train",
    ]
    annotator_ids: list[str]
    adjudicator_id: Optional[str] = None
    label_sources: list[AnnotationSource]
    guideline_versions: list[str]


class ExportedMessageAnnotation(StrictModel):
    stage: GroomingStage
    label: AnnotationLabel
    unknown_reason: Optional[UnknownReason] = None
    provenance: GoldLabelProvenance


class ExportedMessageRecord(StrictModel):
    message_id: str
    speaker_id: Optional[str] = None
    is_system: bool = False
    is_target_actor: bool
    text_original: str
    original_evidence_sha256: Optional[str] = None
    dataset_text_sha256: str
    stage_labels: dict[GroomingStage, ExportedMessageAnnotation] = Field(
        default_factory=dict
    )

    @model_validator(mode="after")
    def _verify_exported_message(self) -> "ExportedMessageRecord":
        if self.dataset_text_sha256 != compute_text_sha256(self.text_original):
            raise ValueError("Exported dataset_text_sha256 mismatch")
        if self.is_system:
            if self.stage_labels:
                raise ValueError("System messages cannot carry exported stage labels")
        else:
            if set(self.stage_labels.keys()) != set(GroomingStage):
                raise ValueError("Non-system exported messages must carry all 5 stages")
        return self


class ExportedExpertReviewMetadata(StrictModel):
    """Structured expert review provenance safe for dataset export (notes excluded)."""

    reviewer_id: str
    reviewed_at: datetime
    guideline_version: str
    outcome: ReviewOutcome


class ExportedConversationRecord(StrictModel):
    conversation_id: str
    partition: Literal["train", "dev", "test"]
    target_actor_id: str
    template_family: Optional[str] = None
    root_conversation_id: Optional[str] = None
    expert_reviews: list[ExportedExpertReviewMetadata] = Field(default_factory=list)
    messages: list[ExportedMessageRecord] = Field(min_length=1)


class PartitionStats(StrictModel):
    filename: str
    sha256: str
    conversation_count: int
    message_count: int
    non_system_message_count: int


class LeakageSummary(StrictModel):
    passed: bool
    error_count: int
    warning_count: int
    limitations: list[str]


class ExportManifest(StrictModel):
    schema_version: str
    dataset_kind: DatasetKind
    config_sha256: str
    dataset_content_sha256: str
    partitions: dict[str, PartitionStats]
    stage_label_counts: dict[str, dict[str, int]]
    expert_review_count: int
    leakage_summary: LeakageSummary
    agreement_summary: AgreementReport
    authorization: ExportAuthorization
    generated_at: datetime


def _canonical_json_bytes(payload: Any) -> bytes:
    text = json.dumps(
        payload,
        sort_keys=True,
        separators=(",", ":"),
        ensure_ascii=False,
    )
    return text.encode("utf-8")


def _canonical_json_sha256(payload: Any) -> str:
    return hashlib.sha256(_canonical_json_bytes(payload)).hexdigest()


def resolve_conversation_gold_labels(
    conversation: ConversationRecord,
    submissions: Sequence[AnnotatorSubmission],
    adjudications: Sequence[AdjudicationRecord],
    split: str,
) -> dict[tuple[str, GroomingStage], tuple[AnnotationLabel, Optional[UnknownReason], GoldLabelProvenance]]:
    """
    Resolve gold labels for all non-system (message_id, stage) slots using strict precedence:
      1. Valid third-party adjudication for disputed slots (comparing (label, unknown_reason)).
      2. Unanimous independent human annotations (>= 2 annotators).
      3. Single-annotator submission on `train` split.
      4. Raise ExportBlockedError on unresolved disagreements.
      5. Never use ExpertReviewRecord inputs.
    """
    cid = conversation.conversation_id
    for sub in submissions:
        if sub.conversation_id != cid:
            raise ExportValidationError(
                f"{cid}: submission belongs to foreign conversation {sub.conversation_id!r}"
            )
    for adj in adjudications:
        if adj.conversation_id != cid:
            raise ExportValidationError(
                f"{cid}: adjudication belongs to foreign conversation {adj.conversation_id!r}"
            )

    conv_submissions = list(submissions)
    conv_adjudications = list(adjudications)

    if not conv_submissions:
        raise ExportBlockedError(f"{cid}: no independent annotator submissions available")
    if split not in PARTITIONS:
        raise ExportValidationError(f"{cid}: invalid partition {split!r}")
    if split in ("dev", "test") and len(conv_submissions) < 2:
        raise ExportBlockedError(
            f"{cid}: split {split!r} requires at least 2 independent annotators"
        )

    annotator_ids = sorted({s.annotator_id for s in conv_submissions})
    if len(annotator_ids) != len(conv_submissions):
        raise ExportValidationError(f"{cid}: duplicate annotator submissions detected")

    msg_lookup = {msg.message_id: msg for msg in conversation.messages}
    expected_pairs = {
        (msg.message_id, stage)
        for msg in conversation.messages
        if not msg.is_system
        for stage in GroomingStage
    }

    def _check_ann_valid(ann: MessageStageAnnotation, actor_label: str) -> None:
        msg = msg_lookup.get(ann.message_id)
        if msg is None:
            raise ExportValidationError(
                f"{cid}: {actor_label} references unknown message_id {ann.message_id!r}"
            )
        if msg.is_system:
            raise ExportValidationError(
                f"{cid}: {actor_label} cannot annotate system message {ann.message_id!r}"
            )
        if msg.speaker_id == conversation.target_actor_id:
            if ann.label == AnnotationLabel.NOT_APPLICABLE:
                raise ExportValidationError(
                    f"{cid}: {actor_label} used not_applicable on target message {ann.message_id!r}"
                )
        elif ann.label != AnnotationLabel.NOT_APPLICABLE:
            raise ExportValidationError(
                f"{cid}: {actor_label} must use not_applicable on non-target message {ann.message_id!r}"
            )

    label_sources = sorted(
        {s.label_source for s in conv_submissions},
        key=lambda src: src.value,
    )
    guideline_versions = sorted({s.guideline_version for s in conv_submissions})

    sub_by_pair: dict[
        tuple[str, GroomingStage],
        list[tuple[str, AnnotationLabel, Optional[UnknownReason]]],
    ] = defaultdict(list)
    for sub in conv_submissions:
        sub_pairs = {(ann.message_id, ann.stage) for ann in sub.annotations}
        if sub_pairs != expected_pairs:
            raise ExportValidationError(
                f"{cid}: annotator {sub.annotator_id!r} annotations do not match expected message/stage coverage"
            )
        for ann in sub.annotations:
            _check_ann_valid(ann, f"annotator {sub.annotator_id!r}")
            sub_by_pair[(ann.message_id, ann.stage)].append(
                (sub.annotator_id, ann.label, ann.unknown_reason)
            )

    adj_by_pair: dict[
        tuple[str, GroomingStage],
        tuple[str, str, MessageStageAnnotation],
    ] = {}
    for adj in conv_adjudications:
        if adj.adjudicator_id in set(annotator_ids):
            raise ExportBlockedError(
                f"{cid}: adjudicator {adj.adjudicator_id!r} cannot be an original annotator"
            )
        for ann in adj.annotations:
            _check_ann_valid(ann, f"adjudicator {adj.adjudicator_id!r}")
            pair = (ann.message_id, ann.stage)
            if pair in adj_by_pair:
                raise ExportBlockedError(f"{cid}: duplicate adjudication for pair {pair}")
            adj_by_pair[pair] = (adj.adjudicator_id, adj.guideline_version, ann)

    resolved: dict[
        tuple[str, GroomingStage],
        tuple[AnnotationLabel, Optional[UnknownReason], GoldLabelProvenance],
    ] = {}

    for msg in conversation.messages:
        if msg.is_system:
            continue
        for stage in GroomingStage:
            pair = (msg.message_id, stage)
            decisions = sub_by_pair.get(pair, [])
            if len(decisions) != len(conv_submissions):
                raise ExportBlockedError(
                    f"{cid}: incomplete annotation coverage for {pair}"
                )

            # Strict comparison includes unknown_reason.
            unique_outcomes = {(lbl, reason) for _, lbl, reason in decisions}
            is_disputed = len(unique_outcomes) > 1

            if is_disputed:
                if pair not in adj_by_pair:
                    raise ExportBlockedError(
                        f"{cid}: unresolved disagreement for {pair} lacks adjudication"
                    )
                adjudicator_id, adj_guideline, adj_ann = adj_by_pair[pair]
                prov = GoldLabelProvenance(
                    resolution_source="adjudication",
                    annotator_ids=annotator_ids,
                    adjudicator_id=adjudicator_id,
                    label_sources=label_sources,
                    guideline_versions=sorted(set(guideline_versions) | {adj_guideline}),
                )
                resolved[pair] = (adj_ann.label, adj_ann.unknown_reason, prov)
            else:
                if pair in adj_by_pair:
                    raise ExportBlockedError(
                        f"{cid}: unexpected adjudication supplied for agreed pair {pair}"
                    )
                lbl, reason = next(iter(unique_outcomes))
                source_kind: Literal["unanimous_independent", "single_annotator_train"] = (
                    "single_annotator_train"
                    if len(conv_submissions) == 1
                    else "unanimous_independent"
                )
                prov = GoldLabelProvenance(
                    resolution_source=source_kind,
                    annotator_ids=annotator_ids,
                    adjudicator_id=None,
                    label_sources=label_sources,
                    guideline_versions=guideline_versions,
                )
                resolved[pair] = (lbl, reason, prov)

    return resolved


def _check_authorization(
    authorization: ExportAuthorization | None,
    cfg: Mapping[str, Any],
) -> ExportAuthorization:
    if authorization is None:
        raise ExportAuthorizationError(
            "Explicit ExportAuthorization is required; export fails closed by default."
        )
    if cfg.get("export", {}).get("allow_real_evidence_export", False) is not False:
        raise ExportAuthorizationError(
            "Configuration violates D2 policy: real operational evidence export must remain disabled."
        )
    if authorization.dataset_kind != DatasetKind.SYNTHETIC:
        raise ExportAuthorizationError(
            f"Export denied for dataset_kind={authorization.dataset_kind.value!r}: "
            "real operational evidence export is disabled in D2."
        )
    return authorization


def _validate_pre_export(
    conversations: Sequence[ConversationRecord],
    submissions: Sequence[AnnotatorSubmission],
    adjudications: Sequence[AdjudicationRecord],
    split_assignments: Mapping[str, str],
    expert_reviews: Sequence[ExpertReviewRecord],
    output_dir: Path,
    authorization: ExportAuthorization | None,
    overwrite_policy: OverwritePolicy,
    config: Mapping[str, Any] | None,
) -> tuple[dict[str, Any], ExportAuthorization, LeakageReport]:
    cfg = dict(config) if config is not None else load_config()
    cfg_errors = validate_config(cfg)
    if cfg_errors:
        raise ExportValidationError(
            f"Invalid configuration: {'; '.join(cfg_errors)}"
        )

    validated_auth = _check_authorization(authorization, cfg)

    if overwrite_policy != OverwritePolicy.FAIL:
        raise ExportValidationError(
            f"Unsupported overwrite_policy {overwrite_policy!r}; only 'fail' is supported in D2."
        )

    if output_dir.exists() or output_dir.is_symlink():
        raise FileExistsError(
            f"Export destination already exists under OverwritePolicy.FAIL: {output_dir}"
        )

    if not conversations:
        raise ExportValidationError("Cannot export an empty dataset")

    conversation_ids = [conv.conversation_id for conv in conversations]
    if set(split_assignments) != set(conversation_ids):
        raise ExportValidationError(
            "split_assignments must cover every conversation_id cleanly without reassignment"
        )
    for part in split_assignments.values():
        if part not in PARTITIONS:
            raise ExportValidationError(f"Invalid split partition {part!r}")
    for required_part in PARTITIONS:
        if not any(part == required_part for part in split_assignments.values()):
            raise ExportValidationError(
                f"Partition {required_part!r} cannot be empty during export"
            )

    dataset_errors = validate_dataset(
        list(conversations),
        list(submissions),
        list(adjudications),
        dict(split_assignments),
    )
    if dataset_errors:
        raise ExportValidationError("; ".join(dataset_errors))

    conv_id_set = set(conversation_ids)
    for review in expert_reviews:
        if review.conversation_id not in conv_id_set:
            raise ExportValidationError(
                f"Expert review references unknown conversation {review.conversation_id!r}"
            )

    leakage_report = detect_leakage(
        conversations,
        split_assignments,
        config=cfg,
    )
    if not leakage_report.passed:
        error_details = "; ".join(
            f.detail for f in leakage_report.findings if f.severity.value == "error"
        )
        raise ExportBlockedError(
            f"Export blocked by cross-partition leakage errors: {error_details}"
        )

    return cfg, validated_auth, leakage_report


def _build_exported_conversation(
    conv: ConversationRecord,
    split: Literal["train", "dev", "test"],
    resolved_labels: Mapping[
        tuple[str, GroomingStage],
        tuple[AnnotationLabel, Optional[UnknownReason], GoldLabelProvenance],
    ],
    reviews: Sequence[ExpertReviewRecord],
) -> ExportedConversationRecord:
    exported_messages: list[ExportedMessageRecord] = []
    for msg in conv.messages:
        # Compute dataset_text_sha256 on an immutable copy without mutating caller objects.
        hashed_msg: MessageRecord = (
            with_dataset_text_hash(msg)
            if msg.dataset_text_sha256 is None
            else msg.model_copy()
        )
        if hashed_msg.dataset_text_sha256 is None:
            raise RuntimeError("dataset_text_sha256 computation failed unexpectedly")

        stage_labels: dict[GroomingStage, ExportedMessageAnnotation] = {}
        if not hashed_msg.is_system:
            for stage in GroomingStage:
                lbl, reason, prov = resolved_labels[(hashed_msg.message_id, stage)]
                stage_labels[stage] = ExportedMessageAnnotation(
                    stage=stage,
                    label=lbl,
                    unknown_reason=reason,
                    provenance=prov,
                )

        exported_messages.append(
            ExportedMessageRecord(
                message_id=hashed_msg.message_id,
                speaker_id=hashed_msg.speaker_id,
                is_system=hashed_msg.is_system,
                is_target_actor=(
                    not hashed_msg.is_system
                    and hashed_msg.speaker_id == conv.target_actor_id
                ),
                text_original=hashed_msg.content,
                original_evidence_sha256=hashed_msg.original_evidence_sha256,
                dataset_text_sha256=hashed_msg.dataset_text_sha256,
                stage_labels=stage_labels,
            )
        )

    ordered_reviews = [
        ExportedExpertReviewMetadata(
            reviewer_id=review.reviewer_id,
            reviewed_at=review.reviewed_at,
            guideline_version=review.guideline_version,
            outcome=review.outcome,
        )
        for review in sorted(
            reviews,
            key=lambda r: (
                r.reviewed_at.astimezone(timezone.utc).isoformat(),
                r.reviewer_id,
            ),
        )
    ]

    return ExportedConversationRecord(
        conversation_id=conv.conversation_id,
        partition=split,
        target_actor_id=conv.target_actor_id,
        template_family=conv.template_family,
        root_conversation_id=conv.root_conversation_id,
        expert_reviews=ordered_reviews,
        messages=exported_messages,
    )


_LINUX_AT_FDCWD = -100
_LINUX_RENAME_NOREPLACE = 1


def _atomic_commit_dir_no_replace(staging_dir: Path, output_dir: Path) -> None:
    """
    Atomically publish `staging_dir` as `output_dir` without replacing any existing
    file, symlink, non-empty directory, or empty directory.

    Uses Linux `renameat2(..., RENAME_NOREPLACE)` and fails closed if unsupported,
    never falling back to unsafe `os.rename`.
    """
    if sys.platform != "linux":
        raise ExportError(
            "Atomic no-replace directory commit requires Linux renameat2 RENAME_NOREPLACE; "
            f"unsupported platform {sys.platform!r}, failing closed."
        )

    libc_name = ctypes.util.find_library("c")
    if not libc_name:
        raise ExportError(
            "Atomic no-replace directory commit failed closed: C library unavailable."
        )
    libc = ctypes.CDLL(libc_name, use_errno=True)
    renameat2 = getattr(libc, "renameat2", None)
    if renameat2 is None:
        raise ExportError(
            "Atomic no-replace directory commit failed closed: renameat2 unavailable."
        )

    renameat2.argtypes = [
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_int,
        ctypes.c_char_p,
        ctypes.c_uint,
    ]
    renameat2.restype = ctypes.c_int

    ctypes.set_errno(0)
    rc = renameat2(
        _LINUX_AT_FDCWD,
        os.fsencode(str(staging_dir)),
        _LINUX_AT_FDCWD,
        os.fsencode(str(output_dir)),
        _LINUX_RENAME_NOREPLACE,
    )
    if rc == 0:
        dir_fd = os.open(str(output_dir.parent), os.O_RDONLY)
        try:
            os.fsync(dir_fd)
        except OSError:
            pass
        finally:
            os.close(dir_fd)
        return

    err = ctypes.get_errno()
    if err in (errno.EEXIST, errno.ENOTEMPTY):
        raise FileExistsError(
            f"Export destination already exists (including concurrently): {output_dir}"
        ) from OSError(err, os.strerror(err), str(output_dir))
    if err in (errno.ENOSYS, errno.EINVAL, errno.EOPNOTSUPP):
        raise ExportError(
            f"Filesystem/kernel rejected atomic RENAME_NOREPLACE ({os.strerror(err)}); "
            "failing closed without calling unsafe os.rename."
        ) from OSError(err, os.strerror(err), str(output_dir))
    raise OSError(err, os.strerror(err), str(output_dir))


def export_dataset(
    conversations: Sequence[ConversationRecord],
    submissions: Sequence[AnnotatorSubmission],
    adjudications: Sequence[AdjudicationRecord],
    split_assignments: Mapping[str, str],
    output_dir: Path,
    *,
    expert_reviews: Sequence[ExpertReviewRecord] = (),
    authorization: ExportAuthorization | None = None,
    overwrite_policy: OverwritePolicy = OverwritePolicy.FAIL,
    config: Mapping[str, Any] | None = None,
) -> ExportManifest:
    """
    Validate, resolve gold labels, verify leakage & authorization gates,
    and atomically write canonical JSONL partitions plus manifest.json.
    """
    cfg, validated_auth, leakage_report = _validate_pre_export(
        conversations,
        submissions,
        adjudications,
        split_assignments,
        expert_reviews,
        output_dir,
        authorization,
        overwrite_policy,
        config,
    )

    submissions_by_conv: dict[str, list[AnnotatorSubmission]] = defaultdict(list)
    for sub in submissions:
        submissions_by_conv[sub.conversation_id].append(sub)

    adjudications_by_conv: dict[str, list[AdjudicationRecord]] = defaultdict(list)
    for adj in adjudications:
        adjudications_by_conv[adj.conversation_id].append(adj)

    reviews_by_conv: dict[str, list[ExpertReviewRecord]] = defaultdict(list)
    for rev in expert_reviews:
        reviews_by_conv[rev.conversation_id].append(rev)

    # Resolve all gold labels before any I/O.
    exported_by_partition: dict[str, list[ExportedConversationRecord]] = {
        part: [] for part in PARTITIONS
    }
    stage_label_counters: dict[str, Counter[str]] = {
        stage.value: Counter() for stage in GroomingStage
    }

    for conv in sorted(conversations, key=lambda c: c.conversation_id):
        cid = conv.conversation_id
        part = split_assignments[cid]
        resolved = resolve_conversation_gold_labels(
            conv,
            submissions_by_conv[cid],
            adjudications_by_conv[cid],
            part,
        )
        for (_, stage), (lbl, _, _) in resolved.items():
            stage_label_counters[stage.value][lbl.value] += 1

        exported_conv = _build_exported_conversation(
            conv,
            part,  # type: ignore[arg-type]
            resolved,
            reviews_by_conv[cid],
        )
        exported_by_partition[part].append(exported_conv)

    # Agreement metrics are advisory diagnostics only; never block export.
    agreement_report = compute_stage_agreement(
        conversations,
        submissions,
        split_assignments,
        config=cfg,
    )

    partition_bytes: dict[str, bytes] = {}
    partition_stats: dict[str, PartitionStats] = {}
    partition_cids: dict[str, list[str]] = {}

    for part in PARTITIONS:
        records = exported_by_partition[part]
        lines = [
            _canonical_json_bytes(rec.model_dump(mode="json")) + b"\n"
            for rec in records
        ]
        blob = b"".join(lines)
        blob_sha = hashlib.sha256(blob).hexdigest()
        filename = f"{part}.jsonl"
        partition_bytes[filename] = blob
        partition_cids[part] = [rec.conversation_id for rec in records]
        msg_total = sum(len(rec.messages) for rec in records)
        non_sys_total = sum(
            sum(1 for m in rec.messages if not m.is_system)
            for rec in records
        )
        partition_stats[part] = PartitionStats(
            filename=filename,
            sha256=blob_sha,
            conversation_count=len(records),
            message_count=msg_total,
            non_system_message_count=non_sys_total,
        )

    config_sha256 = _canonical_json_sha256(cfg)
    content_core = {
        "schema_version": cfg["schema_version"],
        "dataset_kind": validated_auth.dataset_kind.value,
        "config_sha256": config_sha256,
        "partition_sha256": {part: partition_stats[part].sha256 for part in PARTITIONS},
        "partition_conversation_ids": partition_cids,
    }
    dataset_content_sha256 = _canonical_json_sha256(content_core)

    manifest = ExportManifest(
        schema_version=cfg["schema_version"],
        dataset_kind=validated_auth.dataset_kind,
        config_sha256=config_sha256,
        dataset_content_sha256=dataset_content_sha256,
        partitions=partition_stats,
        stage_label_counts={
            stage: dict(sorted(counter.items()))
            for stage, counter in stage_label_counters.items()
        },
        expert_review_count=len(expert_reviews),
        leakage_summary=LeakageSummary(
            passed=leakage_report.passed,
            error_count=leakage_report.error_count,
            warning_count=leakage_report.warning_count,
            limitations=leakage_report.limitations,
        ),
        agreement_summary=agreement_report,
        authorization=validated_auth,
        generated_at=datetime.now(timezone.utc),
    )

    manifest_filename = cfg["export"]["manifest_filename"]
    manifest_bytes = _canonical_json_bytes(manifest.model_dump(mode="json")) + b"\n"

    # Stage completely in a temporary sibling directory, then fail-closed atomic commit.
    output_dir.parent.mkdir(parents=True, exist_ok=True)
    staging_dir = Path(
        tempfile.mkdtemp(dir=str(output_dir.parent), prefix=".kaaval_export_tmp_")
    )
    try:
        for filename, data in {**partition_bytes, manifest_filename: manifest_bytes}.items():
            file_path = staging_dir / filename
            with file_path.open("wb") as handle:
                handle.write(data)
                handle.flush()
                os.fsync(handle.fileno())

        _atomic_commit_dir_no_replace(staging_dir, output_dir)
    finally:
        if staging_dir.exists():
            shutil.rmtree(staging_dir, ignore_errors=True)

    return manifest
