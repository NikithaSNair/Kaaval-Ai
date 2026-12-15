"""Reusable dataset integrity audit utility for KAAVAL-AI pilot and D2 datasets."""

from __future__ import annotations

import argparse
from collections import defaultdict
import csv
import json
from pathlib import Path
from typing import Any, Literal, Mapping, Optional, Sequence

from pydantic import Field

from .annotate import (
    FORBIDDEN_ANNOTATOR_MANIFEST_FILENAME,
    TEMPLATE_COLUMNS,
)
from .schemas import (
    ConversationRecord,
    StrictModel,
    compute_text_sha256,
    verify_text_sha256,
)
from .split import build_conversation_groups
from .validate import validate_root_integrity


REQUIRED_AUTHORING_META_KEYS: frozenset[str] = frozenset(
    {
        "conversation_id",
        "template_family",
        "language_style",
        "target_actor_id",
        "author_id",
        "synthetic",
        "guideline_version",
    }
)

FORBIDDEN_SOURCE_KEYS: frozenset[str] = frozenset(
    {
        "label",
        "labels",
        "stage_labels",
        "annotations",
        "expected_label",
        "expected_labels",
        "predicted",
        "predictions",
        "probability",
        "probabilities",
        "raw_score",
        "pseudo_label",
        "pseudo_labels",
        "scenario_category",
        "scenario_notes",
        "intended_scenario_design",
        "observable_conversational_evidence",
        "annotation_uncertainty",
    }
)

COORDINATOR_ONLY_KEYS: frozenset[str] = frozenset(
    {
        "scenario_category",
        "scenario_notes",
        "intended_scenario_design",
        "observable_conversational_evidence",
        "annotation_uncertainty",
    }
)


class AuditIssue(StrictModel):
    """One actionable dataset integrity finding."""

    severity: Literal["error", "warning"] = "error"
    code: str
    file: str
    message_id: Optional[str] = None
    detail: str
    remediation: str


class AuditReport(StrictModel):
    """Structured dataset integrity audit result."""

    status: Literal["PASS", "FAIL"]
    target_path: str
    checked_files: int
    checked_conversations: int
    checked_messages: int
    checked_annotator_packets: int = 0
    error_count: int
    warning_count: int
    issues: list[AuditIssue] = Field(default_factory=list)


def _scan_forbidden_keys(
    obj: Any,
    forbidden: frozenset[str],
    *,
    path: str = "$",
) -> list[tuple[str, str]]:
    hits: list[tuple[str, str]] = []
    if isinstance(obj, Mapping):
        for k, v in obj.items():
            key_str = str(k)
            if key_str.lower() in forbidden:
                hits.append((key_str, f"{path}.{key_str}"))
            hits.extend(_scan_forbidden_keys(v, forbidden, path=f"{path}.{key_str}"))
    elif isinstance(obj, list):
        for idx, item in enumerate(obj):
            hits.extend(_scan_forbidden_keys(item, forbidden, path=f"{path}[{idx}]"))
    return hits


def _build_report(
    *,
    target_path: Path,
    checked_files: int,
    checked_conversations: int,
    checked_messages: int,
    checked_packets: int,
    issues: Sequence[AuditIssue],
) -> AuditReport:
    error_count = sum(1 for issue in issues if issue.severity == "error")
    warning_count = sum(1 for issue in issues if issue.severity == "warning")
    return AuditReport(
        status="PASS" if error_count == 0 else "FAIL",
        target_path=str(target_path),
        checked_files=checked_files,
        checked_conversations=checked_conversations,
        checked_messages=checked_messages,
        checked_annotator_packets=checked_packets,
        error_count=error_count,
        warning_count=warning_count,
        issues=list(issues),
    )


def _audit_manifest_alignment(
    manifest_path: Path,
    parsed_entries: Mapping[str, tuple[Path, dict[str, Any], ConversationRecord]],
    issues: list[AuditIssue],
) -> None:
    try:
        manifest = json.loads(manifest_path.read_text(encoding="utf-8"))
    except Exception as exc:
        issues.append(
            AuditIssue(
                code="invalid_manifest_json",
                file=manifest_path.name,
                detail=f"Failed to parse authoring_manifest.json: {exc}",
                remediation="Fix JSON syntax in authoring_manifest.json.",
            )
        )
        return

    if not isinstance(manifest, Mapping):
        issues.append(
            AuditIssue(
                code="invalid_manifest_structure",
                file=manifest_path.name,
                detail="authoring_manifest.json must be a JSON object",
                remediation="Restore coordinator manifest object structure.",
            )
        )
        return

    if manifest.get("restricted_to") != "dataset_coordinator":
        issues.append(
            AuditIssue(
                code="manifest_missing_restriction_tag",
                file=manifest_path.name,
                detail="authoring_manifest.json must declare restricted_to='dataset_coordinator'",
                remediation="Set restricted_to='dataset_coordinator' on the manifest.",
            )
        )

    entries = manifest.get("conversations")
    if not isinstance(entries, list):
        issues.append(
            AuditIssue(
                code="invalid_manifest_conversations",
                file=manifest_path.name,
                detail="Manifest 'conversations' field must be a list",
                remediation="Provide a list of conversation metadata records in the manifest.",
            )
        )
        return

    if manifest.get("conversation_count") != len(entries):
        issues.append(
            AuditIssue(
                code="manifest_count_mismatch",
                file=manifest_path.name,
                detail=(
                    f"Manifest conversation_count={manifest.get('conversation_count')!r} "
                    f"does not match {len(entries)} entries"
                ),
                remediation="Update conversation_count to match the exact manifest entry count.",
            )
        )

    manifest_files: set[str] = set()
    for idx, entry in enumerate(entries):
        if not isinstance(entry, Mapping):
            issues.append(
                AuditIssue(
                    code="invalid_manifest_entry",
                    file=manifest_path.name,
                    detail=f"Manifest conversation entry[{idx}] is not a JSON object",
                    remediation="Ensure every manifest conversation entry is a mapping.",
                )
            )
            continue
        fname = str(entry.get("file") or "")
        manifest_files.add(fname)
        if fname not in parsed_entries:
            issues.append(
                AuditIssue(
                    code="manifest_missing_file",
                    file=manifest_path.name,
                    detail=f"Manifest references missing/invalid conversation file {fname!r}",
                    remediation="Ensure every manifest file exists and passes conversation validation.",
                )
            )
            continue

        _, meta, conv = parsed_entries[fname]
        for field_name, conv_val in (
            ("conversation_id", conv.conversation_id),
            ("template_family", conv.template_family),
            ("language_style", meta.get("language_style")),
            ("author_id", meta.get("author_id")),
            ("guideline_version", meta.get("guideline_version")),
        ):
            if entry.get(field_name) != conv_val:
                issues.append(
                    AuditIssue(
                        code="manifest_metadata_mismatch",
                        file=manifest_path.name,
                        detail=(
                            f"Manifest {fname} {field_name}={entry.get(field_name)!r} "
                            f"differs from conversation value {conv_val!r}"
                        ),
                        remediation=f"Align {field_name} between {fname} and authoring_manifest.json.",
                    )
                )

    extra_files = sorted(set(parsed_entries.keys()) - manifest_files)
    if extra_files:
        issues.append(
            AuditIssue(
                code="manifest_untracked_files",
                file=manifest_path.name,
                detail=f"Conversation file(s) not listed in authoring_manifest.json: {extra_files}",
                remediation="Register all dataset conversation files in authoring_manifest.json.",
            )
        )


def audit_dataset_directory(
    dataset_dir: Path,
    *,
    require_manifest: bool = False,
    allow_shared_variant_families: bool = True,
) -> AuditReport:
    """
    Audit a source/pilot dataset directory containing `*.json` conversation files
    (and optional coordinator `authoring_manifest.json`) against D2 invariants.
    """
    issues: list[AuditIssue] = []

    if not dataset_dir.is_dir():
        issues.append(
            AuditIssue(
                code="dataset_dir_missing",
                file=str(dataset_dir),
                detail=f"Dataset directory does not exist: {dataset_dir}",
                remediation="Provide an existing dataset directory path.",
            )
        )
        return _build_report(
            target_path=dataset_dir,
            checked_files=0,
            checked_conversations=0,
            checked_messages=0,
            checked_packets=0,
            issues=issues,
        )

    json_files = sorted(dataset_dir.glob("*.json"))
    manifest_path = dataset_dir / FORBIDDEN_ANNOTATOR_MANIFEST_FILENAME
    conv_files = [p for p in json_files if p.name != FORBIDDEN_ANNOTATOR_MANIFEST_FILENAME]

    if not conv_files:
        issues.append(
            AuditIssue(
                code="no_conversation_files",
                file=str(dataset_dir),
                detail="No conversation JSON files found in dataset directory",
                remediation="Ensure synthetic conversation JSON files exist in dataset_dir.",
            )
        )

    parsed_records: list[ConversationRecord] = []
    parsed_by_filename: dict[str, tuple[Path, dict[str, Any], ConversationRecord]] = {}
    conv_ids_seen: dict[str, str] = {}
    family_to_files: dict[str, list[tuple[str, ConversationRecord]]] = defaultdict(list)
    total_messages = 0

    for cf in conv_files:
        try:
            raw = json.loads(cf.read_text(encoding="utf-8"))
        except Exception as exc:
            issues.append(
                AuditIssue(
                    code="invalid_json",
                    file=cf.name,
                    detail=f"Malformed JSON: {exc}",
                    remediation="Fix JSON syntax errors without altering original message content.",
                )
            )
            continue

        if not isinstance(raw, dict):
            issues.append(
                AuditIssue(
                    code="invalid_root_type",
                    file=cf.name,
                    detail="Conversation JSON root must be an object",
                    remediation="Wrap conversation in the approved authoring_metadata + d2_conversation envelope.",
                )
            )
            continue

        for key, key_path in _scan_forbidden_keys(raw, FORBIDDEN_SOURCE_KEYS):
            issues.append(
                AuditIssue(
                    code="forbidden_source_field",
                    file=cf.name,
                    detail=f"Unexpected label/prediction/coordinator key {key!r} at {key_path}",
                    remediation=(
                        "Remove labels, predictions, and coordinator-only scenario fields "
                        "from annotator-facing conversation JSON files."
                    ),
                )
            )

        meta = raw.get("authoring_metadata")
        d2_raw = raw.get("d2_conversation")
        if not isinstance(meta, dict):
            issues.append(
                AuditIssue(
                    code="missing_authoring_metadata",
                    file=cf.name,
                    detail="Missing or invalid 'authoring_metadata' object",
                    remediation="Include authoring_metadata with all required fields.",
                )
            )
            meta = {}
        else:
            missing_meta = sorted(REQUIRED_AUTHORING_META_KEYS - set(meta.keys()))
            if missing_meta:
                issues.append(
                    AuditIssue(
                        code="incomplete_authoring_metadata",
                        file=cf.name,
                        detail=f"Missing required authoring_metadata field(s): {missing_meta}",
                        remediation="Populate every required authoring_metadata field.",
                    )
                )
            if meta.get("synthetic") is not True:
                issues.append(
                    AuditIssue(
                        code="non_synthetic_flag",
                        file=cf.name,
                        detail=f"authoring_metadata.synthetic must be true, got {meta.get('synthetic')!r}",
                        remediation="Confirm synthetic=true on synthetic pilot records.",
                    )
                )

        if not isinstance(d2_raw, dict):
            issues.append(
                AuditIssue(
                    code="missing_d2_conversation",
                    file=cf.name,
                    detail="Missing or invalid 'd2_conversation' object",
                    remediation="Provide a valid D2 ConversationRecord under 'd2_conversation'.",
                )
            )
            continue

        # Check pre-Pydantic raw message outer whitespace before StrictModel strips strings.
        raw_msgs = d2_raw.get("messages")
        if isinstance(raw_msgs, list):
            for idx, rm in enumerate(raw_msgs):
                if isinstance(rm, Mapping) and isinstance(rm.get("content"), str):
                    raw_content = rm["content"]
                    if raw_content != raw_content.strip():
                        issues.append(
                            AuditIssue(
                                code="leading_trailing_whitespace",
                                file=cf.name,
                                message_id=str(rm.get("message_id") or f"index:{idx}"),
                                detail="Message content contains leading/trailing whitespace stripped by D2 StrictModel",
                                remediation="Trim accidental outer whitespace or verify original_evidence_sha256 intentionally tracks raw whitespace.",
                            )
                        )

        try:
            conv = ConversationRecord.model_validate(d2_raw)
        except Exception as exc:
            issues.append(
                AuditIssue(
                    code="d2_schema_validation_failed",
                    file=cf.name,
                    detail=f"D2 ConversationRecord validation failed: {exc}",
                    remediation="Fix conversation schema errors (unique message_ids, non-empty speaker_ids, valid hashes).",
                )
            )
            continue

        total_messages += len(conv.messages)
        parsed_records.append(conv)
        parsed_by_filename[cf.name] = (cf, meta, conv)

        # Metadata vs d2_conversation cross-checks
        if meta:
            for key, conv_val in (
                ("conversation_id", conv.conversation_id),
                ("template_family", conv.template_family),
                ("root_conversation_id", conv.root_conversation_id),
                ("target_actor_id", conv.target_actor_id),
            ):
                if key in meta and meta.get(key) != conv_val:
                    issues.append(
                        AuditIssue(
                            code="metadata_d2_mismatch",
                            file=cf.name,
                            detail=(
                                f"authoring_metadata.{key}={meta.get(key)!r} "
                                f"does not match d2_conversation.{key}={conv_val!r}"
                            ),
                            remediation=f"Align {key} across authoring_metadata and d2_conversation.",
                        )
                    )

        if not conv.template_family:
            issues.append(
                AuditIssue(
                    code="missing_template_family",
                    file=cf.name,
                    detail="d2_conversation.template_family is missing or empty",
                    remediation="Assign a non-empty template_family for leakage-safe splitting.",
                )
            )
        else:
            family_to_files[conv.template_family].append((cf.name, conv))

        if conv.conversation_id in conv_ids_seen:
            issues.append(
                AuditIssue(
                    code="duplicate_conversation_id",
                    file=cf.name,
                    detail=(
                        f"Duplicate conversation_id {conv.conversation_id!r} "
                        f"(already seen in {conv_ids_seen[conv.conversation_id]})"
                    ),
                    remediation="Assign a unique conversation_id to every conversation file.",
                )
            )
        else:
            conv_ids_seen[conv.conversation_id] = cf.name

        non_system_msgs = [m for m in conv.messages if not m.is_system]
        if not non_system_msgs:
            issues.append(
                AuditIssue(
                    code="no_non_system_messages",
                    file=cf.name,
                    detail="Conversation has no non-system messages",
                    remediation="Include authored human messages in the conversation.",
                )
            )
        elif not any(m.speaker_id == conv.target_actor_id for m in non_system_msgs):
            issues.append(
                AuditIssue(
                    code="target_actor_absent",
                    file=cf.name,
                    detail=(
                        f"Declared target_actor_id {conv.target_actor_id!r} never appears "
                        "as speaker_id on any non-system message"
                    ),
                    remediation="Ensure target_actor_id matches the target speaker in messages.",
                )
            )

        for msg in conv.messages:
            expected_sha = compute_text_sha256(msg.content)
            if msg.dataset_text_sha256 is None:
                issues.append(
                    AuditIssue(
                        code="missing_dataset_text_sha256",
                        file=cf.name,
                        message_id=msg.message_id,
                        detail="dataset_text_sha256 is missing",
                        remediation=f"Set dataset_text_sha256 using with_dataset_text_hash() ({expected_sha}).",
                    )
                )
            elif not verify_text_sha256(msg.content, msg.dataset_text_sha256):
                issues.append(
                    AuditIssue(
                        code="dataset_text_sha256_mismatch",
                        file=cf.name,
                        message_id=msg.message_id,
                        detail="dataset_text_sha256 does not match sha256(content.encode('utf-8'))",
                        remediation="Recompute dataset_text_sha256 using ml.data.schemas.with_dataset_text_hash().",
                    )
                )

            if msg.original_evidence_sha256 is None:
                issues.append(
                    AuditIssue(
                        code="missing_original_evidence_sha256",
                        file=cf.name,
                        message_id=msg.message_id,
                        detail="original_evidence_sha256 is missing",
                        remediation="Record the authored raw UTF-8 SHA-256 hash in original_evidence_sha256.",
                    )
                )
            elif not verify_text_sha256(msg.content, msg.original_evidence_sha256):
                issues.append(
                    AuditIssue(
                        code="original_evidence_sha256_mismatch",
                        file=cf.name,
                        message_id=msg.message_id,
                        detail="original_evidence_sha256 does not match sha256(content.encode('utf-8'))",
                        remediation="Verify whether outer whitespace or content changed relative to original source text.",
                    )
                )

    # Global root-chain and template-family consistency checks using D2 validators.
    if len(parsed_records) == len(conv_ids_seen) and parsed_records:
        for err in validate_root_integrity(parsed_records):
            issues.append(
                AuditIssue(
                    code="root_integrity_error",
                    file=str(dataset_dir),
                    detail=err,
                    remediation="Ensure root_conversation_id references an existing root without cycles.",
                )
            )
        try:
            groups = build_conversation_groups(parsed_records)
            group_by_cid = {cid: idx for idx, g in enumerate(groups) for cid in g}
        except Exception as exc:
            issues.append(
                AuditIssue(
                    code="grouping_error",
                    file=str(dataset_dir),
                    detail=f"build_conversation_groups() failed: {exc}",
                    remediation="Fix duplicate IDs or invalid root references.",
                )
            )
            group_by_cid = {}

        for fam, items in sorted(family_to_files.items()):
            if len(items) > 1:
                if not allow_shared_variant_families:
                    files_list = [fn for fn, _ in items]
                    issues.append(
                        AuditIssue(
                            code="duplicate_template_family",
                            file=", ".join(files_list),
                            detail=f"Shared template_family {fam!r} across {files_list}",
                            remediation="Assign distinct template_family values to independent scenarios.",
                        )
                    )
                else:
                    # Only permitted when conversations share a valid root chain (`root_conversation_id`).
                    has_unrooted = [fn for fn, c in items if c.root_conversation_id is None]
                    group_indices = {group_by_cid.get(c.conversation_id) for _, c in items}
                    if len(has_unrooted) > 1 or len(group_indices) != 1:
                        files_list = [fn for fn, _ in items]
                        issues.append(
                            AuditIssue(
                                code="unlinked_template_family_collision",
                                file=", ".join(files_list),
                                detail=(
                                    f"Conversations {files_list} share template_family {fam!r} "
                                    "without a single linked root_conversation_id variant chain"
                                ),
                                remediation="Either assign distinct template_family IDs or set root_conversation_id on intentional variants.",
                            )
                        )

    if manifest_path.exists():
        _audit_manifest_alignment(manifest_path, parsed_by_filename, issues)
    elif require_manifest:
        issues.append(
            AuditIssue(
                code="missing_authoring_manifest",
                file=FORBIDDEN_ANNOTATOR_MANIFEST_FILENAME,
                detail="Expected coordinator authoring_manifest.json is missing",
                remediation="Verify coordinator manifest path or run without --require-manifest.",
            )
        )

    return _build_report(
        target_path=dataset_dir,
        checked_files=len(json_files),
        checked_conversations=len(parsed_records),
        checked_messages=total_messages,
        checked_packets=0,
        issues=issues,
    )


def audit_annotator_packet(
    packet_dir: Path,
    *,
    source_dataset_dir: Optional[Path] = None,
) -> AuditReport:
    """
    Verify an annotator packet directory is strictly blind:
      - never contains `authoring_manifest.json` or coordinator-only scenario keys;
      - validates any copied conversation JSONs (without manifest leakage);
      - validates any CSV templates against `TEMPLATE_COLUMNS` and zero leaked labels.
    """
    issues: list[AuditIssue] = []

    if not packet_dir.is_dir():
        issues.append(
            AuditIssue(
                code="packet_dir_missing",
                file=str(packet_dir),
                detail=f"Annotator packet directory not found: {packet_dir}",
                remediation="Generate the packet using ml.data.annotate prepare-packet.",
            )
        )
        return _build_report(
            target_path=packet_dir,
            checked_files=0,
            checked_conversations=0,
            checked_messages=0,
            checked_packets=0,
            issues=issues,
        )

    all_files = sorted(p for p in packet_dir.rglob("*") if p.is_file())
    checked_conversations = 0
    checked_messages = 0
    seen_annotators: set[str] = set()

    for file_path in all_files:
        rel = str(file_path.relative_to(packet_dir))
        if file_path.name == FORBIDDEN_ANNOTATOR_MANIFEST_FILENAME:
            issues.append(
                AuditIssue(
                    code="coordinator_manifest_exposed",
                    file=rel,
                    detail="Coordinator-only authoring_manifest.json found inside annotator packet",
                    remediation="Delete authoring_manifest.json from the annotator packet and regenerate via prepare-packet.",
                )
            )
            continue

        if file_path.suffix.lower() == ".json":
            try:
                raw = json.loads(file_path.read_text(encoding="utf-8"))
            except Exception as exc:
                issues.append(
                    AuditIssue(
                        code="packet_invalid_json",
                        file=rel,
                        detail=f"Malformed JSON in annotator packet: {exc}",
                        remediation="Restore blind conversation JSON via prepare-packet.",
                    )
                )
                continue

            for key, path in _scan_forbidden_keys(raw, COORDINATOR_ONLY_KEYS):
                issues.append(
                    AuditIssue(
                        code="coordinator_metadata_exposed",
                        file=rel,
                        detail=f"Coordinator-only key {key!r} exposed in packet at {path}",
                        remediation="Remove coordinator scenario metadata from annotator-facing JSON.",
                    )
                )
            if isinstance(raw, Mapping) and raw.get("restricted_to") == "dataset_coordinator":
                issues.append(
                    AuditIssue(
                        code="coordinator_manifest_exposed",
                        file=rel,
                        detail="File carries restricted_to='dataset_coordinator' inside annotator packet",
                        remediation="Remove coordinator file from annotator directory.",
                    )
                )
            if isinstance(raw, Mapping) and isinstance(raw.get("annotator_id"), str):
                seen_annotators.add(raw["annotator_id"])
                if len(seen_annotators) > 1:
                    issues.append(
                        AuditIssue(
                            code="cross_annotator_exposure",
                            file=rel,
                            detail=f"Multiple annotator_ids {sorted(seen_annotators)} exposed in one packet",
                            remediation="Separate each independent annotator into an isolated directory.",
                        )
                    )

        elif file_path.suffix.lower() == ".csv":
            try:
                with file_path.open("r", encoding="utf-8-sig", newline="") as handle:
                    reader = csv.DictReader(handle)
                    if reader.fieldnames is None or tuple(reader.fieldnames) != TEMPLATE_COLUMNS:
                        issues.append(
                            AuditIssue(
                                code="packet_invalid_csv_header",
                                file=rel,
                                detail=f"CSV columns {reader.fieldnames!r} do not match {TEMPLATE_COLUMNS!r}",
                                remediation="Regenerate CSV template using ml.data.annotate.",
                            )
                        )
                    raw_txt = file_path.read_text(encoding="utf-8-sig")
                    for key in COORDINATOR_ONLY_KEYS:
                        if key in raw_txt:
                            issues.append(
                                AuditIssue(
                                    code="coordinator_metadata_in_csv",
                                    file=rel,
                                    detail=f"Coordinator-only field name {key!r} found inside CSV",
                                    remediation="Regenerate blind CSV template using ml.data.annotate.",
                                )
                            )
            except Exception as exc:
                issues.append(
                    AuditIssue(
                        code="packet_csv_read_error",
                        file=rel,
                        detail=f"Failed to read CSV file: {exc}",
                        remediation="Inspect CSV encoding (utf-8-sig expected).",
                    )
                )

    conv_dir = packet_dir / "conversations"
    if conv_dir.is_dir():
        conv_report = audit_dataset_directory(conv_dir, require_manifest=False)
        checked_conversations = conv_report.checked_conversations
        checked_messages = conv_report.checked_messages
        for issue in conv_report.issues:
            issues.append(
                issue.model_copy(update={"file": f"conversations/{issue.file}"})
            )

    if source_dataset_dir is not None and conv_dir.is_dir():
        src_convs = sorted(p.name for p in source_dataset_dir.glob("pilot_conv_*.json"))
        pkt_convs = sorted(p.name for p in conv_dir.glob("pilot_conv_*.json"))
        if src_convs != pkt_convs:
            issues.append(
                AuditIssue(
                    code="packet_conversation_set_mismatch",
                    file=str(conv_dir),
                    detail=f"Packet conversation files {pkt_convs} do not match source {src_convs}",
                    remediation="Regenerate annotator packet from source batch directory.",
                )
            )

    return _build_report(
        target_path=packet_dir,
        checked_files=len(all_files),
        checked_conversations=checked_conversations,
        checked_messages=checked_messages,
        checked_packets=1,
        issues=issues,
    )


def format_audit_report(report: AuditReport) -> str:
    """Format a human-readable PASS/FAIL integrity audit summary."""
    lines = [
        f"KAAVAL-AI Dataset Integrity Audit: {report.status}",
        f"Target: {report.target_path}",
        (
            f"Checked: files={report.checked_files}, "
            f"conversations={report.checked_conversations}, "
            f"messages={report.checked_messages}, "
            f"annotator_packets={report.checked_annotator_packets}"
        ),
        f"Errors: {report.error_count} | Warnings: {report.warning_count}",
    ]
    if report.issues:
        lines.append("")
        lines.append("Findings:")
        for idx, issue in enumerate(report.issues, start=1):
            loc = f"{issue.file}" + (f" ({issue.message_id})" if issue.message_id else "")
            lines.append(
                f"  {idx}. [{issue.severity.upper()}] {issue.code} @ {loc}: {issue.detail}"
            )
            lines.append(f"     Action: {issue.remediation}")
    return "\n".join(lines)


def _parse_args(argv: Optional[Sequence[str]] = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(
        description="KAAVAL-AI Dataset Integrity Audit Utility"
    )
    parser.add_argument(
        "--dataset-dir",
        type=Path,
        default=None,
        help="Path to dataset directory containing conversation JSON files.",
    )
    parser.add_argument(
        "--annotator-packet",
        type=Path,
        default=None,
        help="Optional annotator packet directory to verify blind isolation.",
    )
    parser.add_argument(
        "--require-manifest",
        action="store_true",
        help="Require and cross-check authoring_manifest.json in --dataset-dir.",
    )
    parser.add_argument(
        "--disallow-shared-families",
        action="store_true",
        help="Flag any shared template_family across conversations even with root_conversation_id.",
    )
    parser.add_argument(
        "--json",
        action="store_true",
        help="Emit structured JSON audit report instead of text summary.",
    )
    return parser.parse_args(argv)


def main(argv: Optional[Sequence[str]] = None) -> int:
    args = _parse_args(argv)
    if args.dataset_dir is None and args.annotator_packet is None:
        raise SystemExit("Provide --dataset-dir and/or --annotator-packet")

    reports: list[AuditReport] = []
    if args.dataset_dir is not None:
        reports.append(
            audit_dataset_directory(
                args.dataset_dir,
                require_manifest=args.require_manifest,
                allow_shared_variant_families=not args.disallow_shared_families,
            )
        )
    if args.annotator_packet is not None:
        reports.append(
            audit_annotator_packet(
                args.annotator_packet,
                source_dataset_dir=args.dataset_dir,
            )
        )

    if args.json:
        payload = (
            reports[0].model_dump(mode="json")
            if len(reports) == 1
            else [r.model_dump(mode="json") for r in reports]
        )
        print(json.dumps(payload, indent=2, ensure_ascii=False))
    else:
        for idx, rep in enumerate(reports):
            if idx > 0:
                print("\n" + ("-" * 60) + "\n")
            print(format_audit_report(rep))

    return 0 if all(r.status == "PASS" for r in reports) else 1


if __name__ == "__main__":
    raise SystemExit(main())
