import hashlib
import os
import tempfile
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.core.config import settings
from app.core.database import get_session
from app.core.security import hash_password
from app.main import app
from app.models.database import (
    AuditLog,
    Case,
    EvidenceFile,
    FindingReview,
    Indicator,
    IndicatorMessage,
    JobStatus,
    Message,
    PriorityLevel,
    User,
    UserRole,
)
from app.services.extract.whatsapp import extract_whatsapp_file, parse_whatsapp_text
from app.worker import run_once

FIXTURES_DIR = Path(__file__).resolve().parent / "fixtures"


class WhatsAppParserTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(self.engine)
        self.temp_dir = tempfile.TemporaryDirectory()
        self.data_dir_patcher = patch.object(settings, "DATA_DIR", self.temp_dir.name)
        self.data_dir_patcher.start()

        def _override_session():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_session] = _override_session

        with Session(self.engine) as session:
            user = User(
                email="parser@example.org",
                password_hash=hash_password("parser-pass-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            session.add(user)
            session.commit()

        self.client = TestClient(app)
        login_resp = self.client.post(
            "/api/v1/auth/login",
            json={"email": "parser@example.org", "password": "parser-pass-123"},
        )
        self.assertEqual(login_resp.status_code, 200)
        self.headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

        case_resp = self.client.post(
            "/api/v1/cases/",
            json={"title": "WHATSAPP_CASE"},
            headers=self.headers,
        )
        self.assertEqual(case_resp.status_code, 201)
        self.case_id = case_resp.json()["id"]

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.data_dir_patcher.stop()
        self.temp_dir.cleanup()

    def test_parse_24h_ddmm_fixture(self) -> None:
        text = (FIXTURES_DIR / "whatsapp_24h_ddmm.txt").read_text(encoding="utf-8")
        records = parse_whatsapp_text(text, date_order="dd/mm", tz_name="Asia/Kolkata")
        self.assertEqual(len(records), 4)

        # 04/05/2026 in dd/mm -> May 4, 2026 14:30 IST = 09:00 UTC
        self.assertEqual(
            records[0]["timestamp"],
            datetime(2026, 5, 4, 9, 0, tzinfo=timezone.utc),
        )
        self.assertTrue(records[0]["raw_metadata"]["is_system"])
        self.assertIsNone(records[0]["sender"])

        self.assertEqual(records[1]["sender"], "Asha")
        self.assertFalse(records[1]["raw_metadata"]["is_system"])
        self.assertTrue(records[3]["is_media"])

    def test_parse_12h_mmdd_fixture(self) -> None:
        text = (FIXTURES_DIR / "whatsapp_12h_mmdd.txt").read_text(encoding="utf-8")
        records = parse_whatsapp_text(text, date_order="mm/dd", tz_name="Asia/Kolkata")
        self.assertEqual(len(records), 3)

        # 04/05/2026 in mm/dd -> April 5, 2026 12:05 am IST = April 4, 2026 18:35 UTC
        self.assertEqual(
            records[0]["timestamp"],
            datetime(2026, 4, 4, 18, 35, tzinfo=timezone.utc),
        )
        self.assertTrue(records[0]["raw_metadata"]["is_system"])

        # 2:45 pm IST = 14:45 IST = 09:15 UTC
        self.assertEqual(records[2]["sender"], "Kiran")
        self.assertEqual(
            records[2]["timestamp"],
            datetime(2026, 4, 5, 9, 15, tzinfo=timezone.utc),
        )

    def test_date_order_ambiguity_ddmm_vs_mmdd(self) -> None:
        sample = "04/05/2026, 10:00 - Sam: MSG_TRUST_01"
        ddmm = parse_whatsapp_text(sample, date_order="dd/mm", tz_name="UTC")[0]
        mmdd = parse_whatsapp_text(sample, date_order="mm/dd", tz_name="UTC")[0]

        self.assertEqual(ddmm["timestamp"], datetime(2026, 5, 4, 10, 0, tzinfo=timezone.utc))
        self.assertEqual(mmdd["timestamp"], datetime(2026, 4, 5, 10, 0, tzinfo=timezone.utc))
        self.assertNotEqual(ddmm["timestamp"], mmdd["timestamp"])

    def test_multiline_and_system_lines_metadata(self) -> None:
        text = (FIXTURES_DIR / "whatsapp_24h_ddmm.txt").read_text(encoding="utf-8")
        records = parse_whatsapp_text(text, date_order="dd/mm", tz_name="Asia/Kolkata")

        multiline = records[1]
        self.assertEqual(multiline["raw_metadata"]["line_start"], 2)
        self.assertEqual(multiline["raw_metadata"]["line_end"], 5)
        self.assertEqual(multiline["raw_metadata"]["ts_raw"], "04/05/2026, 14:31")
        self.assertEqual(multiline["raw_metadata"]["tz"], "Asia/Kolkata")
        self.assertIn("1. Algebra chapter 3", multiline["content"])
        self.assertIn("2. Physics worksheet", multiline["content"])

    def test_extract_worker_inserts_messages_for_txt(self) -> None:
        fixture_bytes = (FIXTURES_DIR / "whatsapp_24h_ddmm.txt").read_bytes()
        upload_resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("chat.txt", fixture_bytes, "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(upload_resp.status_code, 201)
        evidence_id = upload_resp.json()["evidence_id"]

        with Session(self.engine) as session:
            job = run_once(session)
            self.assertIsNotNone(job)
            self.assertEqual(job.status, JobStatus.DONE)

            evidence = session.get(EvidenceFile, evidence_id)
            self.assertEqual(evidence.processing_status, "completed")

            msgs = session.exec(
                select(Message).where(Message.evidence_file_id == evidence_id)
            ).all()
            self.assertEqual(len(msgs), 4)
            self.assertTrue(all(m.source == "whatsapp" for m in msgs))
            self.assertEqual(msgs[1].sender, "Asha")
            self.assertEqual(msgs[0].raw_metadata["is_system"], True)


class WhatsAppSnapshotTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(self.engine)
        self.temp_dir = tempfile.TemporaryDirectory()

    def tearDown(self) -> None:
        self.temp_dir.cleanup()
        self.engine.dispose()

    def test_reviewed_and_pending_snapshots_write_once_audit_and_multiple_findings(self) -> None:
        chat_path = Path(self.temp_dir.name) / "chat.txt"
        chat_path.write_text(
            "04/05/2026, 10:00 - Alice: Hey keep this secret\n"
            "04/05/2026, 10:01 - Bob: Okay nobody will know\n",
            encoding="utf-8",
        )
        sha_hex = "a" * 64

        with Session(self.engine) as session:
            reviewer = User(
                email="reviewer@example.org",
                password_hash=hash_password("review-pass-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            case = Case(case_number="KAAVAL-2026-801", title="SNAP_CASE")
            session.add_all([reviewer, case])
            session.flush()

            ev = EvidenceFile(
                case_id=case.id,
                original_filename="secret_chat.txt",
                stored_path=str(chat_path),
                file_type="txt",
                source_label="device_dump_1",
                sha256_hash=sha_hex,
            )
            session.add(ev)
            session.flush()

            msgs = extract_whatsapp_file(
                session,
                case_id=case.id,
                evidence_file_id=ev.id,
                file_path=chat_path,
            )
            # Inject an unallowlisted raw_metadata key to verify allowlist sanitization
            msgs[0].raw_metadata = {
                **(msgs[0].raw_metadata or {}),
                "disallowed_internal_key": "/secret/path",
                "line_end": True,  # invalid bool must be stripped
            }
            session.add(msgs[0])
            session.flush()

            m1_id, m2_id = msgs[0].id, msgs[1].id
            m1_content = msgs[0].content
            m2_content = msgs[1].content

            # Two reviewed findings (accepted + rejected) and one pending finding
            ind_accepted = Indicator(
                case_id=case.id,
                evidence_file_id=ev.id,
                indicator_type="secrecy_request",
                description="Reviewed accepted finding",
                detection_strength=0.75,
                strength_band="strong",
                evidence_completeness=0.9,
                priority=PriorityLevel.HIGH,
                dedup_key="dk-accepted",
                review_status="accepted",
                reviewed_by=reviewer.id,
                reviewed_at=datetime.now(timezone.utc),
                evidence_message_ids=[m1_id, m2_id],
            )
            ind_rejected = Indicator(
                case_id=case.id,
                evidence_file_id=ev.id,
                indicator_type="emotional_manipulation",
                description="Reviewed rejected finding",
                detection_strength=0.4,
                strength_band="moderate",
                evidence_completeness=0.6,
                priority=PriorityLevel.LOW,
                dedup_key="dk-rejected",
                review_status="rejected",
                reviewed_by=reviewer.id,
                reviewed_at=datetime.now(timezone.utc),
                evidence_message_ids=[m2_id],
            )
            ind_pending = Indicator(
                case_id=case.id,
                evidence_file_id=ev.id,
                indicator_type="platform_migration",
                description="Unreviewed pending finding",
                detection_strength=0.5,
                strength_band="moderate",
                evidence_completeness=0.5,
                priority=PriorityLevel.LOW,
                dedup_key="dk-pending",
                review_status="pending",
                evidence_message_ids=[m1_id],
            )
            session.add_all([ind_accepted, ind_rejected, ind_pending])
            session.flush()

            session.add_all(
                [
                    IndicatorMessage(
                        case_id=case.id,
                        indicator_id=ind_accepted.id,
                        message_id=m1_id,
                        role="primary",
                    ),
                    IndicatorMessage(
                        case_id=case.id,
                        indicator_id=ind_accepted.id,
                        message_id=m2_id,
                        role="context",
                    ),
                    IndicatorMessage(
                        case_id=case.id,
                        indicator_id=ind_rejected.id,
                        message_id=m2_id,
                        role="primary",
                    ),
                    IndicatorMessage(
                        case_id=case.id,
                        indicator_id=ind_pending.id,
                        message_id=m1_id,
                        role="primary",
                    ),
                ]
            )
            session.add(
                FindingReview(
                    case_id=case.id,
                    indicator_id=ind_accepted.id,
                    reviewer_id=reviewer.id,
                    previous_status="pending",
                    new_status="accepted",
                    previous_priority=PriorityLevel.LOW,
                    new_priority=PriorityLevel.HIGH,
                    notes="Confirmed valid finding",
                )
            )
            session.commit()

            # Re-extract with modified file content (deletes old m1/m2 and replaces with m3)
            chat_path.write_text(
                "04/05/2026, 11:00 - Alice: Completely new text\n",
                encoding="utf-8",
            )
            new_msgs = extract_whatsapp_file(
                session,
                case_id=case.id,
                evidence_file_id=ev.id,
                file_path=chat_path,
            )
            session.commit()

            self.assertEqual(len(new_msgs), 1)
            # Live old messages and old IndicatorMessage links are removed
            self.assertIsNone(session.get(Message, m1_id))
            self.assertIsNone(session.get(Message, m2_id))
            self.assertEqual(
                session.exec(
                    select(IndicatorMessage).where(
                        IndicatorMessage.indicator_id.in_(
                            [ind_accepted.id, ind_rejected.id, ind_pending.id]
                        )
                    )
                ).all(),
                [],
            )

            # Accepted and rejected findings both received immutable snapshots + stale flags
            session.refresh(ind_accepted)
            session.refresh(ind_rejected)
            session.refresh(ind_pending)

            self.assertTrue(ind_accepted.evidence_stale)
            self.assertIsNotNone(ind_accepted.evidence_stale_at)
            self.assertEqual(ind_accepted.evidence_message_ids, [m1_id, m2_id])
            snap_acc = ind_accepted.evidence_snapshot
            self.assertIsNotNone(snap_acc)
            self.assertEqual(snap_acc["evidence_file"]["sha256_hash"], sha_hex)
            self.assertEqual(snap_acc["evidence_file"]["original_filename"], "secret_chat.txt")
            self.assertEqual(snap_acc["message_ids"], [m1_id, m2_id])
            self.assertEqual(len(snap_acc["messages"]), 2)

            msg0_snap = snap_acc["messages"][0]
            self.assertEqual(msg0_snap["message_id"], m1_id)
            self.assertEqual(msg0_snap["role"], "primary")
            self.assertEqual(msg0_snap["content"], m1_content)
            self.assertEqual(
                msg0_snap["content_sha256"],
                hashlib.sha256(m1_content.encode("utf-8")).hexdigest(),
            )
            self.assertEqual(msg0_snap["source"], "whatsapp")
            self.assertEqual(msg0_snap["sender"], "Alice")
            self.assertEqual(msg0_snap["timestamp"], "2026-05-04T04:30:00+00:00")
            self.assertEqual(
                msg0_snap["raw_metadata"],
                {
                    "line_start": 1,
                    "ts_raw": "04/05/2026, 10:00",
                    "tz": "Asia/Kolkata",
                    "is_system": False,
                },
            )
            self.assertNotIn("disallowed_internal_key", str(snap_acc))

            msg1_snap = snap_acc["messages"][1]
            self.assertEqual(msg1_snap["message_id"], m2_id)
            self.assertEqual(msg1_snap["role"], "context")
            self.assertEqual(msg1_snap["content"], m2_content)

            # Second reviewed finding also preserved
            self.assertTrue(ind_rejected.evidence_stale)
            self.assertIsNotNone(ind_rejected.evidence_snapshot)
            self.assertEqual(ind_rejected.evidence_snapshot["message_ids"], [m2_id])

            # Pending finding did NOT receive snapshot or stale flag
            self.assertFalse(ind_pending.evidence_stale)
            self.assertIsNone(ind_pending.evidence_stale_at)
            self.assertIsNone(ind_pending.evidence_snapshot)

            # AuditLog entries: exactly 1 per newly stale reviewed finding, actor_id=None
            audits = session.exec(
                select(AuditLog).where(
                    AuditLog.case_id == case.id,
                    AuditLog.action == "FINDING_EVIDENCE_STALE",
                )
            ).all()
            self.assertEqual(len(audits), 2)
            by_target = {a.target_id: a for a in audits}
            self.assertEqual(set(by_target.keys()), {ind_accepted.id, ind_rejected.id})
            self.assertIsNone(by_target[ind_accepted.id].actor_id)
            self.assertEqual(by_target[ind_accepted.id].target_type, "indicator")
            self.assertEqual(by_target[ind_accepted.id].details["evidence_file_id"], ev.id)
            self.assertEqual(by_target[ind_accepted.id].details["snapshot_message_count"], 2)

            # Review history remains intact
            self.assertEqual(
                len(
                    session.exec(
                        select(FindingReview).where(
                            FindingReview.indicator_id == ind_accepted.id
                        )
                    ).all()
                ),
                1,
            )

            # Repeated re-extraction (even if a new link is attached): snapshot is write-once & no duplicate audits
            original_captured_at = ind_accepted.evidence_snapshot["captured_at"]
            original_stale_at = ind_accepted.evidence_stale_at
            session.add(
                IndicatorMessage(
                    case_id=case.id,
                    indicator_id=ind_accepted.id,
                    message_id=new_msgs[0].id,
                    role="primary",
                )
            )
            session.commit()

            chat_path.write_text(
                "04/05/2026, 12:00 - Alice: Third revision\n", encoding="utf-8"
            )
            extract_whatsapp_file(
                session,
                case_id=case.id,
                evidence_file_id=ev.id,
                file_path=chat_path,
            )
            session.commit()

            session.refresh(ind_accepted)
            self.assertEqual(ind_accepted.evidence_snapshot["captured_at"], original_captured_at)
            self.assertEqual(ind_accepted.evidence_snapshot["message_ids"], [m1_id, m2_id])
            self.assertEqual(ind_accepted.evidence_stale_at, original_stale_at)
            audits_after = session.exec(
                select(AuditLog).where(
                    AuditLog.case_id == case.id,
                    AuditLog.action == "FINDING_EVIDENCE_STALE",
                )
            ).all()
            self.assertEqual(len(audits_after), 2)

    def test_rollback_restores_messages_and_leaves_no_partial_snapshot_or_audit(self) -> None:
        chat_path = Path(self.temp_dir.name) / "rollback.txt"
        chat_path.write_text("04/05/2026, 10:00 - Alice: Initial msg\n", encoding="utf-8")

        with Session(self.engine) as session:
            case = Case(case_number="KAAVAL-2026-802", title="RB_CASE")
            session.add(case)
            session.flush()
            ev = EvidenceFile(
                case_id=case.id,
                original_filename="rb.txt",
                stored_path=str(chat_path),
                file_type="txt",
                sha256_hash="b" * 64,
            )
            session.add(ev)
            session.flush()

            orig_msgs = extract_whatsapp_file(
                session, case_id=case.id, evidence_file_id=ev.id, file_path=chat_path
            )
            orig_id = orig_msgs[0].id

            ind = Indicator(
                case_id=case.id,
                evidence_file_id=ev.id,
                indicator_type="secrecy_request",
                detection_strength=0.7,
                dedup_key="dk-rb",
                review_status="accepted",
                evidence_message_ids=[orig_id],
            )
            session.add(ind)
            session.flush()
            session.add(
                IndicatorMessage(
                    case_id=case.id,
                    indicator_id=ind.id,
                    message_id=orig_id,
                    role="primary",
                )
            )
            session.commit()

            chat_path.write_text("04/05/2026, 10:05 - Alice: New text\n", encoding="utf-8")
            with patch(
                "app.services.extract.whatsapp.Session.flush",
                side_effect=RuntimeError("simulated extraction flush failure"),
            ):
                with self.assertRaises(RuntimeError):
                    extract_whatsapp_file(
                        session,
                        case_id=case.id,
                        evidence_file_id=ev.id,
                        file_path=chat_path,
                    )
            session.rollback()

            # Original message, link, non-stale indicator, and zero stale audits preserved
            restored_msg = session.get(Message, orig_id)
            self.assertIsNotNone(restored_msg)
            self.assertEqual(restored_msg.content, "Initial msg")
            restored_ind = session.get(Indicator, ind.id)
            self.assertFalse(restored_ind.evidence_stale)
            self.assertIsNone(restored_ind.evidence_stale_at)
            self.assertIsNone(restored_ind.evidence_snapshot)
            self.assertEqual(
                len(
                    session.exec(
                        select(IndicatorMessage).where(IndicatorMessage.indicator_id == ind.id)
                    ).all()
                ),
                1,
            )
            self.assertEqual(
                session.exec(
                    select(AuditLog).where(AuditLog.action == "FINDING_EVIDENCE_STALE")
                ).all(),
                [],
            )

    def test_missing_malformed_legacy_and_cross_case_exclusion(self) -> None:
        chat_path = Path(self.temp_dir.name) / "legacy_cross.txt"
        chat_path.write_text("04/05/2026, 10:00 - Alice: Valid Case A msg\n", encoding="utf-8")

        with Session(self.engine) as session:
            case_a = Case(case_number="KAAVAL-2026-803", title="CASE_A")
            case_b = Case(case_number="KAAVAL-2026-804", title="CASE_B")
            session.add_all([case_a, case_b])
            session.flush()

            ev_a = EvidenceFile(
                case_id=case_a.id,
                original_filename="a.txt",
                stored_path=str(chat_path),
                file_type="txt",
                sha256_hash="c" * 64,
            )
            ev_b = EvidenceFile(
                case_id=case_b.id,
                original_filename="b_secret.txt",
                stored_path="/tmp/b_secret.txt",
                file_type="txt",
                sha256_hash="d" * 64,
            )
            session.add_all([ev_a, ev_b])
            session.flush()

            msgs_a = extract_whatsapp_file(
                session, case_id=case_a.id, evidence_file_id=ev_a.id, file_path=chat_path
            )
            msg_a_id = msgs_a[0].id

            msg_b = Message(
                case_id=case_b.id,
                evidence_file_id=ev_b.id,
                source="whatsapp",
                sender="CrossCaseSender",
                content="CONFIDENTIAL CASE B TEXT",
            )
            msg_b2 = Message(
                case_id=case_b.id,
                evidence_file_id=ev_b.id,
                source="whatsapp",
                sender="CrossCaseSender2",
                content="CONFIDENTIAL CASE B TEXT 2",
            )
            session.add_all([msg_b, msg_b2])
            session.flush()
            msg_b_id = msg_b.id
            msg_b2_id = msg_b2.id

            # Legacy reviewed indicator with NO IndicatorMessage rows + mixed valid/malformed/cross-case JSON
            ind_legacy = Indicator(
                case_id=case_a.id,
                evidence_file_id=ev_a.id,
                indicator_type="threats_coercion",
                detection_strength=0.6,
                dedup_key="dk-legacy-mix",
                review_status="needs_review",
                evidence_message_ids=[msg_a_id, msg_b_id, "missing-id", 123, None, ""],  # type: ignore[list-item]
            )
            # Reviewed indicator with direct-ORM cross-case IndicatorMessage poisoning
            ind_cross = Indicator(
                case_id=case_a.id,
                evidence_file_id=ev_a.id,
                indicator_type="isolation_attempt",
                detection_strength=0.6,
                dedup_key="dk-cross-orm",
                review_status="accepted",
                evidence_message_ids=[msg_a_id, msg_b_id],
            )
            # Reviewed Case B indicator referencing Case B message must remain untouched
            ind_case_b = Indicator(
                case_id=case_b.id,
                evidence_file_id=ev_b.id,
                indicator_type="secrecy_request",
                detection_strength=0.8,
                dedup_key="dk-case-b",
                review_status="accepted",
                evidence_message_ids=[msg_b_id],
            )
            session.add_all([ind_legacy, ind_cross, ind_case_b])
            session.flush()

            session.add_all(
                [
                    IndicatorMessage(
                        case_id=case_a.id,
                        indicator_id=ind_cross.id,
                        message_id=msg_a_id,
                        role="primary",
                    ),
                    # Deliberate direct-ORM cross-case poisoning (both case_a and case_b labels)
                    IndicatorMessage(
                        case_id=case_a.id,
                        indicator_id=ind_cross.id,
                        message_id=msg_b_id,
                        role="primary",
                    ),
                    IndicatorMessage(
                        case_id=case_b.id,
                        indicator_id=ind_cross.id,
                        message_id=msg_b2_id,
                        role="primary",
                    ),
                    IndicatorMessage(
                        case_id=case_b.id,
                        indicator_id=ind_case_b.id,
                        message_id=msg_b_id,
                        role="primary",
                    ),
                ]
            )
            session.commit()

            chat_path.write_text("04/05/2026, 10:30 - Alice: Updated\n", encoding="utf-8")
            extract_whatsapp_file(
                session, case_id=case_a.id, evidence_file_id=ev_a.id, file_path=chat_path
            )
            session.commit()

            session.refresh(ind_legacy)
            session.refresh(ind_cross)
            session.refresh(ind_case_b)

            # Cross-case content never leaks into either Case A snapshot
            for ind in (ind_legacy, ind_cross):
                self.assertTrue(ind.evidence_stale)
                snap = ind.evidence_snapshot
                self.assertIsNotNone(snap)
                self.assertEqual(snap["message_ids"], [msg_a_id])
                self.assertNotIn("CONFIDENTIAL CASE B TEXT", str(snap))
                self.assertNotIn("b_secret.txt", str(snap))
                self.assertNotIn(msg_b_id, snap["message_ids"])

            # Case B indicator untouched
            self.assertFalse(ind_case_b.evidence_stale)
            self.assertIsNone(ind_case_b.evidence_snapshot)

            # Missing EvidenceFile & non-list legacy evidence_message_ids handled safely
            ind_missing_ev = Indicator(
                case_id=case_a.id,
                evidence_file_id="missing-ev-id",
                indicator_type="platform_migration",
                detection_strength=0.5,
                dedup_key="dk-missing-ev",
                review_status="accepted",
                evidence_message_ids={"bad": "legacy_dict"},  # type: ignore[arg-type]
            )
            missing_msg = Message(
                case_id=case_a.id,
                evidence_file_id="missing-ev-id",
                source="whatsapp",
                content="orphan ev message",
            )
            session.add_all([ind_missing_ev, missing_msg])
            session.flush()
            session.add(
                IndicatorMessage(
                    case_id=case_a.id,
                    indicator_id=ind_missing_ev.id,
                    message_id=missing_msg.id,
                    role="primary",
                )
            )
            session.commit()

            chat_path.write_text("04/05/2026, 11:00 - Alice: Final\n", encoding="utf-8")
            extract_whatsapp_file(
                session,
                case_id=case_a.id,
                evidence_file_id="missing-ev-id",
                file_path=chat_path,
            )
            session.commit()
            session.refresh(ind_missing_ev)
            self.assertTrue(ind_missing_ev.evidence_stale)
            self.assertTrue(ind_missing_ev.evidence_snapshot["evidence_file"]["missing"])
            self.assertEqual(ind_missing_ev.evidence_snapshot["message_ids"], [missing_msg.id])

    def test_multi_evidence_isolation_legacy_compat_and_per_evidence_audits(self) -> None:
        ev1_path = Path(self.temp_dir.name) / "ev1.txt"
        ev2_path = Path(self.temp_dir.name) / "ev2.txt"
        ev1_path.write_text("04/05/2026, 10:00 - Alice: EV1 secret payload\n", encoding="utf-8")
        ev2_path.write_text("04/05/2026, 11:00 - Alice: EV2 secret payload\n", encoding="utf-8")

        with Session(self.engine) as session:
            case = Case(case_number="KAAVAL-2026-805", title="MULTI_EV_ISO")
            session.add(case)
            session.flush()

            ev1 = EvidenceFile(
                case_id=case.id,
                original_filename="ev1.txt",
                stored_path=str(ev1_path),
                file_type="txt",
                sha256_hash="1" * 64,
            )
            ev2 = EvidenceFile(
                case_id=case.id,
                original_filename="ev2.txt",
                stored_path=str(ev2_path),
                file_type="txt",
                sha256_hash="2" * 64,
            )
            session.add_all([ev1, ev2])
            session.flush()

            m1 = extract_whatsapp_file(
                session, case_id=case.id, evidence_file_id=ev1.id, file_path=ev1_path
            )[0]
            m2 = extract_whatsapp_file(
                session, case_id=case.id, evidence_file_id=ev2.id, file_path=ev2_path
            )[0]
            m1_id, m2_id = m1.id, m2.id

            # 1. Normalized multi-evidence reviewed indicator (ev1 primary + ev2 context)
            ind_norm = Indicator(
                case_id=case.id,
                evidence_file_id=ev1.id,
                indicator_type="secrecy_request",
                detection_strength=0.8,
                dedup_key="dk-multi-norm",
                review_status="accepted",
                evidence_message_ids=[m1_id, m2_id],
            )
            # 2. Legacy-only reviewed indicator with evidence_message_ids spanning ev1 + ev2
            ind_legacy = Indicator(
                case_id=case.id,
                evidence_file_id=ev1.id,
                indicator_type="platform_migration",
                detection_strength=0.7,
                dedup_key="dk-multi-legacy",
                review_status="accepted",
                evidence_message_ids=[m1_id, m2_id],
            )
            # 3. Indicator carrying pre-existing legacy single-evidence snapshot (no by_evidence)
            ev1_prev_snap = {
                "captured_at": "2026-05-01T00:00:00+00:00",
                "reason": "whatsapp_reextracted",
                "evidence_file_id": ev1.id,
                "evidence_file": {"evidence_id": ev1.id, "sha256_hash": "1" * 64},
                "message_ids": ["old-ev1-msg"],
                "messages": [{"message_id": "old-ev1-msg", "content": "Legacy frozen ev1"}],
            }
            ind_compat = Indicator(
                case_id=case.id,
                evidence_file_id=ev1.id,
                indicator_type="isolation_attempt",
                detection_strength=0.6,
                dedup_key="dk-legacy-snap-compat",
                review_status="accepted",
                evidence_stale=True,
                evidence_snapshot=ev1_prev_snap,
                evidence_message_ids=["old-ev1-msg", m2_id],
            )
            session.add_all([ind_norm, ind_legacy, ind_compat])
            session.flush()

            session.add_all(
                [
                    IndicatorMessage(
                        case_id=case.id,
                        indicator_id=ind_norm.id,
                        message_id=m1_id,
                        role="primary",
                    ),
                    IndicatorMessage(
                        case_id=case.id,
                        indicator_id=ind_norm.id,
                        message_id=m2_id,
                        role="context",
                    ),
                    IndicatorMessage(
                        case_id=case.id,
                        indicator_id=ind_compat.id,
                        message_id=m2_id,
                        role="primary",
                    ),
                ]
            )
            session.commit()

            # Re-extract ev1 ONLY: snapshots strictly ev1 messages; ev2 excluded from ev1 snapshot
            ev1_path.write_text("04/05/2026, 10:05 - Alice: EV1 updated\n", encoding="utf-8")
            m1_new = extract_whatsapp_file(
                session, case_id=case.id, evidence_file_id=ev1.id, file_path=ev1_path
            )[0]
            session.commit()

            session.refresh(ind_norm)
            session.refresh(ind_legacy)
            session.refresh(ind_compat)

            for ind in (ind_norm, ind_legacy):
                snap = ind.evidence_snapshot
                self.assertEqual(snap["evidence_file_id"], ev1.id)
                self.assertEqual(snap["message_ids"], [m1_id])
                self.assertNotIn("EV2 secret payload", str(snap))
                self.assertNotIn(m2_id, snap["message_ids"])
                self.assertEqual(list(snap["by_evidence"].keys()), [ev1.id])
                self.assertEqual(snap["by_evidence"][ev1.id]["message_ids"], [m1_id])
                self.assertEqual(snap["by_evidence"][ev1.id]["evidence_file"]["sha256_hash"], "1" * 64)

            # Backward-compatible legacy snapshot for ev1 was NOT overwritten on ev1 activity
            self.assertEqual(ind_compat.evidence_snapshot, ev1_prev_snap)

            # Repeat ev1 re-extraction (even if m1_new temporarily linked): ev1 snapshot & audit not overwritten/duplicated
            session.add(
                IndicatorMessage(
                    case_id=case.id,
                    indicator_id=ind_norm.id,
                    message_id=m1_new.id,
                    role="primary",
                )
            )
            session.commit()
            ev1_captured_at = ind_norm.evidence_snapshot["by_evidence"][ev1.id]["captured_at"]
            ev1_path.write_text("04/05/2026, 10:06 - Alice: EV1 third\n", encoding="utf-8")
            extract_whatsapp_file(
                session, case_id=case.id, evidence_file_id=ev1.id, file_path=ev1_path
            )
            session.commit()
            session.refresh(ind_norm)
            self.assertEqual(
                ind_norm.evidence_snapshot["by_evidence"][ev1.id]["captured_at"],
                ev1_captured_at,
            )
            self.assertEqual(
                ind_norm.evidence_snapshot["by_evidence"][ev1.id]["message_ids"],
                [m1_id],
            )

            # Now re-extract ev2: ev2 preserves its own snapshot & gets its own stale audit WITHOUT altering ev1
            ev2_path.write_text("04/05/2026, 11:05 - Alice: EV2 updated\n", encoding="utf-8")
            extract_whatsapp_file(
                session, case_id=case.id, evidence_file_id=ev2.id, file_path=ev2_path
            )
            session.commit()

            session.refresh(ind_norm)
            session.refresh(ind_legacy)
            session.refresh(ind_compat)

            for ind, expected_role in ((ind_norm, "context"), (ind_legacy, "primary")):
                snap = ind.evidence_snapshot
                # Top-level + ev1 entry remained completely untouched
                self.assertEqual(snap["evidence_file_id"], ev1.id)
                self.assertEqual(snap["message_ids"], [m1_id])
                self.assertEqual(snap["by_evidence"][ev1.id]["captured_at"], ev1_captured_at)
                self.assertEqual(snap["by_evidence"][ev1.id]["message_ids"], [m1_id])
                # ev2 snapshot added independently
                self.assertIn(ev2.id, snap["by_evidence"])
                ev2_entry = snap["by_evidence"][ev2.id]
                self.assertEqual(ev2_entry["evidence_file"]["sha256_hash"], "2" * 64)
                self.assertEqual(ev2_entry["message_ids"], [m2_id])
                self.assertEqual(ev2_entry["messages"][0]["role"], expected_role)
                self.assertEqual(ev2_entry["messages"][0]["content"], "EV2 secret payload")

            # Legacy-format ind_compat also kept ev1 intact while freezing ev2 under by_evidence
            compat_snap = ind_compat.evidence_snapshot
            self.assertEqual(compat_snap["message_ids"], ["old-ev1-msg"])
            self.assertEqual(compat_snap["by_evidence"][ev1.id]["message_ids"], ["old-ev1-msg"])
            self.assertEqual(compat_snap["by_evidence"][ev2.id]["message_ids"], [m2_id])

            # Audit entries: ind_norm and ind_legacy each have exactly 1 audit for ev1 and 1 audit for ev2
            for ind in (ind_norm, ind_legacy):
                audits = session.exec(
                    select(AuditLog).where(
                        AuditLog.case_id == case.id,
                        AuditLog.action == "FINDING_EVIDENCE_STALE",
                        AuditLog.target_type == "indicator",
                        AuditLog.target_id == ind.id,
                    )
                ).all()
                ev_ids_audited = sorted(a.details["evidence_file_id"] for a in audits)
                self.assertEqual(ev_ids_audited, sorted([ev1.id, ev2.id]))

            # Repeating ev2 re-extraction after re-linking does not overwrite ev2 snapshot or add duplicate audit
            ev2_new = session.exec(
                select(Message).where(Message.evidence_file_id == ev2.id)
            ).one()
            session.add(
                IndicatorMessage(
                    case_id=case.id,
                    indicator_id=ind_norm.id,
                    message_id=ev2_new.id,
                    role="primary",
                )
            )
            session.commit()
            ev2_captured_at = ind_norm.evidence_snapshot["by_evidence"][ev2.id]["captured_at"]
            ev2_path.write_text("04/05/2026, 11:06 - Alice: EV2 third\n", encoding="utf-8")
            extract_whatsapp_file(
                session, case_id=case.id, evidence_file_id=ev2.id, file_path=ev2_path
            )
            session.commit()
            session.refresh(ind_norm)
            self.assertEqual(
                ind_norm.evidence_snapshot["by_evidence"][ev2.id]["captured_at"],
                ev2_captured_at,
            )
            self.assertEqual(
                len(
                    session.exec(
                        select(AuditLog).where(
                            AuditLog.case_id == case.id,
                            AuditLog.action == "FINDING_EVIDENCE_STALE",
                            AuditLog.target_id == ind_norm.id,
                        )
                    ).all()
                ),
                2,
            )


if __name__ == "__main__":
    unittest.main()
