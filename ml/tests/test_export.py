"""Focused tests for KAAVAL-AI D2 gold-label resolution and canonical export."""

from datetime import datetime, timezone
import hashlib
import json

from ml.data.validate import load_config
import pytest

from ml.data.export import (
    DatasetKind,
    ExportAuthorization,
    ExportAuthorizationError,
    ExportBlockedError,
    ExportManifest,
    ExportValidationError,
    OverwritePolicy,
    export_dataset,
    resolve_conversation_gold_labels,
)
from ml.data.schemas import (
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
    UnknownReason,
    compute_text_sha256,
)


NOW = datetime.now(timezone.utc)


def _msg(
    mid: str,
    content: str,
    *,
    speaker_id: str | None = "ACTOR_A",
    is_system: bool = False,
    original_evidence_sha256: str | None = None,
    dataset_text_sha256: str | None = None,
) -> MessageRecord:
    return MessageRecord(
        message_id=mid,
        speaker_id=None if is_system else speaker_id,
        content=content,
        is_system=is_system,
        original_evidence_sha256=original_evidence_sha256,
        dataset_text_sha256=dataset_text_sha256,
    )


def _sub(
    conv: ConversationRecord,
    annotator_id: str,
    overrides: dict[tuple[str, GroomingStage], tuple[AnnotationLabel, UnknownReason | None]] | None = None,
) -> AnnotatorSubmission:
    overrides = overrides or {}
    annotations: list[MessageStageAnnotation] = []
    for msg in conv.messages:
        if msg.is_system:
            continue
        is_target = msg.speaker_id == conv.target_actor_id
        for stage in GroomingStage:
            if not is_target:
                annotations.append(
                    MessageStageAnnotation(
                        message_id=msg.message_id,
                        stage=stage,
                        label=AnnotationLabel.NOT_APPLICABLE,
                    )
                )
            elif (msg.message_id, stage) in overrides:
                lbl, reason = overrides[(msg.message_id, stage)]
                annotations.append(
                    MessageStageAnnotation(
                        message_id=msg.message_id,
                        stage=stage,
                        label=lbl,
                        unknown_reason=reason,
                    )
                )
            else:
                annotations.append(
                    MessageStageAnnotation(
                        message_id=msg.message_id,
                        stage=stage,
                        label=AnnotationLabel.ABSENT,
                    )
                )

    return AnnotatorSubmission(
        conversation_id=conv.conversation_id,
        annotator_id=annotator_id,
        label_source=AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR,
        guideline_version="1.0",
        annotated_at=NOW,
        annotations=annotations,
    )


def _sample_dataset():
    c_train = ConversationRecord(
        conversation_id="C_TRAIN",
        target_actor_id="ACTOR_A",
        messages=[
            _msg("SYS1", "SYSTEM_LOG_JOINED_TRAIN_01", is_system=True),
            _msg("M1", "TRAIN_PLACEHOLDER_ALPHA_OVER_20_CHARS", original_evidence_sha256="b" * 64),
            _msg("M2", "TRAIN_NON_TARGET_REPLY_OVER_20_CHARS", speaker_id="ACTOR_B"),
        ],
    )
    c_dev = ConversationRecord(
        conversation_id="C_DEV",
        target_actor_id="ACTOR_A",
        messages=[
            _msg("M1", "DEV_PLACEHOLDER_BETA_OVER_20_CHARS"),
        ],
    )
    c_test = ConversationRecord(
        conversation_id="C_TEST",
        target_actor_id="ACTOR_A",
        messages=[
            _msg("M1", "TEST_PLACEHOLDER_GAMMA_OVER_20_CHARS"),
        ],
    )
    splits = {"C_TRAIN": "train", "C_DEV": "dev", "C_TEST": "test"}
    subs = [
        _sub(c_train, "ANN1", {("M1", GroomingStage.TRUST): (AnnotationLabel.PRESENT, None)}),
        _sub(c_dev, "ANN1", {("M1", GroomingStage.SECRECY): (AnnotationLabel.PRESENT, None)}),
        _sub(c_dev, "ANN2", {("M1", GroomingStage.SECRECY): (AnnotationLabel.ABSENT, None)}),
        _sub(c_test, "ANN1"),
        _sub(c_test, "ANN2"),
    ]
    adjs = [
        AdjudicationRecord(
            conversation_id="C_DEV",
            adjudicator_id="ADJ1",
            guideline_version="1.0",
            adjudicated_at=NOW,
            annotations=[
                MessageStageAnnotation(
                    message_id="M1",
                    stage=GroomingStage.SECRECY,
                    label=AnnotationLabel.PRESENT,
                )
            ],
        )
    ]
    return [c_train, c_dev, c_test], subs, adjs, splits


def test_export_fails_closed_when_authorization_is_missing(tmp_path) -> None:
    convs, subs, adjs, splits = _sample_dataset()
    out_dir = tmp_path / "export_none"

    with pytest.raises(ExportAuthorizationError, match="Explicit ExportAuthorization"):
        export_dataset(convs, subs, adjs, splits, out_dir)

    assert not out_dir.exists()


def test_export_rejects_real_evidence_unconditionally(tmp_path) -> None:
    convs, subs, adjs, splits = _sample_dataset()
    out_dir = tmp_path / "export_real"

    auth = ExportAuthorization(
        dataset_kind=DatasetKind.REAL_EVIDENCE,
        authorization_ref="CASE-AUTH-999",
        authorized_by="ADMIN_1",
        justification="Approved check",
    )
    with pytest.raises(ExportAuthorizationError, match="disabled in D2"):
        export_dataset(convs, subs, adjs, splits, out_dir, authorization=auth)

    assert not out_dir.exists()


def test_synthetic_export_writes_canonical_files_without_mutating_inputs(tmp_path) -> None:
    convs, subs, adjs, splits = _sample_dataset()
    convs_snapshot = [c.model_dump() for c in convs]
    sentinel_note = "PRIVATE_REVIEWER_NOTE_DO_NOT_EXPORT_SENTINEL_98765"
    expert_reviews = [
        ExpertReviewRecord(
            conversation_id="C_DEV",
            reviewer_id="EXP1",
            reviewed_at=NOW,
            guideline_version="1.0",
            outcome=ReviewOutcome.ACCEPTED,
            notes=sentinel_note,
        )
    ]
    reviews_snapshot = [r.model_dump() for r in expert_reviews]
    out_dir = tmp_path / "export_ok"

    manifest = export_dataset(
        convs,
        subs,
        adjs,
        splits,
        out_dir,
        expert_reviews=expert_reviews,
        authorization=ExportAuthorization(dataset_kind=DatasetKind.SYNTHETIC),
    )

    assert isinstance(manifest, ExportManifest)
    # Input objects remain completely unmutated (dataset_text_sha256 still None on original MessageRecord, notes preserved on caller input).
    assert [c.model_dump() for c in convs] == convs_snapshot
    assert [r.model_dump() for r in expert_reviews] == reviews_snapshot
    assert convs[0].messages[1].dataset_text_sha256 is None

    # All files present and match hashes; free-text reviewer notes never appear in any exported file.
    for filename in ("train.jsonl", "dev.jsonl", "test.jsonl", "manifest.json"):
        assert sentinel_note not in (out_dir / filename).read_text(encoding="utf-8")

    for part in ("train", "dev", "test"):
        jsonl_path = out_dir / f"{part}.jsonl"
        assert jsonl_path.exists()
        raw_bytes = jsonl_path.read_bytes()
        assert hashlib.sha256(raw_bytes).hexdigest() == manifest.partitions[part].sha256

    train_record = json.loads((out_dir / "train.jsonl").read_text(encoding="utf-8").strip())
    assert train_record["messages"][0]["is_system"] is True
    assert train_record["messages"][0]["stage_labels"] == {}
    assert train_record["messages"][1]["original_evidence_sha256"] == "b" * 64
    assert train_record["messages"][1]["dataset_text_sha256"] == compute_text_sha256(
        "TRAIN_PLACEHOLDER_ALPHA_OVER_20_CHARS"
    )
    assert train_record["messages"][1]["stage_labels"]["trust"]["provenance"]["resolution_source"] == (
        "single_annotator_train"
    )

    dev_record = json.loads((out_dir / "dev.jsonl").read_text(encoding="utf-8").strip())
    assert dev_record["messages"][0]["stage_labels"]["secrecy"]["label"] == "present"
    assert dev_record["messages"][0]["stage_labels"]["secrecy"]["provenance"]["resolution_source"] == (
        "adjudication"
    )
    assert dev_record["messages"][0]["stage_labels"]["secrecy"]["provenance"]["adjudicator_id"] == "ADJ1"
    assert len(dev_record["expert_reviews"]) == 1
    assert dev_record["expert_reviews"][0]["reviewer_id"] == "EXP1"
    assert dev_record["expert_reviews"][0]["outcome"] == "accepted"
    assert "notes" not in dev_record["expert_reviews"][0]

    # Low sample agreement (<10) is advisory only and must not block export.
    assert manifest.agreement_summary.advisory_only is True
    assert manifest.leakage_summary.passed is True


def test_dataset_content_sha256_is_reproducible_across_runs(tmp_path) -> None:
    convs, subs, adjs, splits = _sample_dataset()
    auth = ExportAuthorization(dataset_kind=DatasetKind.SYNTHETIC)

    m1 = export_dataset(convs, subs, adjs, splits, tmp_path / "run1", authorization=auth)
    m2 = export_dataset(convs, subs, adjs, splits, tmp_path / "run2", authorization=auth)

    assert m1.dataset_content_sha256 == m2.dataset_content_sha256
    for part in ("train", "dev", "test"):
        assert m1.partitions[part].sha256 == m2.partitions[part].sha256


def test_overwrite_policy_fail_blocks_existing_non_empty_directory(tmp_path) -> None:
    convs, subs, adjs, splits = _sample_dataset()
    out_dir = tmp_path / "existing"
    out_dir.mkdir()
    sentinel = out_dir / "user_data.txt"
    sentinel.write_text("DO_NOT_DELETE", encoding="utf-8")

    with pytest.raises(FileExistsError, match="already exists"):
        export_dataset(
            convs,
            subs,
            adjs,
            splits,
            out_dir,
            authorization=ExportAuthorization(dataset_kind=DatasetKind.SYNTHETIC),
            overwrite_policy=OverwritePolicy.FAIL,
        )

    assert sentinel.read_text(encoding="utf-8") == "DO_NOT_DELETE"


def test_overwrite_policy_fail_blocks_empty_dir_file_and_symlink(tmp_path) -> None:
    convs, subs, adjs, splits = _sample_dataset()
    auth = ExportAuthorization(dataset_kind=DatasetKind.SYNTHETIC)

    empty_dir = tmp_path / "empty_existing"
    empty_dir.mkdir()
    with pytest.raises(FileExistsError, match="already exists"):
        export_dataset(convs, subs, adjs, splits, empty_dir, authorization=auth)
    assert empty_dir.is_dir() and not any(empty_dir.iterdir())

    existing_file = tmp_path / "existing_file.txt"
    existing_file.write_text("KEEP_ME", encoding="utf-8")
    with pytest.raises(FileExistsError, match="already exists"):
        export_dataset(convs, subs, adjs, splits, existing_file, authorization=auth)
    assert existing_file.read_text(encoding="utf-8") == "KEEP_ME"

    dangling_link = tmp_path / "dangling_link"
    dangling_link.symlink_to(tmp_path / "missing_target")
    with pytest.raises(FileExistsError, match="already exists"):
        export_dataset(convs, subs, adjs, splits, dangling_link, authorization=auth)
    assert dangling_link.is_symlink()


def test_leakage_error_blocks_export_before_creating_destination(tmp_path) -> None:
    convs, subs, adjs, splits = _sample_dataset()
    # Inject identical >20 char text into dev and test.
    convs[2] = ConversationRecord(
        conversation_id="C_TEST",
        target_actor_id="ACTOR_A",
        messages=[_msg("M1", "DEV_PLACEHOLDER_BETA_OVER_20_CHARS")],
    )
    out_dir = tmp_path / "blocked_leak"

    with pytest.raises(ExportBlockedError, match="leakage errors"):
        export_dataset(
            convs,
            subs,
            adjs,
            splits,
            out_dir,
            authorization=ExportAuthorization(dataset_kind=DatasetKind.SYNTHETIC),
        )

    assert not out_dir.exists()


def test_shared_original_evidence_warning_does_not_block_export(tmp_path) -> None:
    convs, subs, adjs, splits = _sample_dataset()
    # Same original_evidence_sha256 across train and dev -> warning only, export proceeds.
    convs[1] = ConversationRecord(
        conversation_id="C_DEV",
        target_actor_id="ACTOR_A",
        messages=[
            _msg(
                "M_DEV_1",
                "DEV_PLACEHOLDER_BETA_OVER_20_CHARS",
                original_evidence_sha256="b" * 64,
            )
        ],
    )
    subs[1] = _sub(convs[1], "ANN1", {("M_DEV_1", GroomingStage.SECRECY): (AnnotationLabel.PRESENT, None)})
    subs[2] = _sub(convs[1], "ANN2", {("M_DEV_1", GroomingStage.SECRECY): (AnnotationLabel.ABSENT, None)})
    adjs[0] = AdjudicationRecord(
        conversation_id="C_DEV",
        adjudicator_id="ADJ1",
        guideline_version="1.0",
        adjudicated_at=NOW,
        annotations=[
            MessageStageAnnotation(
                message_id="M_DEV_1",
                stage=GroomingStage.SECRECY,
                label=AnnotationLabel.PRESENT,
            )
        ],
    )

    manifest = export_dataset(
        convs,
        subs,
        adjs,
        splits,
        tmp_path / "export_warn",
        authorization=ExportAuthorization(dataset_kind=DatasetKind.SYNTHETIC),
    )
    assert manifest.leakage_summary.passed is True
    assert manifest.leakage_summary.warning_count >= 1

    strict_cfg = load_config()
    strict_cfg["leakage"]["strict_original_evidence_isolation"] = True
    strict_out = tmp_path / "export_strict_blocked"
    with pytest.raises(ExportBlockedError, match="leakage errors"):
        export_dataset(
            convs,
            subs,
            adjs,
            splits,
            strict_out,
            authorization=ExportAuthorization(dataset_kind=DatasetKind.SYNTHETIC),
            config=strict_cfg,
        )
    assert not strict_out.exists()


def test_gold_resolution_treats_differing_unknown_reasons_as_disagreement() -> None:
    conv = ConversationRecord(
        conversation_id="C1",
        target_actor_id="ACTOR_A",
        messages=[_msg("M1", "NEUTRAL_PLACEHOLDER_UNKNOWN_REASON_CHECK")],
    )
    sub1 = _sub(
        conv,
        "ANN1",
        {("M1", GroomingStage.TRUST): (AnnotationLabel.UNKNOWN, UnknownReason.AMBIGUOUS_CONTEXT)},
    )
    sub2 = _sub(
        conv,
        "ANN2",
        {("M1", GroomingStage.TRUST): (AnnotationLabel.UNKNOWN, UnknownReason.INSUFFICIENT_HISTORY)},
    )

    with pytest.raises(ExportBlockedError, match="unresolved disagreement"):
        resolve_conversation_gold_labels(conv, [sub1, sub2], [], "dev")

    adj = AdjudicationRecord(
        conversation_id="C1",
        adjudicator_id="ADJ1",
        guideline_version="1.0",
        adjudicated_at=NOW,
        annotations=[
            MessageStageAnnotation(
                message_id="M1",
                stage=GroomingStage.TRUST,
                label=AnnotationLabel.ABSENT,
            )
        ],
    )
    resolved = resolve_conversation_gold_labels(conv, [sub1, sub2], [adj], "dev")
    lbl, reason, prov = resolved[("M1", GroomingStage.TRUST)]
    assert lbl == AnnotationLabel.ABSENT
    assert reason is None
    assert prov.resolution_source == "adjudication"
    assert prov.adjudicator_id == "ADJ1"


def test_validation_error_blocks_export_without_reassigning_splits(tmp_path) -> None:
    convs, subs, adjs, splits = _sample_dataset()
    # Missing test partition in split_assignments must fail, never call split_conversations().
    bad_splits = {"C_TRAIN": "train", "C_DEV": "dev", "C_TEST": "dev"}
    out_dir = tmp_path / "bad_split"

    with pytest.raises(ExportValidationError, match="cannot be empty"):
        export_dataset(
            convs,
            subs,
            adjs,
            bad_splits,
            out_dir,
            authorization=ExportAuthorization(dataset_kind=DatasetKind.SYNTHETIC),
        )

    assert not out_dir.exists()


def test_standalone_gold_resolution_rejects_foreign_or_malformed_inputs() -> None:
    conv = ConversationRecord(
        conversation_id="C1",
        target_actor_id="ACTOR_A",
        messages=[_msg("M1", "NEUTRAL_MSG_01")],
    )

    foreign_sub = _sub(conv, "ANN1").model_copy(update={"conversation_id": "FOREIGN"})
    with pytest.raises(ExportValidationError, match="foreign conversation"):
        resolve_conversation_gold_labels(conv, [foreign_sub], [], "train")

    target_na_sub = _sub(conv, "ANN1", {("M1", GroomingStage.TRUST): (AnnotationLabel.NOT_APPLICABLE, None)})
    with pytest.raises(ExportValidationError, match="not_applicable on target message"):
        resolve_conversation_gold_labels(conv, [target_na_sub], [], "train")

    good_sub = _sub(conv, "ANN1")
    bad_adj = AdjudicationRecord(
        conversation_id="C1",
        adjudicator_id="ADJ1",
        guideline_version="1.0",
        adjudicated_at=NOW,
        annotations=[
            MessageStageAnnotation(
                message_id="UNKNOWN_M",
                stage=GroomingStage.TRUST,
                label=AnnotationLabel.ABSENT,
            )
        ],
    )
    with pytest.raises(ExportValidationError, match="unknown message_id"):
        resolve_conversation_gold_labels(conv, [good_sub], [bad_adj], "train")


def test_concurrent_destination_creation_between_validation_and_commit_fails_closed(
    tmp_path,
    monkeypatch,
) -> None:
    import ml.data.export as export_mod

    convs, subs, adjs, splits = _sample_dataset()
    auth = ExportAuthorization(dataset_kind=DatasetKind.SYNTHETIC)

    # Case 1: Empty directory created concurrently right before commit.
    out_empty_race = tmp_path / "race_empty_dir"
    real_commit = export_mod._atomic_commit_dir_no_replace

    def race_create_empty(staging_dir, output_dir):
        output_dir.mkdir()
        return real_commit(staging_dir, output_dir)

    monkeypatch.setattr(export_mod, "_atomic_commit_dir_no_replace", race_create_empty)
    with pytest.raises(FileExistsError, match="already exists"):
        export_dataset(convs, subs, adjs, splits, out_empty_race, authorization=auth)

    assert out_empty_race.is_dir()
    assert list(out_empty_race.iterdir()) == []
    assert not any(p.name.startswith(".kaaval_export_tmp_") for p in tmp_path.iterdir())

    # Case 2: Directory with concurrent user file created right before commit.
    out_file_race = tmp_path / "race_populated_dir"

    def race_create_with_file(staging_dir, output_dir):
        output_dir.mkdir()
        (output_dir / "concurrent.txt").write_text("CONCURRENT_DATA", encoding="utf-8")
        return real_commit(staging_dir, output_dir)

    monkeypatch.setattr(export_mod, "_atomic_commit_dir_no_replace", race_create_with_file)
    with pytest.raises(FileExistsError, match="already exists"):
        export_dataset(convs, subs, adjs, splits, out_file_race, authorization=auth)

    assert (out_file_race / "concurrent.txt").read_text(encoding="utf-8") == "CONCURRENT_DATA"
    assert not any(p.name.startswith(".kaaval_export_tmp_") for p in tmp_path.iterdir())
