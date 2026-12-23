"""Focused tests for KAAVAL-AI offline spreadsheet annotation workflow (neutral fixtures only)."""

from __future__ import annotations

import csv
from datetime import datetime, timezone
import json
from pathlib import Path

import pytest

from ml.data.annotate import (
    ADJUDICATION_COLUMNS,
    AnnotationWorkflowError,
    TEMPLATE_COLUMNS,
    assign_annotation_packets,
    csv_to_adjudications,
    csv_to_annotator_submissions,
    export_gold_batch,
    generate_annotation_template_csv,
    prepare_adjudication_csv,
    prepare_annotator_workspace,
    write_adjudications,
    write_annotator_submissions,
)
from ml.data.schemas import (
    AnnotationLabel,
    AnnotationSource,
    ConversationRecord,
    MessageRecord,
    with_dataset_text_hash,
)


def _create_neutral_batch(batch_dir: Path) -> None:
    batch_dir.mkdir(parents=True, exist_ok=True)
    raw_msgs = [
        ("m-001", None, True, "System notice: chat created"),
        ("m-002", "actor_a", False, "Hello, library study group starts at 10am 👍"),
        ("m-003", "actor_b", False, "നന്ദി, ഞാൻ കൃത്യസമയത്ത് എത്താം!"),
    ]
    d2_msgs = [
        with_dataset_text_hash(
            MessageRecord(
                message_id=mid,
                speaker_id=spk,
                is_system=is_sys,
                content=txt,
            )
        ).model_dump(mode="json")
        for mid, spk, is_sys, txt in raw_msgs
    ]
    conv = ConversationRecord(
        conversation_id="neutral-conv-001",
        target_actor_id="actor_a",
        template_family="neutral-fam-01",
        messages=[MessageRecord.model_validate(m) for m in d2_msgs],
    )
    envelope = {
        "authoring_metadata": {
            "conversation_id": "neutral-conv-001",
            "template_family": "neutral-fam-01",
            "language_style": "MIXED_EN_ML",
            "target_actor_id": "actor_a",
            "author_id": "test_author",
            "synthetic": True,
            "guideline_version": "docs/annotation_guidelines.md@v1",
        },
        "d2_conversation": conv.model_dump(mode="json"),
    }
    (batch_dir / "pilot_conv_001.json").write_text(
        json.dumps(envelope, indent=2, ensure_ascii=False), encoding="utf-8"
    )
    # Coordinator-only file must never leak into annotator packets or templates.
    (batch_dir / "authoring_manifest.json").write_text(
        json.dumps({"restricted_to": "dataset_coordinator", "scenario_category": "secret"}),
        encoding="utf-8",
    )


def _read_csv_rows(csv_path: Path) -> list[dict[str, str]]:
    with csv_path.open("r", encoding="utf-8-sig", newline="") as handle:
        return list(csv.DictReader(handle))


def _write_csv_rows(csv_path: Path, rows: list[dict[str, str]]) -> None:
    with csv_path.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(TEMPLATE_COLUMNS))
        writer.writeheader()
        writer.writerows(rows)


def _fill_neutral_valid_labels(rows: list[dict[str, str]]) -> list[dict[str, str]]:
    filled: list[dict[str, str]] = []
    for row in rows:
        copy = dict(row)
        if copy["actor_role"] == "target_actor":
            if copy["dimension"] == "trust":
                copy["label"] = "unknown"
                copy["unknown_reason"] = "ambiguous_context"
                copy["notes"] = "Neutral placeholder observation"
            else:
                copy["label"] = "absent"
                copy["unknown_reason"] = ""
        else:
            copy["label"] = "not_applicable"
            copy["unknown_reason"] = ""
        filled.append(copy)
    return filled


def test_template_generation_excludes_system_and_manifest_and_leaves_labels_blank(
    tmp_path: Path,
) -> None:
    batch_dir = tmp_path / "batch"
    _create_neutral_batch(batch_dir)
    csv_path = tmp_path / "template.csv"

    row_count = generate_annotation_template_csv(batch_dir, csv_path)
    # 2 non-system messages * 5 dimensions = 10 rows (system message m-001 excluded).
    assert row_count == 10

    rows = _read_csv_rows(csv_path)
    assert len(rows) == 10
    assert all(r["message_id"] != "m-001" for r in rows)
    assert all(r["label"] == "" and r["unknown_reason"] == "" and r["notes"] == "" for r in rows)
    content_joined = csv_path.read_text(encoding="utf-8-sig")
    assert "dataset_coordinator" not in content_joined
    assert "scenario_category" not in content_joined


def test_prepare_annotator_workspace_and_conversion_isolation(tmp_path: Path) -> None:
    batch_dir = tmp_path / "batch"
    _create_neutral_batch(batch_dir)

    ann1_dir = tmp_path / "annotator_01"
    ann2_dir = tmp_path / "annotator_02"
    csv1 = prepare_annotator_workspace(batch_dir, ann1_dir, annotator_id="ann_01")
    prepare_annotator_workspace(batch_dir, ann2_dir, annotator_id="ann_02")

    assert (ann1_dir / "conversations" / "pilot_conv_001.json").exists()
    assert not (ann1_dir / "authoring_manifest.json").exists()
    assert not (ann1_dir / "conversations" / "authoring_manifest.json").exists()
    assert not (ann2_dir / "authoring_manifest.json").exists()

    rows = _fill_neutral_valid_labels(_read_csv_rows(csv1))
    _write_csv_rows(csv1, rows)

    subs, notes = csv_to_annotator_submissions(
        csv1,
        batch_dir,
        annotator_id="ann_01",
        label_source=AnnotationSource.INDEPENDENT_HUMAN_ANNOTATOR,
        annotated_at=datetime(2026, 12, 13, 12, 0, tzinfo=timezone.utc),
    )
    assert len(subs) == 1
    assert len(subs[0].annotations) == 10
    assert len(notes) == 1

    out_dir = tmp_path / "submissions_ann_01"
    written = write_annotator_submissions(subs, out_dir, qualitative_notes=notes)
    assert any(p.name == "neutral-conv-001_submission.json" for p in written)
    assert any(p.name == "ann_01_qualitative_notes.json" for p in written)

    # Reject writing a second annotator into the same output directory.
    subs_other = [subs[0].model_copy(update={"annotator_id": "ann_02"})]
    with pytest.raises(AnnotationWorkflowError, match="already holds submissions"):
        write_annotator_submissions(subs_other, out_dir, overwrite=True)


def test_conversion_rejects_incomplete_and_duplicate_rows(tmp_path: Path) -> None:
    batch_dir = tmp_path / "batch"
    _create_neutral_batch(batch_dir)
    csv_path = tmp_path / "work.csv"
    generate_annotation_template_csv(batch_dir, csv_path)
    rows = _fill_neutral_valid_labels(_read_csv_rows(csv_path))

    # Incomplete (missing one row)
    missing_csv = tmp_path / "missing.csv"
    _write_csv_rows(missing_csv, rows[:-1])
    with pytest.raises(AnnotationWorkflowError, match="missing 1 message-dimension"):
        csv_to_annotator_submissions(missing_csv, batch_dir, annotator_id="ann_01")

    # Duplicate row
    dup_csv = tmp_path / "dup.csv"
    _write_csv_rows(dup_csv, rows + [rows[0]])
    with pytest.raises(AnnotationWorkflowError, match="duplicate"):
        csv_to_annotator_submissions(dup_csv, batch_dir, annotator_id="ann_01")


def test_conversion_rejects_invalid_labels_and_unknown_reasons(tmp_path: Path) -> None:
    batch_dir = tmp_path / "batch"
    _create_neutral_batch(batch_dir)
    csv_path = tmp_path / "work.csv"
    generate_annotation_template_csv(batch_dir, csv_path)
    base_rows = _fill_neutral_valid_labels(_read_csv_rows(csv_path))

    # Blank / missing label must fail (never auto-inferred)
    blank_rows = [dict(r) for r in base_rows]
    blank_rows[0]["label"] = ""
    blank_rows[0]["unknown_reason"] = ""
    _write_csv_rows(tmp_path / "blank.csv", blank_rows)
    with pytest.raises(AnnotationWorkflowError, match="missing label"):
        csv_to_annotator_submissions(tmp_path / "blank.csv", batch_dir, annotator_id="ann_01")

    # Target actor using not_applicable rejected
    bad_target = [dict(r) for r in base_rows]
    bad_target[1]["label"] = AnnotationLabel.NOT_APPLICABLE.value
    _write_csv_rows(tmp_path / "bad_target.csv", bad_target)
    with pytest.raises(AnnotationWorkflowError, match="target actor cannot use not_applicable"):
        csv_to_annotator_submissions(tmp_path / "bad_target.csv", batch_dir, annotator_id="ann_01")

    # Non-target actor using absent rejected
    bad_nontarget = [dict(r) for r in base_rows]
    bad_nontarget[-1]["label"] = AnnotationLabel.ABSENT.value
    _write_csv_rows(tmp_path / "bad_nontarget.csv", bad_nontarget)
    with pytest.raises(AnnotationWorkflowError, match="non-target actor must use not_applicable"):
        csv_to_annotator_submissions(tmp_path / "bad_nontarget.csv", batch_dir, annotator_id="ann_01")

    # Unknown label missing reason rejected
    no_reason = [dict(r) for r in base_rows]
    no_reason[0]["unknown_reason"] = ""
    _write_csv_rows(tmp_path / "no_reason.csv", no_reason)
    with pytest.raises(AnnotationWorkflowError, match="requires unknown_reason"):
        csv_to_annotator_submissions(tmp_path / "no_reason.csv", batch_dir, annotator_id="ann_01")

    # Invalid unknown_reason enum rejected
    bad_reason = [dict(r) for r in base_rows]
    bad_reason[0]["unknown_reason"] = "made_up_reason"
    _write_csv_rows(tmp_path / "bad_reason.csv", bad_reason)
    with pytest.raises(AnnotationWorkflowError, match="invalid unknown_reason"):
        csv_to_annotator_submissions(tmp_path / "bad_reason.csv", batch_dir, annotator_id="ann_01")

    # unknown_reason on absent label rejected
    extra_reason = [dict(r) for r in base_rows]
    extra_reason[1]["unknown_reason"] = "ambiguous_context"
    _write_csv_rows(tmp_path / "extra_reason.csv", extra_reason)
    with pytest.raises(AnnotationWorkflowError, match="only permitted for label='unknown'"):
        csv_to_annotator_submissions(tmp_path / "extra_reason.csv", batch_dir, annotator_id="ann_01")


def test_conversion_rejects_altered_source_text_and_system_message(tmp_path: Path) -> None:
    batch_dir = tmp_path / "batch"
    _create_neutral_batch(batch_dir)
    csv_path = tmp_path / "work.csv"
    generate_annotation_template_csv(batch_dir, csv_path)
    base_rows = _fill_neutral_valid_labels(_read_csv_rows(csv_path))

    # Altered text_original rejected
    altered = [dict(r) for r in base_rows]
    altered[0]["text_original"] = "Modified text!"
    _write_csv_rows(tmp_path / "altered.csv", altered)
    with pytest.raises(AnnotationWorkflowError, match="original message text was altered"):
        csv_to_annotator_submissions(tmp_path / "altered.csv", batch_dir, annotator_id="ann_01")

    # Injecting a system message row rejected
    sys_rows = [dict(r) for r in base_rows]
    sys_row = dict(base_rows[0])
    sys_row["message_id"] = "m-001"
    sys_row["speaker_id"] = ""
    sys_row["text_original"] = "System notice: chat created"
    sys_rows.append(sys_row)
    _write_csv_rows(tmp_path / "sys_row.csv", sys_rows)
    with pytest.raises(AnnotationWorkflowError, match="system message 'm-001' cannot appear"):
        csv_to_annotator_submissions(tmp_path / "sys_row.csv", batch_dir, annotator_id="ann_01")


def _create_three_family_neutral_batch(batch_dir: Path) -> None:
    batch_dir.mkdir(parents=True, exist_ok=True)
    specs = [
        ("neutral-conv-001", "neutral-fam-01", "MANGLISH", "Njan library-il undu, notes konduvaram."),
        ("neutral-conv-002", "neutral-fam-02", "EN", "See you at the science lab tomorrow morning."),
        ("neutral-conv-003", "neutral-fam-03", "ML_SCRIPT", "നാളെ പത്ത് മണിക്ക് ക്ലാസ്സിൽ കാണാം."),
    ]
    for idx, (cid, fam, lang, text_a) in enumerate(specs, start=1):
        msgs = [
            with_dataset_text_hash(MessageRecord(message_id="m-001", speaker_id=None, is_system=True, content="Session start")),
            with_dataset_text_hash(MessageRecord(message_id="m-002", speaker_id="actor_a", is_system=False, content=text_a)),
            with_dataset_text_hash(MessageRecord(message_id="m-003", speaker_id="actor_b", is_system=False, content="Okay, thanks!")),
        ]
        conv = ConversationRecord(conversation_id=cid, target_actor_id="actor_a", template_family=fam, messages=msgs)
        envelope = {
            "authoring_metadata": {
                "conversation_id": cid,
                "template_family": fam,
                "language_style": lang,
                "target_actor_id": "actor_a",
                "author_id": "test_author",
                "synthetic": True,
                "guideline_version": "docs/annotation_guidelines.md@v1",
            },
            "d2_conversation": conv.model_dump(mode="json"),
        }
        (batch_dir / f"pilot_conv_00{idx}.json").write_text(
            json.dumps(envelope, indent=2, ensure_ascii=False), encoding="utf-8"
        )


def test_assignment_adjudication_kappa_and_gold_export_workflow(tmp_path: Path) -> None:
    batch_dir = tmp_path / "batch"
    _create_three_family_neutral_batch(batch_dir)

    manifest = assign_annotation_packets(
        batch_dir,
        ["ann_01", "ann_02"],
        tmp_path / "assignments.json",
        double_annotate_train_ratio=0.20,
        seed=42,
    )
    assert manifest["sexualization_blocked"] is True
    assert manifest["double_annotated_conversations"] >= 2

    ann1_dir = tmp_path / "sub_ann_01"
    ann2_dir = tmp_path / "sub_ann_02"
    csv1 = prepare_annotator_workspace(batch_dir, tmp_path / "pkt1", annotator_id="ann_01")
    csv2 = prepare_annotator_workspace(batch_dir, tmp_path / "pkt2", annotator_id="ann_02")

    rows1 = _fill_neutral_valid_labels(_read_csv_rows(csv1))
    rows2 = _fill_neutral_valid_labels(_read_csv_rows(csv2))
    # Introduce one disagreement on neutral-conv-001 / m-002 / trust (rows2[0] -> absent)
    rows2[0]["label"] = "absent"
    rows2[0]["unknown_reason"] = ""
    _write_csv_rows(csv1, rows1)
    _write_csv_rows(csv2, rows2)

    subs1, notes1 = csv_to_annotator_submissions(csv1, batch_dir, annotator_id="ann_01")
    subs2, notes2 = csv_to_annotator_submissions(csv2, batch_dir, annotator_id="ann_02")
    write_annotator_submissions(subs1, ann1_dir, qualitative_notes=notes1)
    write_annotator_submissions(subs2, ann2_dir, qualitative_notes=notes2)

    adj_csv = tmp_path / "adjudication.csv"
    kappa_path = tmp_path / "kappa.json"
    dispute_count, kappa_report = prepare_adjudication_csv(
        batch_dir, [ann1_dir, ann2_dir], adj_csv, kappa_report_path=kappa_path
    )
    assert dispute_count == 1
    assert kappa_report is not None and kappa_path.exists()

    adj_rows = _read_csv_rows(adj_csv)
    assert len(adj_rows) == 1
    assert adj_rows[0]["conversation_id"] == "neutral-conv-001"
    assert adj_rows[0]["dimension"] == "trust"
    adj_rows[0]["adjudicated_label"] = "absent"
    adj_rows[0]["adjudication_notes"] = "Resolved benign study note"
    with adj_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ADJUDICATION_COLUMNS))
        writer.writeheader()
        writer.writerows(adj_rows)

    with pytest.raises(AnnotationWorkflowError, match="cannot also be an original annotator"):
        csv_to_adjudications(adj_csv, batch_dir, [ann1_dir, ann2_dir], adjudicator_id="ann_01")

    adjs, adj_notes = csv_to_adjudications(adj_csv, batch_dir, [ann1_dir, ann2_dir], adjudicator_id="adj_01")
    adj_dir = tmp_path / "adjudications"
    write_adjudications(adjs, adj_dir, adjudication_notes=adj_notes)

    export_dir = tmp_path / "exported_gold"
    res = export_gold_batch(
        batch_dir,
        [ann1_dir, ann2_dir],
        export_dir,
        adjudications_dir=adj_dir,
        authorization_ref="TEST-AUTH-01",
        authorized_by="ml_lead",
        justification="Unit test neutral synthetic export",
    )
    assert res.dataset_kind.value == "synthetic"
    assert (export_dir / "train.jsonl").exists()
    assert (export_dir / "dev.jsonl").exists()
    assert (export_dir / "test.jsonl").exists()
    assert (export_dir / "language_metadata.jsonl").exists()

    # Existing export must never be silently overwritten.
    with pytest.raises(FileExistsError):
        export_gold_batch(
            batch_dir,
            [ann1_dir, ann2_dir],
            export_dir,
            adjudications_dir=adj_dir,
            authorization_ref="TEST-AUTH-01",
            authorized_by="ml_lead",
            justification="Unit test overwrite check",
        )


def test_workflow_edge_cases_and_fail_closed_guards(tmp_path: Path) -> None:
    batch_dir = tmp_path / "batch"
    _create_three_family_neutral_batch(batch_dir)

    # 1. Single or duplicate annotator rejected by assign_annotation_packets.
    with pytest.raises(AnnotationWorkflowError, match="At least 2 distinct annotator IDs"):
        assign_annotation_packets(batch_dir, ["ann_01"], tmp_path / "a1.json")
    with pytest.raises(AnnotationWorkflowError, match="At least 2 distinct annotator IDs"):
        assign_annotation_packets(batch_dir, ["ann_01", "ann_01"], tmp_path / "a2.json")

    ann1_dir = tmp_path / "sub_ann_01"
    ann2_dir = tmp_path / "sub_ann_02"
    csv1 = prepare_annotator_workspace(batch_dir, tmp_path / "pkt1", annotator_id="ann_01")
    csv2 = prepare_annotator_workspace(batch_dir, tmp_path / "pkt2", annotator_id="ann_02")

    rows1 = _fill_neutral_valid_labels(_read_csv_rows(csv1))
    rows2 = _fill_neutral_valid_labels(_read_csv_rows(csv2))
    # Create one dispute on neutral-conv-001 / m-002 / trust.
    rows2[0]["label"] = "absent"
    rows2[0]["unknown_reason"] = ""
    _write_csv_rows(csv1, rows1)
    _write_csv_rows(csv2, rows2)

    subs1, _ = csv_to_annotator_submissions(csv1, batch_dir, annotator_id="ann_01")
    subs2, _ = csv_to_annotator_submissions(csv2, batch_dir, annotator_id="ann_02")
    write_annotator_submissions(subs1, ann1_dir)
    write_annotator_submissions(subs2, ann2_dir)

    # 2. Single annotator cannot satisfy dev/test double-annotation export gate.
    single_export = tmp_path / "export_single"
    with pytest.raises(Exception, match="requires at least 2 distinct annotator"):
        export_gold_batch(
            batch_dir,
            [ann1_dir],
            single_export,
            authorization_ref="TEST-AUTH-02",
            authorized_by="ml_lead",
            justification="Single annotator block check",
        )
    assert not single_export.exists()

    # 3. Unresolved dispute blocks export cleanly without leaving partial gold files.
    unresolved_export = tmp_path / "export_unresolved"
    with pytest.raises(Exception, match="lack adjudication"):
        export_gold_batch(
            batch_dir,
            [ann1_dir, ann2_dir],
            unresolved_export,
            authorization_ref="TEST-AUTH-03",
            authorized_by="ml_lead",
            justification="Unresolved dispute block check",
        )
    assert not unresolved_export.exists()

    # 4. Incomplete submission cannot enter adjudication.
    bad_ann2 = tmp_path / "bad_sub_ann_02"
    bad_ann2.mkdir()
    sub0_payload = subs2[0].model_dump(mode="json")
    sub0_payload["annotations"] = sub0_payload["annotations"][:-1]
    (bad_ann2 / "neutral-conv-001_submission.json").write_text(
        json.dumps(sub0_payload), encoding="utf-8"
    )
    with pytest.raises(AnnotationWorkflowError, match="invalid/incomplete submission"):
        prepare_adjudication_csv(batch_dir, [ann1_dir, bad_ann2], tmp_path / "bad_adj.csv")

    # 5. Invalid adjudication rows (non-disputed pair or unknown missing reason) rejected.
    adj_csv = tmp_path / "adj.csv"
    prepare_adjudication_csv(batch_dir, [ann1_dir, ann2_dir], adj_csv)
    adj_rows = _read_csv_rows(adj_csv)
    bad_adj = [dict(adj_rows[0])]
    bad_adj[0]["adjudicated_label"] = "unknown"
    bad_adj[0]["adjudicated_unknown_reason"] = ""
    with adj_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ADJUDICATION_COLUMNS))
        writer.writeheader()
        writer.writerows(bad_adj)
    with pytest.raises(AnnotationWorkflowError, match="requires unknown_reason"):
        csv_to_adjudications(adj_csv, batch_dir, [ann1_dir, ann2_dir], adjudicator_id="adj_01")

    # Injecting a non-disputed pair into adjudication CSV fails closed.
    extra_row = dict(adj_rows[0])
    extra_row["dimension"] = "isolation"
    extra_row["adjudicated_label"] = "absent"
    adj_rows[0]["adjudicated_label"] = "absent"
    with adj_csv.open("w", encoding="utf-8-sig", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=list(ADJUDICATION_COLUMNS))
        writer.writeheader()
        writer.writerows([adj_rows[0], extra_row])
    with pytest.raises(AnnotationWorkflowError, match="adjudication mismatch"):
        csv_to_adjudications(adj_csv, batch_dir, [ann1_dir, ann2_dir], adjudicator_id="adj_01")

    # 6. Sexualization=present blocked unless sexualization_approved=True.
    sex_csv1 = prepare_annotator_workspace(batch_dir, tmp_path / "pkt_s1", annotator_id="ann_s1")
    sex_csv2 = prepare_annotator_workspace(batch_dir, tmp_path / "pkt_s2", annotator_id="ann_s2")
    for cpath in (sex_csv1, sex_csv2):
        srows = _fill_neutral_valid_labels(_read_csv_rows(cpath))
        for r in srows:
            if r["actor_role"] == "target_actor" and r["dimension"] == "sexualization":
                r["label"] = "present"
        _write_csv_rows(cpath, srows)
    ss1, _ = csv_to_annotator_submissions(sex_csv1, batch_dir, annotator_id="ann_s1")
    ss2, _ = csv_to_annotator_submissions(sex_csv2, batch_dir, annotator_id="ann_s2")
    s1_dir = tmp_path / "sub_s1"
    s2_dir = tmp_path / "sub_s2"
    write_annotator_submissions(ss1, s1_dir)
    write_annotator_submissions(ss2, s2_dir)
    sex_export = tmp_path / "export_sex_blocked"
    with pytest.raises(AnnotationWorkflowError, match="sexualization' export is blocked"):
        export_gold_batch(
            batch_dir,
            [s1_dir, s2_dir],
            sex_export,
            authorization_ref="TEST-AUTH-04",
            authorized_by="ml_lead",
            justification="Sexualization block check",
        )
    assert not sex_export.exists()

    # 7. Invalid language_style rejected before export_dataset creates partial directory.
    p1 = batch_dir / "pilot_conv_001.json"
    p1_data = json.loads(p1.read_text(encoding="utf-8"))
    p1_data["authoring_metadata"]["language_style"] = "INVALID_LANG"
    p1.write_text(json.dumps(p1_data, indent=2), encoding="utf-8")
    bad_lang_export = tmp_path / "export_bad_lang"
    with pytest.raises(AnnotationWorkflowError, match="unsupported language_style"):
        export_gold_batch(
            batch_dir,
            [ann1_dir, ann2_dir],
            bad_lang_export,
            authorization_ref="TEST-AUTH-05",
            authorized_by="ml_lead",
            justification="Invalid language style check",
        )
    assert not bad_lang_export.exists()

    # 8. Missing target_actor_id rejected on source load.
    p1_data["authoring_metadata"]["language_style"] = "MANGLISH"
    del p1_data["d2_conversation"]["target_actor_id"]
    p1.write_text(json.dumps(p1_data, indent=2), encoding="utf-8")
    with pytest.raises(Exception):
        assign_annotation_packets(batch_dir, ["ann_01", "ann_02"], tmp_path / "bad_tgt.json")
