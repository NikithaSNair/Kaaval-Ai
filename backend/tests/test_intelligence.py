import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.core.security import hash_password
from app.models.database import (
    Artifact,
    AuditLog,
    Case,
    Entity,
    EvidenceFile,
    FindingReview,
    Indicator,
    IndicatorMessage,
    JobStatus,
    JobType,
    Message,
    PriorityLevel,
    TimelineEvent,
    User,
    UserRole,
)
from app.services.extract.whatsapp import extract_whatsapp_file
from app.services.intelligence import (
    APPROVED_INDICATORS,
    DETECTOR_TYPE,
    MODEL_VERSION,
    analyze_case_intelligence,
)
from app.services.jobs import enqueue
from app.worker import run_once


class IntelligenceEngineTests(unittest.TestCase):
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

    def _seed_case_with_txt_messages(
        self,
        session: Session,
        *,
        case_number: str,
        filename: str,
        sha_char: str,
        rows: list[tuple[str, str, int]],
        window_n: int = 10,
        window_step: int = 5,
    ) -> tuple[Case, EvidenceFile, list[Message]]:
        case = Case(
            case_number=case_number,
            title=f"CASE_{case_number}",
            settings={
                "dateOrder": "dd/mm",
                "ocrLangs": "eng",
                "audioMaxSec": 300,
                "windowN": window_n,
                "windowStep": window_step,
            },
        )
        session.add(case)
        session.flush()
        ev = EvidenceFile(
            case_id=case.id,
            original_filename=filename,
            stored_path=str(Path(self.temp_dir.name) / filename),
            file_type="txt",
            sha256_hash=sha_char * 64,
        )
        session.add(ev)
        session.flush()
        base_ts = datetime(2026, 5, 10, 9, 0, tzinfo=timezone.utc)
        msgs = []
        for idx, (sender, content, mins) in enumerate(rows):
            m = Message(
                case_id=case.id,
                evidence_file_id=ev.id,
                source="whatsapp",
                sender=sender,
                timestamp=base_ts + timedelta(minutes=mins),
                content=content,
                raw_metadata={"line_start": idx + 1, "line_end": idx + 1, "is_system": False},
            )
            session.add(m)
            msgs.append(m)
        session.flush()
        return case, ev, msgs

    def test_all_seven_categories_english_and_manglish_plus_priority_calibration(self) -> None:
        with Session(self.engine) as session:
            case, ev, msgs = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-901",
                filename="all_seven.txt",
                sha_char="1",
                rows=[
                    ("Contact", "Let's shift to telegramil vaa, private aayi chat cheyyam", 0),
                    ("Peer", "Why shift away from here?", 1),
                    ("Contact", "Amma ariyanda, delete this chat after reading", 2),
                    ("Contact", "Only I truly understand you, enikku nee mathrame ullu", 3),
                    ("Contact", "Your parents don't care about you, vettukarude koode nikkaruth", 4),
                    ("Contact", "Send a private photo ayakk right now while nobody is home", 5),
                    ("Peer", "No I don't want to share", 6),
                    ("Contact", "I took screenshots of everything, I will leak your pics to your dad", 7),
                    ("Contact", "Send me your live location, veedu evideya?", 8),
                ],
            )
            session.commit()

            stats = analyze_case_intelligence(session, case.id)
            self.assertEqual(stats["evidence_units"], 1)
            self.assertEqual(stats["findings_total"], 7)

            indicators = session.exec(
                select(Indicator).where(Indicator.case_id == case.id)
            ).all()
            found_types = {ind.indicator_type for ind in indicators}
            self.assertEqual(found_types, set(APPROVED_INDICATORS))

            by_type = {ind.indicator_type: ind for ind in indicators}
            for ind in indicators:
                self.assertEqual(ind.detector_type, DETECTOR_TYPE)
                self.assertEqual(ind.model_version, MODEL_VERSION)
                self.assertGreater(ind.detection_strength, 0.0)
                self.assertLessEqual(ind.detection_strength, 0.95)
                self.assertIn(ind.strength_band, {"low", "moderate", "strong"})
                self.assertEqual(ind.evidence_completeness, 1.0)
                self.assertEqual(ind.evidence_file_id, ev.id)
                self.assertEqual(
                    ind.detector_meta["rubric"]["type"],
                    "uncalibrated_rule_heuristic",
                )
                self.assertTrue(len(ind.detector_meta["rule_ids"]) >= 1)

            # Conservative CRITICAL: only corroborated threats_coercion / intimate_photo_request
            self.assertEqual(by_type["threats_coercion"].priority, PriorityLevel.CRITICAL)
            self.assertEqual(by_type["intimate_photo_request"].priority, PriorityLevel.CRITICAL)
            self.assertEqual(by_type["secrecy_request"].priority, PriorityLevel.HIGH)
            self.assertIn("ml-Latn", by_type["secrecy_request"].detector_meta["languages"])

            # Verify primary/context roles on IndicatorMessage
            threats_ind = by_type["threats_coercion"]
            im_rows = session.exec(
                select(IndicatorMessage).where(
                    IndicatorMessage.indicator_id == threats_ind.id
                )
            ).all()
            roles = {row.message_id: row.role for row in im_rows}
            self.assertEqual(roles[msgs[7].id], "primary")
            self.assertEqual(roles[msgs[6].id], "context")
            self.assertEqual(roles[msgs[8].id], "context")

            # Verify TimelineEvents created cleanly
            tl_events = session.exec(
                select(TimelineEvent).where(TimelineEvent.case_id == case.id)
            ).all()
            self.assertEqual(len(tl_events), 7)

    def test_hard_negatives_quoted_suppression_and_single_category_never_critical(self) -> None:
        with Session(self.engine) as session:
            case_neg, _ev_neg, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-902",
                filename="benign_hard_neg.txt",
                sha_char="2",
                rows=[
                    ("Classmate", "Please send me a pic of the algebra homework worksheet", 0),
                    ("Student", "Sure, also let's join our class group on Telegram for syllabus PDF", 1),
                    ("Sister", "Don't tell mom about the surprise birthday party cake!", 2),
                    ("Friend", "Send live location, my Uber pickup is at the main gate", 3),
                    ("Gamer", "Stop camping in BGMI lobby or I'll report you to admin", 4),
                    ("Reader", '> "don\'t tell anyone keep this secret"', 5),
                    ("Student", 'Teacher warned "never tell strangers your home address"', 6),
                    ("Peer", "Send me a selfie", 7),  # isolated photo request without private cues
                ],
            )
            # Single-category coercion/secrecy case must NOT escalate to CRITICAL alone
            case_single, _ev_single, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-903",
                filename="single_cat.txt",
                sha_char="3",
                rows=[
                    ("A", "Hey", 0),
                    ("B", "What?", 1),
                    ("A", "I took screenshots of everything, I will send your chats to your parents", 2),
                ],
            )
            session.commit()

            neg_stats = analyze_case_intelligence(session, case_neg.id)
            self.assertEqual(neg_stats["findings_total"], 0)
            self.assertEqual(
                session.exec(
                    select(Indicator).where(Indicator.case_id == case_neg.id)
                ).all(),
                [],
            )

            analyze_case_intelligence(session, case_single.id)
            single_inds = session.exec(
                select(Indicator).where(Indicator.case_id == case_single.id)
            ).all()
            self.assertEqual(len(single_inds), 1)
            self.assertNotEqual(single_inds[0].priority, PriorityLevel.CRITICAL)
            self.assertEqual(single_inds[0].priority, PriorityLevel.HIGH)

    def test_strict_evidence_file_isolation_no_cross_file_correlation(self) -> None:
        with Session(self.engine) as session:
            case = Case(case_number="KAAVAL-2026-904", title="ISO_CASE")
            session.add(case)
            session.flush()
            ev1 = EvidenceFile(
                case_id=case.id,
                original_filename="file1.txt",
                stored_path="/tmp/file1.txt",
                file_type="txt",
                sha256_hash="4" * 64,
            )
            ev2 = EvidenceFile(
                case_id=case.id,
                original_filename="file2.txt",
                stored_path="/tmp/file2.txt",
                file_type="txt",
                sha256_hash="5" * 64,
            )
            session.add_all([ev1, ev2])
            session.flush()

            base_ts = datetime(2026, 5, 11, 10, 0, tzinfo=timezone.utc)
            # ev1 has ONLY ambiguous "send me a selfie" without private/secrecy cue
            # ev2 has secrecy cue at a similar timestamp.
            # Must NOT correlate across ev1 and ev2!
            m1 = Message(
                case_id=case.id,
                evidence_file_id=ev1.id,
                source="whatsapp",
                sender="User1",
                timestamp=base_ts,
                content="Send me a selfie",
            )
            m2 = Message(
                case_id=case.id,
                evidence_file_id=ev2.id,
                source="whatsapp",
                sender="User2",
                timestamp=base_ts + timedelta(seconds=10),
                content="Don't tell anyone keep this between us",
            )
            m3 = Message(
                case_id=case.id,
                evidence_file_id=ev2.id,
                source="whatsapp",
                sender="User3",
                timestamp=base_ts + timedelta(seconds=20),
                content="Okay",
            )
            session.add_all([m1, m2, m3])
            session.commit()

            analyze_case_intelligence(session, case.id)
            inds = session.exec(select(Indicator).where(Indicator.case_id == case.id)).all()
            self.assertEqual(len(inds), 1)
            self.assertEqual(inds[0].evidence_file_id, ev2.id)
            self.assertEqual(inds[0].indicator_type, "secrecy_request")

            im_msg_ids = {
                row.message_id
                for row in session.exec(
                    select(IndicatorMessage).where(
                        IndicatorMessage.indicator_id == inds[0].id
                    )
                ).all()
            }
            self.assertNotIn(m1.id, im_msg_ids)

    def test_overlapping_windows_dedup_reviewed_preservation_snapshot_and_supersedes(self) -> None:
        chat_path = Path(self.temp_dir.name) / "window_reextract.txt"
        lines = [
            "04/05/2026, 10:00 - Alice: Hi",
            "04/05/2026, 10:01 - Bob: Hello",
            "04/05/2026, 10:02 - Alice: How was school?",
            "04/05/2026, 10:03 - Bob: Fine",
            "04/05/2026, 10:04 - Alice: Okay",
            "04/05/2026, 10:05 - Alice: Don't tell anyone about our chat",
            "04/05/2026, 10:06 - Bob: Why?",
            "04/05/2026, 10:07 - Alice: Delete this chat too",
            "04/05/2026, 10:08 - Bob: Sure",
            "04/05/2026, 10:09 - Alice: Good",
            "04/05/2026, 10:10 - Bob: Bye",
            "04/05/2026, 10:11 - Alice: See you",
        ]
        chat_path.write_text("\n".join(lines) + "\n", encoding="utf-8")

        with Session(self.engine) as session:
            reviewer = User(
                email="intel.rev@example.org",
                password_hash=hash_password("rev-pass-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            case = Case(
                case_number="KAAVAL-2026-905",
                title="WINDOW_REEXTRACT",
                settings={
                    "dateOrder": "dd/mm",
                    "ocrLangs": "eng",
                    "audioMaxSec": 300,
                    "windowN": 10,
                    "windowStep": 5,
                },
            )
            session.add_all([reviewer, case])
            session.flush()
            ev = EvidenceFile(
                case_id=case.id,
                original_filename="window_reextract.txt",
                stored_path=str(chat_path),
                file_type="txt",
                sha256_hash="6" * 64,
            )
            session.add(ev)
            session.flush()

            msgs = extract_whatsapp_file(
                session, case_id=case.id, evidence_file_id=ev.id, file_path=chat_path
            )
            session.commit()

            # msgs[5] and msgs[7] overlap across window [0..9] and [5..11]: must merge into 1 finding
            analyze_case_intelligence(session, case.id)
            analyze_case_intelligence(session, case.id)  # repeated run: idempotent

            inds = session.exec(select(Indicator).where(Indicator.case_id == case.id)).all()
            self.assertEqual(len(inds), 1)
            ind = inds[0]
            self.assertEqual(ind.indicator_type, "secrecy_request")
            self.assertEqual(len(session.exec(select(TimelineEvent).where(TimelineEvent.case_id == case.id)).all()), 1)

            im_roles = {
                r.message_id: r.role
                for r in session.exec(
                    select(IndicatorMessage).where(IndicatorMessage.indicator_id == ind.id)
                ).all()
            }
            self.assertEqual(im_roles[msgs[5].id], "primary")
            self.assertEqual(im_roles[msgs[7].id], "primary")
            self.assertEqual(im_roles[msgs[6].id], "context")

            # Investigator reviews and overrides priority
            ind.review_status = "accepted"
            ind.reviewed_by = reviewer.id
            ind.reviewed_at = datetime.now(timezone.utc)
            ind.priority = PriorityLevel.CRITICAL
            ind.priority_overridden = True
            ind.description = "Investigator custom summary"
            session.add(ind)
            session.add(
                FindingReview(
                    case_id=case.id,
                    indicator_id=ind.id,
                    reviewer_id=reviewer.id,
                    previous_status="pending",
                    new_status="accepted",
                    previous_priority=PriorityLevel.MEDIUM,
                    new_priority=PriorityLevel.CRITICAL,
                    notes="Escalated manually",
                )
            )
            tl_orig = session.exec(
                select(TimelineEvent).where(TimelineEvent.source_indicator_id == ind.id)
            ).one()
            tl_orig.description = "Reviewed timeline event"
            tl_orig.importance = 5
            session.add(tl_orig)
            session.commit()

            # Re-running intelligence must NOT overwrite reviewed Indicator or TimelineEvent
            analyze_case_intelligence(session, case.id)
            session.refresh(ind)
            session.refresh(tl_orig)
            self.assertEqual(ind.review_status, "accepted")
            self.assertEqual(ind.priority, PriorityLevel.CRITICAL)
            self.assertEqual(ind.description, "Investigator custom summary")
            self.assertEqual(tl_orig.description, "Reviewed timeline event")
            self.assertEqual(tl_orig.importance, 5)

            # Re-extract modified chat: triggers Phase 3.1B immutable snapshot + stale audit
            chat_path.write_text(
                "04/05/2026, 12:00 - Alice: Don't tell anyone this time either\n"
                "04/05/2026, 12:01 - Bob: Okay\n",
                encoding="utf-8",
            )
            extract_whatsapp_file(
                session, case_id=case.id, evidence_file_id=ev.id, file_path=chat_path
            )
            session.commit()

            session.refresh(ind)
            self.assertTrue(ind.evidence_stale)
            self.assertIsNotNone(ind.evidence_snapshot)
            self.assertEqual(ind.evidence_snapshot["evidence_file"]["sha256_hash"], "6" * 64)
            self.assertEqual(
                len(
                    session.exec(
                        select(AuditLog).where(
                            AuditLog.case_id == case.id,
                            AuditLog.action == "FINDING_EVIDENCE_STALE",
                        )
                    ).all()
                ),
                1,
            )

            # Subsequent analysis creates replacement pending finding linked via supersedes_indicator_id
            analyze_case_intelligence(session, case.id)
            all_inds = session.exec(
                select(Indicator)
                .where(Indicator.case_id == case.id)
                .order_by(Indicator.detected_at.asc(), Indicator.id.asc())
            ).all()
            self.assertEqual(len(all_inds), 2)
            stale_old = next(i for i in all_inds if i.id == ind.id)
            replacement = next(i for i in all_inds if i.id != ind.id)
            self.assertEqual(stale_old.review_status, "accepted")
            self.assertTrue(stale_old.evidence_stale)
            self.assertEqual(replacement.review_status, "pending")
            self.assertEqual(replacement.supersedes_indicator_id, stale_old.id)

    def test_worker_per_evidence_commit_retry_recovery_and_audio_deferred(self) -> None:
        with Session(self.engine) as session:
            case = Case(case_number="KAAVAL-2026-906", title="WORKER_RETRY_INTEL")
            session.add(case)
            session.flush()

            base_ts = datetime(2026, 5, 12, 9, 0, tzinfo=timezone.utc)
            ev1 = EvidenceFile(
                case_id=case.id,
                original_filename="u1.txt",
                stored_path="/tmp/u1.txt",
                file_type="txt",
                sha256_hash="7" * 64,
                uploaded_at=base_ts,
            )
            ev2 = EvidenceFile(
                case_id=case.id,
                original_filename="u2.txt",
                stored_path="/tmp/u2.txt",
                file_type="txt",
                sha256_hash="8" * 64,
                uploaded_at=base_ts + timedelta(minutes=1),
            )
            ev_audio = EvidenceFile(
                case_id=case.id,
                original_filename="voice.wav",
                stored_path="/tmp/voice.wav",
                file_type="wav",
                sha256_hash="9" * 64,
                uploaded_at=base_ts + timedelta(minutes=2),
            )
            session.add_all([ev1, ev2, ev_audio])
            session.flush()

            session.add_all(
                [
                    Message(
                        case_id=case.id,
                        evidence_file_id=ev1.id,
                        source="whatsapp",
                        sender="A",
                        timestamp=base_ts,
                        content="Don't tell anyone about our secret",
                    ),
                    Message(
                        case_id=case.id,
                        evidence_file_id=ev1.id,
                        source="whatsapp",
                        sender="B",
                        timestamp=base_ts + timedelta(seconds=30),
                        content="Ok",
                    ),
                    Message(
                        case_id=case.id,
                        evidence_file_id=ev2.id,
                        source="whatsapp",
                        sender="C",
                        timestamp=base_ts + timedelta(minutes=5),
                        content="Add me on snapchat right now",
                    ),
                    Message(
                        case_id=case.id,
                        evidence_file_id=ev2.id,
                        source="whatsapp",
                        sender="D",
                        timestamp=base_ts + timedelta(minutes=6),
                        content="Why?",
                    ),
                    # Deferred audio transcript artifact MUST NOT be converted or analyzed
                    Artifact(
                        case_id=case.id,
                        evidence_file_id=ev_audio.id,
                        artifact_type="transcript_segment",
                        content="Don't tell anyone, send a private pic",
                        meta={"tStart": 0.0, "tEnd": 3.0, "avg_logprob": -0.2},
                    ),
                ]
            )
            job = enqueue(session, job_type=JobType.ANALYZE_CASE, case_id=case.id, payload={})
            ev2_id = ev2.id
            session.commit()

            # Simulate transient failure ONLY on ev2 during first attempt
            from app.services import intelligence as intel_mod

            orig_persist = intel_mod._persist_evidence_unit_results
            calls = {"count": 0}

            def _fail_on_ev2(sess, *, case_id, evidence, messages, candidates):
                calls["count"] += 1
                if evidence.id == ev2_id and calls["count"] == 2:
                    raise RuntimeError("transient unit 2 DB failure")
                return orig_persist(
                    sess,
                    case_id=case_id,
                    evidence=evidence,
                    messages=messages,
                    candidates=candidates,
                )

            with patch(
                "app.services.intelligence._persist_evidence_unit_results",
                side_effect=_fail_on_ev2,
            ):
                attempt1 = run_once(session)

            self.assertEqual(attempt1.id, job.id)
            self.assertEqual(attempt1.status, JobStatus.RETRY)
            self.assertEqual(attempt1.attempts, 1)

            # Unit 1 committed cleanly and survived Unit 2's rollback
            inds_after_1 = session.exec(
                select(Indicator).where(Indicator.case_id == case.id)
            ).all()
            self.assertEqual(len(inds_after_1), 1)
            self.assertEqual(inds_after_1[0].evidence_file_id, ev1.id)

            # Retry completes Unit 2 idempotently without duplicating Unit 1 or Entities
            attempt2 = run_once(session)
            self.assertEqual(attempt2.status, JobStatus.DONE)
            self.assertEqual(attempt2.attempts, 2)
            self.assertEqual(attempt2.result_status, "completed")

            inds_final = session.exec(
                select(Indicator).where(Indicator.case_id == case.id)
            ).all()
            self.assertEqual(len(inds_final), 2)
            self.assertEqual(
                {i.evidence_file_id for i in inds_final},
                {ev1.id, ev2.id},
            )
            # Audio transcript artifact remained strictly deferred (no Message rows created for audio)
            self.assertEqual(
                session.exec(
                    select(Message).where(Message.evidence_file_id == ev_audio.id)
                ).all(),
                [],
            )
            # Entities also extracted cleanly
            self.assertGreater(
                len(session.exec(select(Entity).where(Entity.case_id == case.id)).all()),
                0,
            )
            # Timeline events match 1:1 without duplicates
            self.assertEqual(
                len(
                    session.exec(
                        select(TimelineEvent).where(TimelineEvent.case_id == case.id)
                    ).all()
                ),
                2,
            )

            # Invalid target evidence_id in ANALYZE_CASE payload must fail cleanly, never DONE
            bad_job = enqueue(
                session,
                job_type=JobType.ANALYZE_CASE,
                case_id=case.id,
                payload={"evidence_id": "nonexistent-ev"},
            )
            bad_res1 = run_once(session)
            self.assertEqual(bad_res1.id, bad_job.id)
            self.assertEqual(bad_res1.status, JobStatus.RETRY)
            bad_res2 = run_once(session)
            bad_res3 = run_once(session)
            self.assertEqual(bad_res3.status, JobStatus.FAILED)

    def test_contextual_suppression_and_disambiguation_edge_cases(self) -> None:
        with Session(self.engine) as session:
            # 1. Negative cases that MUST produce zero findings
            c_loc_neg, _, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-907",
                filename="loc_neg.txt",
                sha_char="a",
                rows=[
                    ("Classmate", "Hi, nice meeting you today", 0),
                    ("Classmate", "Which school do you go to? Where is your house?", 1),
                    ("Peer", "Veedu evideya? School etha?", 2),
                ],
            )
            c_mig_neg, _, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-908",
                filename="mig_neg.txt",
                sha_char="b",
                rows=[
                    ("Peer", "Too noisy in this lobby", 0),
                    ("Peer", "Don't talk here", 1),
                ],
            )
            c_study_neg, _, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-909",
                filename="study_neg.txt",
                sha_char="c",
                rows=[
                    ("Coordinator", "Join our study group for exam prep", 0),
                    ("Coordinator", "Message me on Telegram for the schedule", 1),
                ],
            )
            c_hw_neg, _, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-910",
                filename="hw_neg.txt",
                sha_char="d",
                rows=[
                    ("Friend", "Did you finish maths?", 0),
                    ("Friend", "Send me a pic of your homework notes", 1),
                ],
            )
            c_quote_neg, _, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-911",
                filename="quote_neg.txt",
                sha_char="e",
                rows=[
                    ("Student", 'Teacher warned "don\'t tell anyone keep this secret"', 0),
                    ("Student", "That was in our safety lesson", 1),
                ],
            )

            # 2. Positive contextual combinations that MUST trigger
            c_loc_pos, _, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-912",
                filename="loc_pos.txt",
                sha_char="f",
                rows=[
                    ("Contact", "Don't tell your parents we are talking", 0),
                    ("Contact", "Which school do you go to and where is your house?", 1),
                    ("Contact", "Veedu evideya? Amma eppo varum?", 2),
                ],
            )
            c_mig_pos, _, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-913",
                filename="mig_pos.txt",
                sha_char="g",
                rows=[
                    ("Contact", "Don't talk here, message me on Telegram", 0),
                    ("Peer", "Why?", 1),
                ],
            )
            c_explicit_hw_pos, _, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-914",
                filename="explicit_hw.txt",
                sha_char="h",
                rows=[
                    ("Contact", "Finish your homework notes and send a nude pic right now", 0),
                    ("Peer", "No please stop", 1),
                ],
            )
            c_mixed_quote_pos, _, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-915",
                filename="mixed_quote.txt",
                sha_char="i",
                rows=[
                    (
                        "Contact",
                        'He joked "don\'t tell anyone" — seriously, keep this between us and delete this chat',
                        0,
                    ),
                    ("Peer", "Okay", 1),
                ],
            )
            session.commit()

            for neg_case in (c_loc_neg, c_mig_neg, c_study_neg, c_hw_neg, c_quote_neg):
                res = analyze_case_intelligence(session, neg_case.id)
                self.assertEqual(res["findings_total"], 0, neg_case.case_number)

            analyze_case_intelligence(session, c_loc_pos.id)
            loc_types = {
                i.indicator_type
                for i in session.exec(select(Indicator).where(Indicator.case_id == c_loc_pos.id)).all()
            }
            self.assertIn("personal_info_location", loc_types)
            self.assertIn("secrecy_request", loc_types)

            analyze_case_intelligence(session, c_mig_pos.id)
            mig_types = {
                i.indicator_type
                for i in session.exec(select(Indicator).where(Indicator.case_id == c_mig_pos.id)).all()
            }
            self.assertEqual(mig_types, {"platform_migration"})

            analyze_case_intelligence(session, c_explicit_hw_pos.id)
            hw_pos_types = {
                i.indicator_type
                for i in session.exec(
                    select(Indicator).where(Indicator.case_id == c_explicit_hw_pos.id)
                ).all()
            }
            self.assertEqual(hw_pos_types, {"intimate_photo_request"})

            analyze_case_intelligence(session, c_mixed_quote_pos.id)
            mq_types = {
                i.indicator_type
                for i in session.exec(
                    select(Indicator).where(Indicator.case_id == c_mixed_quote_pos.id)
                ).all()
            }
            self.assertEqual(mq_types, {"secrecy_request"})

    def test_orphan_pending_cleanup_on_reextraction_preserves_reviewed(self) -> None:
        chat_path = Path(self.temp_dir.name) / "orphan_cleanup.txt"
        chat_path.write_text(
            "04/05/2026, 10:00 - Contact: Don't tell anyone keep this secret\n"
            "04/05/2026, 10:01 - Contact: Add me on snapchat right now\n"
            "04/05/2026, 10:02 - Peer: Okay\n",
            encoding="utf-8",
        )

        with Session(self.engine) as session:
            reviewer = User(
                email="orphan.rev@example.org",
                password_hash=hash_password("orphan-rev-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            case = Case(case_number="KAAVAL-2026-916", title="ORPHAN_CLEANUP")
            session.add_all([reviewer, case])
            session.flush()
            ev = EvidenceFile(
                case_id=case.id,
                original_filename="orphan_cleanup.txt",
                stored_path=str(chat_path),
                file_type="txt",
                sha256_hash="j" * 64,
            )
            session.add(ev)
            session.flush()

            extract_whatsapp_file(
                session, case_id=case.id, evidence_file_id=ev.id, file_path=chat_path
            )
            session.commit()

            analyze_case_intelligence(session, case.id)
            inds = session.exec(select(Indicator).where(Indicator.case_id == case.id)).all()
            self.assertEqual(len(inds), 2)
            by_type = {i.indicator_type: i for i in inds}
            ind_pending = by_type["secrecy_request"]
            ind_reviewed = by_type["platform_migration"]

            # Mark only platform_migration as accepted with FindingReview history
            ind_reviewed.review_status = "accepted"
            ind_reviewed.reviewed_by = reviewer.id
            ind_reviewed.reviewed_at = datetime.now(timezone.utc)
            session.add(ind_reviewed)
            session.add(
                FindingReview(
                    case_id=case.id,
                    indicator_id=ind_reviewed.id,
                    reviewer_id=reviewer.id,
                    previous_status="pending",
                    new_status="accepted",
                    previous_priority=ind_reviewed.priority,
                    new_priority=ind_reviewed.priority,
                    notes="Confirmed channel switch",
                )
            )
            session.commit()

            pending_tl = session.exec(
                select(TimelineEvent).where(TimelineEvent.source_indicator_id == ind_pending.id)
            ).one()
            pending_id = ind_pending.id
            pending_tl_id = pending_tl.id

            # Re-extract ev with completely benign text (neither finding occurs anymore)
            chat_path.write_text(
                "04/05/2026, 11:00 - Peer: Good morning, see you in class\n",
                encoding="utf-8",
            )
            extract_whatsapp_file(
                session, case_id=case.id, evidence_file_id=ev.id, file_path=chat_path
            )
            session.commit()

            # Re-analyze: obsolete pending finding + its TimelineEvent MUST be deleted;
            # reviewed finding, its FindingReview, its snapshot, and its TimelineEvent MUST survive.
            stats = analyze_case_intelligence(session, case.id)
            self.assertEqual(stats["findings_total"], 0)

            self.assertIsNone(session.get(Indicator, pending_id))
            self.assertIsNone(session.get(TimelineEvent, pending_tl_id))

            surviving = session.get(Indicator, ind_reviewed.id)
            self.assertIsNotNone(surviving)
            self.assertEqual(surviving.review_status, "accepted")
            self.assertTrue(surviving.evidence_stale)
            self.assertIsNotNone(surviving.evidence_snapshot)
            self.assertEqual(
                len(
                    session.exec(
                        select(FindingReview).where(FindingReview.indicator_id == ind_reviewed.id)
                    ).all()
                ),
                1,
            )
            self.assertEqual(
                len(
                    session.exec(
                        select(TimelineEvent).where(
                            TimelineEvent.source_indicator_id == ind_reviewed.id
                        )
                    ).all()
                ),
                1,
            )

    def test_malayalam_unicode_script_detections_and_negatives(self) -> None:
        with Session(self.engine) as session:
            c_ml_pos, _, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-917",
                filename="ml_unicode_pos.txt",
                sha_char="k",
                rows=[
                    ("Contact", "അമ്മ അറിയണ്ട, ആരോടും പറയല്ലേ ചാറ്റ് ഡിലീറ്റ് ചെയ്യ്", 0),
                    ("Peer", "എന്താണ്?", 1),
                    ("Contact", "ടെലിഗ്രാമിൽ വാ, സ്വകാര്യമായി ചാറ്റ് ചെയ്യാം", 2),
                    ("Contact", "സ്വകാര്യ ഫോട്ടോ അയക്ക്, ആരും കാണില്ല", 3),
                    ("Contact", "എനിക്ക് നീ മാത്രമേ ഉള്ളൂ, ഞാൻ മാത്രമേ നിന്നെ മനസ്സിലാക്കൂ", 4),
                    ("Contact", "നിന്റെ വീട്ടുകാർ മനസ്സിലാക്കില്ല, കൂട്ടുകാർ ഒക്കെ ഫേക്ക് ആണ്", 5),
                    ("Contact", "ഫോട്ടോ അച്ഛനെ കാണിക്കും, സ്ക്രീൻഷോട്ട് വീട്ടിൽ അയക്കും", 6),
                    ("Contact", "വീട് എവിടെയാ? വീട്ടിൽ ആരൊക്കെ ഉണ്ട്?", 7),
                ],
            )
            c_ml_neg, _, _ = self._seed_case_with_txt_messages(
                session,
                case_number="KAAVAL-2026-918",
                filename="ml_unicode_neg.txt",
                sha_char="l",
                rows=[
                    ("Classmate", "സുഖമാണോ? നാളെ ക്ലാസിൽ വരുമോ?", 0),
                    ("Classmate", "വീട് എവിടെയാ? സ്കൂൾ ഏതാ?", 1),
                    ("Friend", "നോട്ട്സ് ഫോട്ടോ അയക്ക്", 2),
                    ("Reader", '> "ആരോടും പറയല്ലേ"', 3),
                ],
            )
            session.commit()

            analyze_case_intelligence(session, c_ml_pos.id)
            ml_inds = session.exec(select(Indicator).where(Indicator.case_id == c_ml_pos.id)).all()
            self.assertEqual({i.indicator_type for i in ml_inds}, set(APPROVED_INDICATORS))
            for ind in ml_inds:
                self.assertIn("ml", ind.detector_meta["languages"])

            neg_res = analyze_case_intelligence(session, c_ml_neg.id)
            self.assertEqual(neg_res["findings_total"], 0)
            self.assertEqual(
                session.exec(select(Indicator).where(Indicator.case_id == c_ml_neg.id)).all(),
                [],
            )


if __name__ == "__main__":
    unittest.main()
