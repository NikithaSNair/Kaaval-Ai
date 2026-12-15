"""Focused tests for KAAVAL-AI dataset integrity audit utility (neutral fixtures only)."""

from __future__ import annotations

import json
from pathlib import Path

import pytest

from ml.data.annotate import prepare_annotator_workspace
from ml.data.audit import (
    audit_annotator_packet,
    audit_dataset_directory,
    format_audit_report,
    main as audit_cli_main,
)
from ml.data.schemas import (
    ConversationRecord,
    MessageRecord,
    compute_text_sha256,
    with_dataset_text_hash,
)


def _write_valid_conv(
    dest: Path,
    *,
    cid: str,
    family: str,
    root_cid: str | None = None,
    lang: str = "MANGLISH",
    messages: list[tuple[str, str | None, bool, str]] | None = None,
) -> dict:
    raw_msgs = messages or [
        ("m-001", "actor_a", False, "Library open timing update posted."),
        ("m-002", "actor_b", False, "Okay, thanks for confirming."),
    ]
    msg_dicts = []
    for mid, spk, is_sys, content in raw_msgs:
        hashed = with_dataset_text_hash(
            MessageRecord(
                message_id=mid,
                speaker_id=spk,
                is_system=is_sys,
                content=content,
                original_evidence_sha256=compute_text_sha256(content),
            )
        )
        msg_dicts.append(hashed.model_dump(mode="json"))

    conv = ConversationRecord(
        conversation_id=cid,
        target_actor_id="actor_a",
        template_family=family,
        root_conversation_id=root_cid,
        messages=[MessageRecord.model_validate(m) for m in msg_dicts],
    )
    envelope = {
        "authoring_metadata": {
            "conversation_id": cid,
            "template_family": family,
            "root_conversation_id": root_cid,
            "language_style": lang,
            "target_actor_id": "actor_a",
            "author_id": "neutral_author",
            "synthetic": True,
            "guideline_version": "docs/annotation_guidelines.md@v1",
        },
        "d2_conversation": conv.model_dump(mode="json"),
    }
    dest.write_text(json.dumps(envelope, indent=2, ensure_ascii=False), encoding="utf-8")
    return envelope


def _write_manifest(dataset_dir: Path, entries: list[dict]) -> None:
    manifest = {
        "batch_id": "test_batch",
        "restricted_to": "dataset_coordinator",
        "synthetic": True,
        "guideline_version": "docs/annotation_guidelines.md@v1",
        "conversation_count": len(entries),
        "conversations": entries,
    }
    (dataset_dir / "authoring_manifest.json").write_text(
        json.dumps(manifest, indent=2), encoding="utf-8"
    )


def _setup_valid_dataset(base: Path) -> Path:
    ds = base / "valid_ds"
    ds.mkdir(parents=True, exist_ok=True)
    _write_valid_conv(ds / "pilot_conv_001.json", cid="conv-1", family="fam-1")
    _write_valid_conv(
        ds / "pilot_conv_002.json",
        cid="conv-2",
        family="fam-1",
        root_cid="conv-1",
        lang="ML_SCRIPT",
        messages=[
            ("m-001", "actor_a", False, "ലൈബ്രറി സമയം മാറ്റിയിട്ടുണ്ട്."),
            ("m-002", "actor_b", False, "ശരി, നന്ദി."),
        ],
    )
    _write_manifest(
        ds,
        [
            {
                "conversation_id": "conv-1",
                "file": "pilot_conv_001.json",
                "template_family": "fam-1",
                "language_style": "MANGLISH",
                "scenario_category": "neutral_test",
                "author_id": "neutral_author",
                "synthetic": True,
                "guideline_version": "docs/annotation_guidelines.md@v1",
            },
            {
                "conversation_id": "conv-2",
                "file": "pilot_conv_002.json",
                "template_family": "fam-1",
                "language_style": "ML_SCRIPT",
                "scenario_category": "neutral_test_variant",
                "author_id": "neutral_author",
                "synthetic": True,
                "guideline_version": "docs/annotation_guidelines.md@v1",
            },
        ],
    )
    return ds


def test_valid_dataset_and_clean_annotator_packet_pass(tmp_path: Path) -> None:
    ds = _setup_valid_dataset(tmp_path)
    pkt = tmp_path / "ann_01_packet"
    prepare_annotator_workspace(ds, pkt, annotator_id="ann_01")

    ds_report = audit_dataset_directory(ds, require_manifest=True)
    assert ds_report.status == "PASS"
    assert ds_report.error_count == 0
    assert ds_report.checked_conversations == 2
    assert ds_report.checked_messages == 4

    pkt_report = audit_annotator_packet(pkt, source_dataset_dir=ds)
    assert pkt_report.status == "PASS"
    assert pkt_report.error_count == 0
    assert "PASS" in format_audit_report(pkt_report)

    assert audit_cli_main(["--dataset-dir", str(ds), "--annotator-packet", str(pkt), "--require-manifest"]) == 0


_BATCH_01_DIR = Path(__file__).resolve().parent.parent / "data" / "pilot" / "batch_01"


@pytest.mark.skipif(
    not _BATCH_01_DIR.is_dir(),
    reason="Local pilot dataset ml/data/pilot/batch_01 is excluded from repository",
)
def test_existing_batch_01_passes_audit_read_only() -> None:
    report = audit_dataset_directory(_BATCH_01_DIR, require_manifest=True)
    assert report.status == "PASS"
    assert report.checked_conversations == 5
    assert report.checked_messages == 51
    assert report.error_count == 0


def test_audit_detects_corrupted_hashes_and_duplicate_ids(tmp_path: Path) -> None:
    ds = _setup_valid_dataset(tmp_path)

    # Corrupt SHA-256 hash on conv-1 m-001
    p1 = ds / "pilot_conv_001.json"
    d1 = json.loads(p1.read_text(encoding="utf-8"))
    d1["d2_conversation"]["messages"][0]["original_evidence_sha256"] = "0" * 64
    d1["d2_conversation"]["messages"][0]["dataset_text_sha256"] = "f" * 64
    p1.write_text(json.dumps(d1), encoding="utf-8")

    # Duplicate conversation_id across files
    p2 = ds / "pilot_conv_002.json"
    d2 = json.loads(p2.read_text(encoding="utf-8"))
    d2["d2_conversation"]["conversation_id"] = "conv-1"
    d2["authoring_metadata"]["conversation_id"] = "conv-1"
    d2["d2_conversation"]["root_conversation_id"] = None
    d2["authoring_metadata"]["root_conversation_id"] = None
    p2.write_text(json.dumps(d2), encoding="utf-8")

    report = audit_dataset_directory(ds)
    codes = {issue.code for issue in report.issues}
    assert report.status == "FAIL"
    assert "d2_schema_validation_failed" in codes or "dataset_text_sha256_mismatch" in codes
    assert "FAIL" in format_audit_report(report)

    # Also verify standalone duplicate conversation_id with valid message hashes fails
    ds2 = tmp_path / "dup_cid"
    ds2.mkdir()
    _write_valid_conv(ds2 / "pilot_conv_001.json", cid="same-id", family="fam-a")
    _write_valid_conv(ds2 / "pilot_conv_002.json", cid="same-id", family="fam-b")
    rep_dup = audit_dataset_directory(ds2)
    assert rep_dup.status == "FAIL"
    assert "duplicate_conversation_id" in {i.code for i in rep_dup.issues}


def test_audit_detects_unexpected_labels_predictions_and_metadata_issues(
    tmp_path: Path,
) -> None:
    ds = tmp_path / "leaked_source"
    ds.mkdir()
    env = _write_valid_conv(ds / "pilot_conv_001.json", cid="c-1", family="fam-1")
    env["authoring_metadata"]["scenario_category"] = "should_not_be_here"
    env["d2_conversation"]["messages"][0]["labels"] = {"trust": "present"}
    env["d2_conversation"]["predicted"] = [0.9]
    (ds / "pilot_conv_001.json").write_text(json.dumps(env), encoding="utf-8")

    report = audit_dataset_directory(ds)
    assert report.status == "FAIL"
    codes = {i.code for i in report.issues}
    assert "forbidden_source_field" in codes
    assert "d2_schema_validation_failed" in codes


def test_audit_detects_unlinked_family_collision_and_manifest_mismatch(
    tmp_path: Path,
) -> None:
    ds = tmp_path / "family_collision"
    ds.mkdir()
    _write_valid_conv(ds / "pilot_conv_001.json", cid="c-1", family="shared-fam")
    _write_valid_conv(ds / "pilot_conv_002.json", cid="c-2", family="shared-fam")
    _write_manifest(
        ds,
        [
            {
                "conversation_id": "c-1",
                "file": "pilot_conv_001.json",
                "template_family": "wrong-fam",
                "language_style": "MANGLISH",
                "author_id": "neutral_author",
                "guideline_version": "docs/annotation_guidelines.md@v1",
            }
        ],
    )

    report = audit_dataset_directory(ds, require_manifest=True)
    assert report.status == "FAIL"
    codes = {i.code for i in report.issues}
    assert "unlinked_template_family_collision" in codes
    assert "manifest_metadata_mismatch" in codes
    assert "manifest_untracked_files" in codes


def test_audit_detects_manifest_leaked_into_annotator_packet(tmp_path: Path) -> None:
    ds = _setup_valid_dataset(tmp_path)
    pkt = tmp_path / "bad_packet"
    prepare_annotator_workspace(ds, pkt, annotator_id="ann_01")

    # Leak coordinator manifest into annotator packet
    (pkt / "authoring_manifest.json").write_text(
        (ds / "authoring_manifest.json").read_text(encoding="utf-8"),
        encoding="utf-8",
    )

    report = audit_annotator_packet(pkt, source_dataset_dir=ds)
    assert report.status == "FAIL"
    assert "coordinator_manifest_exposed" in {i.code for i in report.issues}
    assert audit_cli_main(["--annotator-packet", str(pkt)]) == 1
