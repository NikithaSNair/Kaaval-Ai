import os
import subprocess
import sys
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

from fastapi.testclient import TestClient
from sqlalchemy import event, text
from sqlalchemy.engine import make_url
from sqlalchemy.exc import IntegrityError
from sqlmodel import Session, create_engine, select

from app.api.routes.results import MAX_ENTITY_SOURCE_MESSAGES
from app.core.database import get_session
from app.core.security import hash_password
from app.main import app
from app.models.database import (
    AuditLog,
    Case,
    CustodyEvent,
    Entity,
    EntityMessage,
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
from app.services.analysis import add_entity_message_link, extract_case_entities
from app.services.custody import (
    GENESIS_PREV_HASH,
    append_custody,
    audit,
    verify_custody_chain,
)
from app.services.intelligence import analyze_case_intelligence
from app.services.jobs import enqueue
from app.worker import run_once

TEST_POSTGRES_URL = os.getenv("TEST_POSTGRES_URL", "").strip()


@unittest.skipUnless(
    TEST_POSTGRES_URL,
    "Set TEST_POSTGRES_URL to an isolated PostgreSQL test database to run PostgreSQL integration tests.",
)
class PostgresIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        url = make_url(TEST_POSTGRES_URL)
        if not url.drivername.startswith("postgresql"):
            raise RuntimeError("TEST_POSTGRES_URL must use a postgresql driver")
        if url.database in {"acpia", "postgres", "template0", "template1", None, ""}:
            raise RuntimeError(
                f"Refusing destructive PostgreSQL integration tests on database={url.database!r}; "
                "use a dedicated empty test database."
            )
        cls.backend_dir = Path(__file__).resolve().parents[1]
        cls.pg_url = TEST_POSTGRES_URL
        cls.engine = create_engine(cls.pg_url, pool_size=12, max_overflow=4)

        cls.executed_sql: list[str] = []

        @event.listens_for(cls.engine, "before_cursor_execute")
        def _capture_sql(conn, cursor, statement, parameters, context, executemany):
            cls.executed_sql.append(statement)

    @classmethod
    def tearDownClass(cls) -> None:
        if hasattr(cls, "engine"):
            cls.engine.dispose()

    def _run_alembic(self, *args: str) -> None:
        env = os.environ.copy()
        env["DATABASE_URL"] = self.pg_url
        subprocess.run(
            [sys.executable, "-m", "alembic", *args],
            cwd=self.backend_dir,
            env=env,
            check=True,
            capture_output=True,
            text=True,
        )

    def test_01_alembic_upgrade_downgrade_reupgrade_and_unique_constraint(self) -> None:
        # Upgrade first to fa9ae102da77 so we can verify migrating non-empty legacy Indicator/TimelineEvent rows
        self._run_alembic("upgrade", "fa9ae102da77")
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO users (id, email, password_hash, role, active, created_at) "
                    "VALUES ('pg-u-mig', 'pg.mig.review@example.org', 'hash', 'investigator', true, '2026-01-01')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO cases (id, case_number, status, data_class, tz, settings, created_at, updated_at) "
                    "VALUES ('pg-c-mig', 'KAAVAL-2097-001', 'open', 'unknown', 'Asia/Kolkata', '{}', '2026-01-01', '2026-01-01')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO reports (id, case_id, priority, overall_confidence, generated_at, generated_by) "
                    "VALUES ('pg-r-mig', 'pg-c-mig', 'HIGH', 0.9, '2026-01-02', 'tester')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO indicators (id, case_id, indicator_type, description, confidence, evidence_message_ids, detected_at) "
                    "VALUES ('pg-ind-mig', 'pg-c-mig', 'secrecy_request', 'PG legacy', 0.77, '[]', '2026-01-03 00:00:00+00')"
                )
            )
            conn.execute(
                text(
                    "INSERT INTO timeline_events (id, case_id, event_time, event_type, description, importance) "
                    "VALUES ('pg-te-mig', 'pg-c-mig', '2026-01-03 00:00:00+00', 'manual', 'PG legacy event', 2)"
                )
            )

        self._run_alembic("upgrade", "head")

        with self.engine.connect() as conn:
            constraints = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT constraint_name FROM information_schema.table_constraints "
                        "WHERE table_name IN ('custody_events', 'entity_messages', 'indicators', 'indicator_messages', 'timeline_events') "
                        "AND constraint_type = 'UNIQUE'"
                    )
                )
            }
            pg_indexes = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT indexname FROM pg_indexes "
                        "WHERE tablename IN ('messages', 'entities', 'entity_messages', 'indicators', 'indicator_messages', 'finding_reviews', 'timeline_events')"
                    )
                )
            }
            priority_labels = [
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT e.enumlabel FROM pg_enum e "
                        "JOIN pg_type t ON e.enumtypid = t.oid "
                        "WHERE t.typname = 'prioritylevel' ORDER BY e.enumsortorder"
                    )
                )
            ]
            ind_row = conn.execute(
                text(
                    "SELECT detection_strength, strength_band, priority, review_status, dedup_key, updated_at "
                    "FROM indicators WHERE id = 'pg-ind-mig'"
                )
            ).fetchone()
            te_row = conn.execute(
                text("SELECT dedup_key, updated_at FROM timeline_events WHERE id = 'pg-te-mig'")
            ).fetchone()

        self.assertEqual(priority_labels, ["LOW", "MEDIUM", "HIGH", "CRITICAL"])
        self.assertAlmostEqual(ind_row[0], 0.77)
        self.assertEqual(ind_row[1], "low")
        self.assertEqual(ind_row[2], "LOW")
        self.assertEqual(ind_row[3], "pending")
        self.assertTrue(ind_row[4].startswith("legacy:"))
        self.assertIsNotNone(ind_row[5])
        self.assertIsNone(te_row[0])
        self.assertIsNotNone(te_row[1])

        self.assertIn("uq_custody_event_evidence_seq", constraints)
        self.assertIn("uq_entity_message_entity_msg", constraints)
        self.assertIn("uq_indicator_case_dedup", constraints)
        self.assertIn("uq_indicator_message_ind_msg", constraints)
        self.assertIn("uq_timeline_event_case_dedup", constraints)
        self.assertIn("ix_messages_case_evidence", pg_indexes)
        self.assertIn("ix_messages_case_timestamp", pg_indexes)
        self.assertIn("ix_entities_case_first_seen", pg_indexes)
        self.assertIn("ix_entity_messages_case_message", pg_indexes)
        self.assertIn("ix_entity_messages_message_id", pg_indexes)
        self.assertIn("ix_indicators_case_review_priority", pg_indexes)
        self.assertIn("ix_indicators_case_evidence", pg_indexes)
        self.assertIn("ix_indicator_messages_case_message", pg_indexes)
        self.assertIn("ix_indicator_messages_message_id", pg_indexes)
        self.assertIn("ix_finding_reviews_indicator_created", pg_indexes)
        self.assertIn("ix_finding_reviews_case_created", pg_indexes)
        self.assertIn("ix_timeline_events_case_time", pg_indexes)

        # Verify finding_reviews ON DELETE RESTRICT on PostgreSQL
        with self.engine.begin() as conn:
            conn.execute(
                text(
                    "INSERT INTO finding_reviews (id, case_id, indicator_id, reviewer_id, previous_status, new_status, previous_priority, new_priority, notes, created_at) "
                    "VALUES ('pg-fr-1', 'pg-c-mig', 'pg-ind-mig', 'pg-u-mig', 'pending', 'accepted', 'LOW', 'HIGH', 'PG confirm', '2026-01-04')"
                )
            )
        with self.engine.connect() as conn:
            with self.assertRaises(IntegrityError) as fr_ctx:
                conn.execute(text("DELETE FROM indicators WHERE id = 'pg-ind-mig'"))
            self.assertEqual(getattr(fr_ctx.exception.orig, "pgcode", None), "23503")
            conn.rollback()
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM finding_reviews WHERE id = 'pg-fr-1'"))

        # Downgrade 4a55d097a1bf -> fa9ae102da77 and verify shared prioritylevel enum and legacy rows remain intact
        self._run_alembic("downgrade", "-1")
        with self.engine.connect() as conn:
            self.assertIsNone(
                conn.execute(text("SELECT to_regclass('public.finding_reviews')")).scalar()
            )
            self.assertIsNone(
                conn.execute(text("SELECT to_regclass('public.indicator_messages')")).scalar()
            )
            still_priority = [
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT e.enumlabel FROM pg_enum e "
                        "JOIN pg_type t ON e.enumtypid = t.oid "
                        "WHERE t.typname = 'prioritylevel' ORDER BY e.enumsortorder"
                    )
                )
            ]
            self.assertEqual(still_priority, ["LOW", "MEDIUM", "HIGH", "CRITICAL"])
            self.assertAlmostEqual(
                conn.execute(
                    text("SELECT confidence FROM indicators WHERE id = 'pg-ind-mig'")
                ).scalar(),
                0.77,
            )

        # Clean up seeded test rows before testing earlier downgrade steps
        with self.engine.begin() as conn:
            conn.execute(text("DELETE FROM timeline_events WHERE id = 'pg-te-mig'"))
            conn.execute(text("DELETE FROM indicators WHERE id = 'pg-ind-mig'"))
            conn.execute(text("DELETE FROM reports WHERE id = 'pg-r-mig'"))
            conn.execute(text("DELETE FROM cases WHERE id = 'pg-c-mig'"))
            conn.execute(text("DELETE FROM users WHERE id = 'pg-u-mig'"))

        # Downgrade twice more (fa9ae102da77 -> 0400cc221986 -> 7151080deac2) and verify clean reversal
        self._run_alembic("downgrade", "-1")
        with self.engine.connect() as conn:
            em_table = conn.execute(
                text("SELECT to_regclass('public.entity_messages')")
            ).scalar()
            self.assertIsNone(em_table)

        self._run_alembic("downgrade", "-1")
        with self.engine.connect() as conn:
            constraints_after_down = {
                row[0]
                for row in conn.execute(
                    text(
                        "SELECT constraint_name FROM information_schema.table_constraints "
                        "WHERE table_name = 'custody_events' AND constraint_type = 'UNIQUE'"
                    )
                )
            }
        self.assertNotIn("uq_custody_event_evidence_seq", constraints_after_down)

        # Re-upgrade to head and verify duplicate (evidence_id, seq) fails with PostgreSQL 23505
        self._run_alembic("upgrade", "head")
        with Session(self.engine) as session:
            user = User(
                email="pg.mig@example.org",
                password_hash=hash_password("pg-mig-pass-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            case = Case(case_number="KAAVAL-2098-001", title="PG_MIG_CASE")
            session.add(user)
            session.add(case)
            session.flush()
            ev = EvidenceFile(
                case_id=case.id,
                original_filename="pg_mig.txt",
                stored_path="/tmp/pg_mig.txt",
                file_type="txt",
                sha256_hash="a" * 64,
            )
            session.add(ev)
            session.commit()
            session.refresh(ev)
            session.refresh(user)

            ev1 = append_custody(
                session,
                evidence_id=ev.id,
                action="SUBMIT_NEW",
                actor_id=user.id,
            )
            self.assertEqual(ev1.seq, 1)

            dup = CustodyEvent(
                evidence_id=ev.id,
                seq=1,
                action="FORK",
                actor_id=user.id,
                details={},
                prev_hash=GENESIS_PREV_HASH,
                event_hash="f" * 64,
            )
            session.add(dup)
            with self.assertRaises(IntegrityError) as ctx:
                session.commit()
            self.assertEqual(getattr(ctx.exception.orig, "pgcode", None), "23505")
            session.rollback()

    def test_02_concurrent_custody_appends_for_update_and_commit_false(self) -> None:
        self.executed_sql.clear()
        with Session(self.engine) as session:
            user = User(
                email="pg.custody@example.org",
                password_hash=hash_password("pg-custody-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            case = Case(case_number="KAAVAL-2098-002", title="PG_CUSTODY_CASE")
            session.add(user)
            session.add(case)
            session.flush()
            ev = EvidenceFile(
                case_id=case.id,
                original_filename="pg_race.txt",
                stored_path="/tmp/pg_race.txt",
                file_type="txt",
                sha256_hash="b" * 64,
            )
            session.add(ev)
            session.commit()
            ev_id = ev.id
            case_id = case.id
            actor_id = user.id

        worker_count = 8
        barrier = threading.Barrier(worker_count)
        errors: list[Exception] = []

        def _custody_worker(idx: int) -> None:
            try:
                barrier.wait(timeout=10)
                with Session(self.engine) as thread_session:
                    append_custody(
                        thread_session,
                        evidence_id=ev_id,
                        action=f"PG_CONCURRENT_{idx}",
                        actor_id=actor_id,
                        details={"worker": idx},
                    )
            except Exception as exc:  # pragma: no cover
                errors.append(exc)

        threads = [threading.Thread(target=_custody_worker, args=(i,)) for i in range(worker_count)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)

        self.assertEqual(errors, [])

        # Confirm PostgreSQL SELECT ... FOR UPDATE actually executed on evidence_files
        self.assertTrue(
            any("evidence_files" in sql and "FOR UPDATE" in sql for sql in self.executed_sql),
            "Expected PostgreSQL SELECT ... FOR UPDATE on evidence_files to execute",
        )

        with Session(self.engine) as session:
            verification = verify_custody_chain(session, ev_id)
            self.assertTrue(verification["valid"])
            self.assertEqual(verification["event_count"], worker_count)
            events = session.exec(
                select(CustodyEvent)
                .where(CustodyEvent.evidence_id == ev_id)
                .order_by(CustodyEvent.seq.asc())
            ).all()
            self.assertEqual([e.seq for e in events], list(range(1, worker_count + 1)))
            self.assertEqual(events[0].prev_hash, GENESIS_PREV_HASH)
            for idx in range(1, len(events)):
                self.assertEqual(events[idx].prev_hash, events[idx - 1].event_hash)

            # Verify commit=False nested savepoint retry on real PostgreSQL READ COMMITTED
            audit(
                session,
                actor_id=actor_id,
                case_id=case_id,
                action="PG_COMMIT_FALSE",
                target_type="evidence_file",
                target_id=ev_id,
                commit=False,
            )
            orig_flush = Session.flush
            flush_calls = {"count": 0}

            def _once_pg_conflict(sess, objects=None):
                if any(isinstance(obj, CustodyEvent) for obj in sess.new):
                    flush_calls["count"] += 1
                    if flush_calls["count"] == 1:
                        raise IntegrityError(
                            "INSERT INTO custody_events",
                            {},
                            Exception("uq_custody_event_evidence_seq"),
                        )
                return orig_flush(sess, objects)

            with patch.object(Session, "flush", _once_pg_conflict):
                ev_next = append_custody(
                    session,
                    evidence_id=ev_id,
                    action="PG_COMMIT_FALSE",
                    actor_id=actor_id,
                    commit=False,
                )
            session.commit()
            self.assertEqual(flush_calls["count"], 2)
            self.assertEqual(ev_next.seq, worker_count + 1)
            self.assertEqual(
                len(
                    session.exec(
                        select(AuditLog).where(
                            AuditLog.target_id == ev_id,
                            AuditLog.action == "PG_COMMIT_FALSE",
                        )
                    ).all()
                ),
                1,
            )
            self.assertTrue(verify_custody_chain(session, ev_id)["valid"])

    def test_03_concurrent_case_creation_and_advisory_lock(self) -> None:
        self.executed_sql.clear()
        with Session(self.engine) as session:
            user = User(
                email="pg.cases@example.org",
                password_hash=hash_password("pg-cases-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            session.add(user)
            session.commit()

        def _pg_session():
            with Session(self.engine) as session:
                yield session

        prev_override = app.dependency_overrides.get(get_session)
        app.dependency_overrides[get_session] = _pg_session
        try:
            client = TestClient(app)
            login_resp = client.post(
                "/api/v1/auth/login",
                json={"email": "pg.cases@example.org", "password": "pg-cases-123"},
            )
            self.assertEqual(login_resp.status_code, 200)
            headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

            year = datetime.now(timezone.utc).year
            worker_count = 8
            barrier = threading.Barrier(worker_count)
            results: list[tuple[int, str]] = []
            lock = threading.Lock()

            def _case_worker(idx: int) -> None:
                thread_client = TestClient(app)
                barrier.wait(timeout=10)
                resp = thread_client.post(
                    "/api/v1/cases/",
                    json={"title": f"PG_CASE_{idx}"},
                    headers=headers,
                )
                num = resp.json().get("case_number", "") if resp.status_code == 201 else ""
                with lock:
                    results.append((resp.status_code, num))

            threads = [threading.Thread(target=_case_worker, args=(i,)) for i in range(worker_count)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=20)

            self.assertEqual(len(results), worker_count)
            self.assertTrue(all(code == 201 for code, _ in results), results)
            self.assertEqual(
                sorted(num for _, num in results),
                [f"KAAVAL-{year}-{i:03d}" for i in range(1, worker_count + 1)],
            )
            self.assertTrue(
                any("pg_advisory_xact_lock" in sql for sql in self.executed_sql),
                "Expected PostgreSQL pg_advisory_xact_lock to execute",
            )
        finally:
            if prev_override is not None:
                app.dependency_overrides[get_session] = prev_override
            else:
                app.dependency_overrides.pop(get_session, None)

    def test_05_concurrent_add_entity_message_link_postgres(self) -> None:
        with Session(self.engine) as session:
            case = Case(case_number="KAAVAL-2098-099", title="PG_CONCURRENT_LINK")
            session.add(case)
            session.flush()
            msg = Message(
                case_id=case.id,
                source="whatsapp",
                sender="ConcurrentUser",
                content="hello pg concurrent link",
            )
            ent = Entity(
                case_id=case.id,
                entity_type="person",
                value="ConcurrentUser",
                normalized_value="concurrentuser",
                source_message_ids=[],
            )
            session.add_all([msg, ent])
            session.commit()
            case_id = case.id
            msg_id = msg.id
            ent_id = ent.id

        worker_count = 8
        barrier = threading.Barrier(worker_count)
        returned_ids: list[str] = []
        errors: list[Exception] = []
        lock = threading.Lock()

        def _link_worker() -> None:
            try:
                with Session(self.engine) as thread_session:
                    ent_row = thread_session.get(Entity, ent_id)
                    msg_row = thread_session.get(Message, msg_id)
                    barrier.wait(timeout=10)
                    link = add_entity_message_link(
                        thread_session, entity=ent_row, message=msg_row
                    )
                    thread_session.commit()
                    with lock:
                        returned_ids.append(link.id)
            except Exception as exc:  # pragma: no cover
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=_link_worker) for _ in range(worker_count)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)

        self.assertEqual(errors, [])
        self.assertEqual(len(returned_ids), worker_count)
        self.assertEqual(len(set(returned_ids)), 1)

        with Session(self.engine) as session:
            rows = session.exec(
                select(EntityMessage).where(
                    EntityMessage.case_id == case_id,
                    EntityMessage.entity_id == ent_id,
                    EntityMessage.message_id == msg_id,
                )
            ).all()
            self.assertEqual(len(rows), 1)

    def test_04_results_api_queries_and_date_filters_postgres(self) -> None:
        def _pg_session():
            with Session(self.engine) as session:
                yield session

        prev_override = app.dependency_overrides.get(get_session)
        app.dependency_overrides[get_session] = _pg_session
        try:
            client = TestClient(app)
            login_resp = client.post(
                "/api/v1/auth/login",
                json={"email": "pg.cases@example.org", "password": "pg-cases-123"},
            )
            self.assertEqual(login_resp.status_code, 200)
            headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

            case_id = client.post(
                "/api/v1/cases/",
                json={"title": "PG_RESULTS_CASE"},
                headers=headers,
            ).json()["id"]

            with Session(self.engine) as session:
                ev = EvidenceFile(
                    case_id=case_id,
                    original_filename="pg_chat.txt",
                    stored_path="/tmp/pg_chat.txt",
                    file_type="txt",
                    sha256_hash="f" * 64,
                )
                session.add(ev)
                session.flush()
                m1 = Message(
                    case_id=case_id,
                    evidence_file_id=ev.id,
                    source="whatsapp",
                    sender="Asha",
                    timestamp=datetime(2026, 5, 4, 9, 0, tzinfo=timezone.utc),
                    content="100% literal test pg@example.org",
                    raw_metadata={
                        "line_start": 1,
                        "line_end": 1,
                        "tz": "Asia/Kolkata",
                        "stored_path": "/pg/secret/path",
                    },
                )
                m2 = Message(
                    case_id=case_id,
                    evidence_file_id=ev.id,
                    source="whatsapp",
                    sender="Rohan",
                    timestamp=None,
                    content="undated follow-up",
                )
                session.add(m1)
                session.add(m2)
                session.flush()
                extract_case_entities(session, case_id)

                # Also seed >1,000 messages in a second evidence file to verify PG ROW_NUMBER capping & SQL EXISTS
                ev2 = EvidenceFile(
                    case_id=case_id,
                    original_filename="pg_bulk.txt",
                    stored_path="/tmp/pg_bulk.txt",
                    file_type="txt",
                    sha256_hash="e" * 64,
                )
                session.add(ev2)
                session.flush()
                bulk_msgs = [
                    Message(
                        case_id=case_id,
                        evidence_file_id=ev2.id,
                        source="whatsapp",
                        sender="BulkPG",
                        timestamp=datetime(2026, 5, 5, 0, 0, tzinfo=timezone.utc),
                        content=f"bulk pg msg {i}",
                    )
                    for i in range(1050)
                ]
                session.add_all(bulk_msgs)
                session.flush()
                bulk_ent = Entity(
                    case_id=case_id,
                    entity_type="person",
                    value="BulkPG",
                    normalized_value="bulkpg",
                    confidence=0.9,
                    first_seen_at=datetime(2026, 5, 5, 0, 0, tzinfo=timezone.utc),
                    source_message_ids=[m.id for m in bulk_msgs],
                )
                session.add(bulk_ent)
                session.flush()
                session.add_all(
                    [
                        EntityMessage(
                            case_id=case_id,
                            entity_id=bulk_ent.id,
                            message_id=m.id,
                        )
                        for m in bulk_msgs
                    ]
                )
                session.commit()
                ev_id = ev.id
                ev2_id = ev2.id
                bulk_ent_id = bulk_ent.id

            # Verify .nullslast() ordering, escaped LIKE search, raw_metadata allowlist, and UTC date filter on Postgres
            all_msgs = client.get(
                f"/api/v1/cases/{case_id}/messages", headers=headers
            ).json()
            self.assertEqual(all_msgs["total"], 1052)
            self.assertEqual(all_msgs["items"][0]["sender"], "Asha")
            self.assertEqual(
                all_msgs["items"][0]["raw_metadata"],
                {"line_start": 1, "line_end": 1, "tz": "Asia/Kolkata"},
            )
            last_page = client.get(
                f"/api/v1/cases/{case_id}/messages",
                params={"limit": 50, "offset": 1050},
                headers=headers,
            ).json()
            self.assertEqual(last_page["items"][-1]["sender"], "Rohan")
            self.assertIsNone(last_page["items"][-1]["timestamp"])

            filtered = client.get(
                f"/api/v1/cases/{case_id}/messages",
                params={
                    "q": "100%",
                    "date_from": "2026-05-04T08:00:00Z",
                    "date_to": "2026-05-04T10:00:00Z",
                },
                headers=headers,
            ).json()
            self.assertEqual(filtered["total"], 1)
            self.assertEqual(filtered["items"][0]["provenance"]["evidence"]["original_filename"], "pg_chat.txt")

            self.executed_sql.clear()
            ents = client.get(
                f"/api/v1/cases/{case_id}/entities",
                params={"evidence_id": ev_id, "entity_type": "email", "q": "pg@"},
                headers=headers,
            ).json()
            self.assertEqual(ents["total"], 1)
            self.assertEqual(
                ents["items"][0]["provenance"]["evidence_files"][0]["original_filename"],
                "pg_chat.txt",
            )
            self.assertTrue(
                any("EXISTS" in sql and "entity_messages" in sql for sql in self.executed_sql),
                "Expected PostgreSQL SQL EXISTS filter on entity_messages",
            )

            bulk_detail = client.get(
                f"/api/v1/cases/{case_id}/entities/{bulk_ent_id}",
                headers=headers,
            ).json()
            self.assertEqual(len(bulk_detail["source_message_ids"]), MAX_ENTITY_SOURCE_MESSAGES)
            self.assertEqual(bulk_detail["provenance"]["source_messages_total"], 1050)
            self.assertTrue(bulk_detail["provenance"]["source_messages_truncated"])
            self.assertEqual(
                [e["evidence_id"] for e in bulk_detail["provenance"]["evidence_files"]],
                [ev2_id],
            )
        finally:
            if prev_override is not None:
                app.dependency_overrides[get_session] = prev_override
            else:
                app.dependency_overrides.pop(get_session, None)

    def test_05_concurrent_add_entity_message_link_postgres(self) -> None:
        with Session(self.engine) as session:
            case = Case(case_number="KAAVAL-2098-099", title="PG_CONCURRENT_LINK")
            session.add(case)
            session.flush()
            msg = Message(
                case_id=case.id,
                source="whatsapp",
                sender="ConcurrentUser",
                content="hello pg concurrent link",
            )
            ent = Entity(
                case_id=case.id,
                entity_type="person",
                value="ConcurrentUser",
                normalized_value="concurrentuser",
                source_message_ids=[],
            )
            session.add_all([msg, ent])
            session.commit()
            case_id = case.id
            msg_id = msg.id
            ent_id = ent.id

        worker_count = 8
        barrier = threading.Barrier(worker_count)
        returned_ids: list[str] = []
        errors: list[Exception] = []
        lock = threading.Lock()

        def _link_worker() -> None:
            try:
                with Session(self.engine) as thread_session:
                    ent_row = thread_session.get(Entity, ent_id)
                    msg_row = thread_session.get(Message, msg_id)
                    barrier.wait(timeout=10)
                    link = add_entity_message_link(
                        thread_session, entity=ent_row, message=msg_row
                    )
                    thread_session.commit()
                    with lock:
                        returned_ids.append(link.id)
            except Exception as exc:  # pragma: no cover
                with lock:
                    errors.append(exc)

        threads = [threading.Thread(target=_link_worker) for _ in range(worker_count)]
        for t in threads:
            t.start()
        for t in threads:
            t.join(timeout=20)

        self.assertEqual(errors, [])
        self.assertEqual(len(returned_ids), worker_count)
        self.assertEqual(len(set(returned_ids)), 1)

        with Session(self.engine) as session:
            rows = session.exec(
                select(EntityMessage).where(
                    EntityMessage.case_id == case_id,
                    EntityMessage.entity_id == ent_id,
                    EntityMessage.message_id == msg_id,
                )
            ).all()
            self.assertEqual(len(rows), 1)

    def test_06_intelligence_engine_for_update_and_timeline_postgres(self) -> None:
        self.executed_sql.clear()
        with Session(self.engine) as session:
            case = Case(case_number="KAAVAL-2098-100", title="PG_INTEL_CASE")
            session.add(case)
            session.flush()
            ev = EvidenceFile(
                case_id=case.id,
                original_filename="pg_intel.txt",
                stored_path="/tmp/pg_intel.txt",
                file_type="txt",
                sha256_hash="c" * 64,
            )
            session.add(ev)
            session.flush()
            ts = datetime(2026, 5, 15, 9, 0, tzinfo=timezone.utc)
            session.add_all(
                [
                    Message(
                        case_id=case.id,
                        evidence_file_id=ev.id,
                        source="whatsapp",
                        sender="ContactPG",
                        timestamp=ts,
                        content="Amma ariyanda, delete this chat",
                    ),
                    Message(
                        case_id=case.id,
                        evidence_file_id=ev.id,
                        source="whatsapp",
                        sender="PeerPG",
                        timestamp=ts,
                        content="Okay",
                    ),
                ]
            )
            job = enqueue(session, job_type=JobType.ANALYZE_CASE, case_id=case.id, payload={})
            job_id = job.id
            case_id = case.id
            ev_id = ev.id
            session.commit()

        with Session(self.engine) as session:
            done_job = run_once(session)
            self.assertIsNotNone(done_job)
            self.assertEqual(done_job.id, job_id)
            self.assertEqual(done_job.status, JobStatus.DONE)
            self.assertEqual(done_job.result_status, "completed")

            self.assertTrue(
                any("evidence_files" in sql and "FOR UPDATE" in sql for sql in self.executed_sql),
                "Expected PostgreSQL SELECT ... FOR UPDATE on evidence_files during intelligence analysis",
            )

            inds = session.exec(select(Indicator).where(Indicator.case_id == case_id)).all()
            self.assertEqual(len(inds), 1)
            ind = inds[0]
            self.assertEqual(ind.indicator_type, "secrecy_request")
            self.assertEqual(ind.evidence_file_id, ev_id)
            self.assertEqual(ind.priority, PriorityLevel.MEDIUM)

            # Mark reviewed & re-run idempotently on PostgreSQL
            ind.review_status = "accepted"
            ind.priority = PriorityLevel.LOW
            ind.priority_overridden = True
            session.add(ind)
            session.commit()

            stats = analyze_case_intelligence(session, case_id)
            self.assertEqual(stats["findings_total"], 1)
            session.refresh(ind)
            self.assertEqual(ind.review_status, "accepted")
            self.assertEqual(ind.priority, PriorityLevel.LOW)
            self.assertEqual(
                len(
                    session.exec(
                        select(TimelineEvent).where(TimelineEvent.case_id == case_id)
                    ).all()
                ),
                1,
            )

    def test_07_concurrent_finding_review_for_update_postgres(self) -> None:
        def _pg_session():
            with Session(self.engine) as session:
                yield session

        prev_override = app.dependency_overrides.get(get_session)
        app.dependency_overrides[get_session] = _pg_session
        try:
            client = TestClient(app)
            login_resp = client.post(
                "/api/v1/auth/login",
                json={"email": "pg.cases@example.org", "password": "pg-cases-123"},
            )
            self.assertEqual(login_resp.status_code, 200)
            headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

            case_id = client.post(
                "/api/v1/cases/",
                json={"title": "PG_CONCURRENT_REVIEW_CASE"},
                headers=headers,
            ).json()["id"]

            with Session(self.engine) as session:
                ev = EvidenceFile(
                    case_id=case_id,
                    original_filename="pg_review.txt",
                    stored_path="/tmp/pg_review.txt",
                    file_type="txt",
                    sha256_hash="b" * 64,
                )
                session.add(ev)
                session.flush()
                ts = datetime(2026, 5, 16, 10, 0, tzinfo=timezone.utc)
                session.add_all(
                    [
                        Message(
                            case_id=case_id,
                            evidence_file_id=ev.id,
                            source="whatsapp",
                            sender="ContactRace",
                            timestamp=ts,
                            content="Keep this secret and delete our chat right now",
                        ),
                        Message(
                            case_id=case_id,
                            evidence_file_id=ev.id,
                            source="whatsapp",
                            sender="PeerRace",
                            timestamp=ts,
                            content="Why",
                        ),
                    ]
                )
                session.flush()
                analyze_case_intelligence(session, case_id)
                session.commit()

            list_resp = client.get(
                f"/api/v1/cases/{case_id}/findings",
                headers=headers,
            )
            self.assertEqual(list_resp.status_code, 200)
            finding_id = list_resp.json()["items"][0]["id"]

            self.executed_sql.clear()
            worker_count = 6
            barrier = threading.Barrier(worker_count)
            results: list[tuple[int, int, str]] = []
            errors: list[Exception] = []
            lock = threading.Lock()

            def _review_worker(idx: int) -> None:
                try:
                    t_client = TestClient(app)
                    barrier.wait(timeout=10)
                    resp = t_client.post(
                        f"/api/v1/cases/{case_id}/findings/{finding_id}/review",
                        json={
                            "status": "accepted" if idx % 2 == 0 else "rejected",
                            "notes": f"Concurrent reviewer {idx}",
                            "expected_status": "pending",
                        },
                        headers=headers,
                    )
                    with lock:
                        results.append(
                            (idx, resp.status_code, resp.json().get("review_status", ""))
                        )
                except Exception as exc:  # pragma: no cover - asserted empty
                    with lock:
                        errors.append(exc)

            threads = [
                threading.Thread(target=_review_worker, args=(i,))
                for i in range(worker_count)
            ]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=20)

            self.assertEqual(errors, [])
            winners = [r for r in results if r[1] == 200]
            conflicts = [r for r in results if r[1] == 409]
            self.assertEqual(len(winners), 1)
            self.assertEqual(len(conflicts), worker_count - 1)
            winning_status = winners[0][2]
            self.assertIn(winning_status, {"accepted", "rejected"})

            self.assertTrue(
                any(
                    "indicators" in sql and "FOR UPDATE" in sql
                    for sql in self.executed_sql
                ),
                "Expected PostgreSQL SELECT ... FOR UPDATE on indicators during finding review",
            )

            with Session(self.engine) as session:
                ind = session.get(Indicator, finding_id)
                self.assertIsNotNone(ind)
                self.assertEqual(ind.review_status, winning_status)
                review_rows = session.exec(
                    select(FindingReview).where(FindingReview.indicator_id == finding_id)
                ).all()
                self.assertEqual(len(review_rows), 1)
                self.assertEqual(review_rows[0].new_status, winning_status)
                audit_rows = session.exec(
                    select(AuditLog).where(
                        AuditLog.case_id == case_id,
                        AuditLog.target_id == finding_id,
                        AuditLog.action == "FINDING_REVIEW",
                    )
                ).all()
                self.assertEqual(len(audit_rows), 1)
        finally:
            if prev_override is None:
                app.dependency_overrides.pop(get_session, None)
            else:
                app.dependency_overrides[get_session] = prev_override


if __name__ == "__main__":
    unittest.main()
