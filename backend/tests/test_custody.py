import os
import tempfile
import threading
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.core.config import settings
from app.core.database import get_session
from app.core.security import generate_totp_code, generate_totp_secret, hash_password
from app.main import app
from app.models.database import AuditLog, Case, CaseMember, CustodyEvent, EvidenceFile, User, UserRole
from app.services.custody import (
    GENESIS_PREV_HASH,
    CustodyConcurrencyError,
    append_custody,
    audit,
    verify_custody_chain,
)


class CustodyTests(unittest.TestCase):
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
            self.investigator = User(
                email="custody@example.org",
                password_hash=hash_password("custody-pass-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            self.other_investigator = User(
                email="custody.other@example.org",
                password_hash=hash_password("other-custody-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            self.viewer_user = User(
                email="custody.viewer@example.org",
                password_hash=hash_password("viewer-custody-123"),
                role=UserRole.VIEWER,
                active=True,
            )
            self.admin_secret = generate_totp_secret()
            self.admin_nonmember = User(
                email="custody.admin@example.org",
                password_hash=hash_password("admin-custody-123"),
                role=UserRole.ADMIN,
                totp_secret=self.admin_secret,
                mfa_enabled=True,
                active=True,
            )
            session.add(self.investigator)
            session.add(self.other_investigator)
            session.add(self.viewer_user)
            session.add(self.admin_nonmember)
            session.commit()
            session.refresh(self.investigator)
            session.refresh(self.other_investigator)
            session.refresh(self.viewer_user)
            session.refresh(self.admin_nonmember)

        self.client = TestClient(app)
        login_resp = self.client.post(
            "/api/v1/auth/login",
            json={"email": "custody@example.org", "password": "custody-pass-123"},
        )
        self.assertEqual(login_resp.status_code, 200)
        self.headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

        case_resp = self.client.post(
            "/api/v1/cases/",
            json={"title": "CUSTODY_CASE"},
            headers=self.headers,
        )
        self.assertEqual(case_resp.status_code, 201)
        self.case_id = case_resp.json()["id"]

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.data_dir_patcher.stop()
        self.temp_dir.cleanup()

    def test_valid_custody_chain_verifies(self) -> None:
        upload = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("msg.txt", b"MSG_TRUST_01 custody fixture", "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(upload.status_code, 201)
        evidence_id = upload.json()["evidence_id"]

        with Session(self.engine) as session:
            append_custody(
                session,
                evidence_id=evidence_id,
                action="HASH_CHECKED",
                actor_id=self.investigator.id,
                details={"step": "verify_01"},
            )

        chain_resp = self.client.get(
            f"/api/v1/evidence/{evidence_id}/custody",
            headers=self.headers,
        )
        self.assertEqual(chain_resp.status_code, 200)
        events = chain_resp.json()
        self.assertEqual(len(events), 2)
        self.assertEqual(events[0]["action"], "SUBMIT_NEW")
        self.assertEqual(events[0]["prev_hash"], GENESIS_PREV_HASH)
        self.assertEqual(events[1]["action"], "HASH_CHECKED")
        self.assertEqual(events[1]["prev_hash"], events[0]["event_hash"])

        verify_resp = self.client.get(
            f"/api/v1/evidence/{evidence_id}/custody/verify",
            headers=self.headers,
        )
        self.assertEqual(verify_resp.status_code, 200)
        verify_body = verify_resp.json()
        self.assertTrue(verify_body["valid"])
        self.assertEqual(verify_body["event_count"], 2)
        self.assertEqual(verify_body["head_hash"], events[1]["event_hash"])

    def test_duplicate_upload_records_submit_duplicate_link(self) -> None:
        payload = b"MSG_TRUST_02 duplicate custody"
        first = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("a.txt", payload, "text/plain")},
            headers=self.headers,
        )
        second = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("b.txt", payload, "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        dup_id = second.json()["evidence_id"]

        chain_resp = self.client.get(
            f"/api/v1/evidence/{dup_id}/custody",
            headers=self.headers,
        )
        self.assertEqual(chain_resp.status_code, 200)
        self.assertEqual(chain_resp.json()[0]["action"], "SUBMIT_DUPLICATE_LINK")

        with Session(self.engine) as session:
            audit_rows = session.exec(
                select(AuditLog).where(
                    AuditLog.target_id == dup_id,
                    AuditLog.action == "SUBMIT_DUPLICATE_LINK",
                )
            ).all()
            self.assertEqual(len(audit_rows), 1)

        verify_resp = self.client.get(
            f"/api/v1/evidence/{dup_id}/custody/verify",
            headers=self.headers,
        )
        self.assertTrue(verify_resp.json()["valid"])

    def test_tampered_event_field_fails_verification(self) -> None:
        upload = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("msg.txt", b"MSG_TRUST_03 tamper test", "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(upload.status_code, 201)
        evidence_id = upload.json()["evidence_id"]

        with Session(self.engine) as session:
            second = append_custody(
                session,
                evidence_id=evidence_id,
                action="METADATA_TAGGED",
                actor_id=self.investigator.id,
                details={"tag": "initial"},
            )
            first = session.exec(
                select(CustodyEvent).where(
                    CustodyEvent.evidence_id == evidence_id,
                    CustodyEvent.seq == 1,
                )
            ).one()
            first.action = "TAMPERED_ACTION"
            session.add(first)
            session.commit()
            first_id = first.id
            self.assertIsNotNone(second.id)

        verify_resp = self.client.get(
            f"/api/v1/evidence/{evidence_id}/custody/verify",
            headers=self.headers,
        )
        self.assertEqual(verify_resp.status_code, 200)
        body = verify_resp.json()
        self.assertFalse(body["valid"])
        self.assertEqual(body["failed_event_id"], first_id)
        self.assertEqual(body["failed_seq"], 1)

    def _auth_headers(
        self, email: str, password: str, totp_secret: str | None = None
    ) -> dict[str, str]:
        resp = self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        if body.get("mfa_required"):
            self.assertIsNotNone(totp_secret)
            mfa_resp = self.client.post(
                "/api/v1/auth/mfa/verify",
                json={
                    "challenge_token": body["challenge_token"],
                    "otp": generate_totp_code(totp_secret),
                },
            )
            self.assertEqual(mfa_resp.status_code, 200)
            return {"Authorization": f"Bearer {mfa_resp.json()['access_token']}"}
        return {"Authorization": f"Bearer {body['access_token']}"}

    def test_cross_user_and_role_custody_authorization(self) -> None:
        upload = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("authz.txt", b"MSG_TRUST_04 custody authz", "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(upload.status_code, 201)
        evidence_id = upload.json()["evidence_id"]

        # Unauthenticated requests rejected
        self.assertEqual(
            self.client.get(f"/api/v1/evidence/{evidence_id}/custody").status_code,
            401,
        )
        self.assertEqual(
            self.client.get(f"/api/v1/evidence/{evidence_id}/custody/verify").status_code,
            401,
        )

        # Non-member investigator and non-member admin denied custody access
        for email, pw, secret in (
            ("custody.other@example.org", "other-custody-123", None),
            ("custody.admin@example.org", "admin-custody-123", self.admin_secret),
        ):
            headers = self._auth_headers(email, pw, secret)
            self.assertEqual(
                self.client.get(
                    f"/api/v1/evidence/{evidence_id}/custody",
                    headers=headers,
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.get(
                    f"/api/v1/evidence/{evidence_id}/custody/verify",
                    headers=headers,
                ).status_code,
                403,
            )

        # Viewer case member can inspect and verify custody chain
        with Session(self.engine) as session:
            session.add(
                CaseMember(
                    case_id=self.case_id,
                    user_id=self.viewer_user.id,
                    role=UserRole.VIEWER,
                )
            )
            session.commit()

        viewer_headers = self._auth_headers("custody.viewer@example.org", "viewer-custody-123")
        self.assertEqual(
            self.client.get(
                f"/api/v1/evidence/{evidence_id}/custody",
                headers=viewer_headers,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/evidence/{evidence_id}/custody/verify",
                headers=viewer_headers,
            ).status_code,
            200,
        )

        # Nonexistent evidence ID returns 404
        self.assertEqual(
            self.client.get(
                "/api/v1/evidence/nonexistent-evidence-id/custody",
                headers=self.headers,
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                "/api/v1/evidence/nonexistent-evidence-id/custody/verify",
                headers=self.headers,
            ).status_code,
            404,
        )

    def test_duplicate_custody_seq_rejected_by_unique_constraint(self) -> None:
        upload = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("uniq.txt", b"MSG_TRUST_05 unique seq", "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(upload.status_code, 201)
        evidence_id = upload.json()["evidence_id"]

        with Session(self.engine) as session:
            duplicate = CustodyEvent(
                evidence_id=evidence_id,
                seq=1,
                action="FORK_ATTEMPT",
                actor_id=self.investigator.id,
                details={},
                prev_hash=GENESIS_PREV_HASH,
                event_hash="f" * 64,
            )
            session.add(duplicate)
            with self.assertRaises(IntegrityError):
                session.commit()
            session.rollback()

    def test_concurrent_append_custody_preserves_chain(self) -> None:
        # 1. Simulate a concurrent commit winning seq=2 mid-flight: append_custody retries as seq=3.
        upload = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("race.txt", b"MSG_TRUST_06 race test", "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(upload.status_code, 201)
        evidence_id = upload.json()["evidence_id"]

        injected = False
        orig_commit = Session.commit

        def _racy_commit(sess):
            nonlocal injected
            if not injected and any(isinstance(obj, CustodyEvent) for obj in sess.new):
                injected = True
                with Session(self.engine) as rival_session:
                    append_custody(
                        rival_session,
                        evidence_id=evidence_id,
                        action="RIVAL_EVENT",
                        actor_id=self.investigator.id,
                        details={"winner": True},
                    )
            return orig_commit(sess)

        with Session(self.engine) as session:
            with patch.object(Session, "commit", _racy_commit):
                retried = append_custody(
                    session,
                    evidence_id=evidence_id,
                    action="LOCAL_EVENT",
                    actor_id=self.investigator.id,
                    details={"retried": True},
                )
            self.assertTrue(injected)
            self.assertEqual(retried.seq, 3)
            result = verify_custody_chain(session, evidence_id)
            self.assertTrue(result["valid"])
            self.assertEqual(result["event_count"], 3)

        # 2. Multi-threaded file-backed SQLite concurrency test
        db_path = Path(self.temp_dir.name) / "concurrent_custody.sqlite3"
        concurrent_engine = create_engine(
            f"sqlite:///{db_path}",
            connect_args={"check_same_thread": False, "timeout": 30},
        )
        SQLModel.metadata.create_all(concurrent_engine)
        try:
            with Session(concurrent_engine) as session:
                user = User(
                    email="mt.custody@example.org",
                    password_hash=hash_password("mt-pass-123"),
                    role=UserRole.INVESTIGATOR,
                    active=True,
                )
                case = Case(case_number="KAAVAL-2099-001", title="MT_CASE")
                session.add(user)
                session.add(case)
                session.flush()
                ev = EvidenceFile(
                    case_id=case.id,
                    original_filename="mt.txt",
                    stored_path=str(Path(self.temp_dir.name) / "mt.txt"),
                    file_type="txt",
                    sha256_hash="d" * 64,
                )
                session.add(ev)
                session.commit()
                ev_id = ev.id
                actor_id = user.id

            worker_count = 6
            barrier = threading.Barrier(worker_count)
            errors: list[Exception] = []

            def _worker(idx: int) -> None:
                try:
                    barrier.wait(timeout=5)
                    with Session(concurrent_engine) as thread_session:
                        append_custody(
                            thread_session,
                            evidence_id=ev_id,
                            action=f"THREAD_EVENT_{idx}",
                            actor_id=actor_id,
                            details={"idx": idx},
                        )
                except Exception as exc:  # pragma: no cover - surfaced in assertion
                    errors.append(exc)

            threads = [threading.Thread(target=_worker, args=(i,)) for i in range(worker_count)]
            for t in threads:
                t.start()
            for t in threads:
                t.join(timeout=10)

            self.assertEqual(errors, [])
            with Session(concurrent_engine) as session:
                verification = verify_custody_chain(session, ev_id)
                self.assertTrue(verification["valid"])
                self.assertEqual(verification["event_count"], worker_count)
                seqs = [
                    row.seq
                    for row in session.exec(
                        select(CustodyEvent)
                        .where(CustodyEvent.evidence_id == ev_id)
                        .order_by(CustodyEvent.seq.asc())
                    ).all()
                ]
                self.assertEqual(seqs, list(range(1, worker_count + 1)))
        finally:
            concurrent_engine.dispose()

    def test_append_custody_commit_false_atomicity_and_conflict_handling(self) -> None:
        upload = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("commit_false.txt", b"MSG_TRUST_07 commit false", "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(upload.status_code, 201)
        evidence_id = upload.json()["evidence_id"]

        # 1. commit=False success preserves atomicity with companion AuditLog in caller's transaction
        with Session(self.engine) as session:
            audit(
                session,
                actor_id=self.investigator.id,
                case_id=self.case_id,
                action="CUSTOM_STEP_2",
                target_type="evidence_file",
                target_id=evidence_id,
                commit=False,
            )
            ev2 = append_custody(
                session,
                evidence_id=evidence_id,
                action="CUSTOM_STEP_2",
                actor_id=self.investigator.id,
                details={"atomic": True},
                commit=False,
            )
            self.assertEqual(ev2.seq, 2)
            session.commit()

        # 2. On SQLite (non-READ-COMMITTED), commit=False conflict inside outer txn fails fast
        #    with CustodyConcurrencyError (no stale-snapshot retry loop), and rollback preserves atomicity.
        with Session(self.engine) as session:
            audit(
                session,
                actor_id=self.investigator.id,
                case_id=self.case_id,
                action="ATOMIC_STEP_3",
                target_type="evidence_file",
                target_id=evidence_id,
                commit=False,
            )
            orig_flush = Session.flush
            flush_calls = {"count": 0}
            seq_conflict = IntegrityError(
                "INSERT INTO custody_events",
                {},
                Exception("UNIQUE constraint failed: custody_events.evidence_id, custody_events.seq"),
            )

            def _conflict_on_flush(sess, objects=None):
                if any(isinstance(obj, CustodyEvent) for obj in sess.new):
                    flush_calls["count"] += 1
                    raise seq_conflict
                return orig_flush(sess, objects)

            with patch.object(Session, "flush", _conflict_on_flush):
                with self.assertRaises(CustodyConcurrencyError):
                    append_custody(
                        session,
                        evidence_id=evidence_id,
                        action="ATOMIC_STEP_3",
                        actor_id=self.investigator.id,
                        commit=False,
                    )
            # Failed immediately on attempt 1 rather than looping against SQLite's snapshot
            self.assertEqual(flush_calls["count"], 1)
            session.rollback()

            # Companion audit log from rolled-back txn was NOT persisted (atomicity preserved)
            self.assertEqual(
                session.exec(
                    select(AuditLog).where(
                        AuditLog.target_id == evidence_id,
                        AuditLog.action == "ATOMIC_STEP_3",
                    )
                ).all(),
                [],
            )

            # Retrying the owning transaction cleanly succeeds with seq=3
            audit(
                session,
                actor_id=self.investigator.id,
                case_id=self.case_id,
                action="ATOMIC_STEP_3",
                target_type="evidence_file",
                target_id=evidence_id,
                commit=False,
            )
            ev3 = append_custody(
                session,
                evidence_id=evidence_id,
                action="ATOMIC_STEP_3",
                actor_id=self.investigator.id,
                commit=False,
            )
            session.commit()
            self.assertEqual(ev3.seq, 3)

            verified = verify_custody_chain(session, evidence_id)
            self.assertTrue(verified["valid"])
            self.assertEqual(verified["event_count"], 3)

        # 3. Simulated nested READ COMMITTED retry with commit=False preserves outer AuditLog
        with Session(self.engine) as session:
            audit(
                session,
                actor_id=self.investigator.id,
                case_id=self.case_id,
                action="NESTED_RETRY_STEP_4",
                target_type="evidence_file",
                target_id=evidence_id,
                commit=False,
            )
            orig_flush = Session.flush
            nested_calls = {"count": 0}

            def _nested_conflict_once(sess, objects=None):
                if any(isinstance(obj, CustodyEvent) for obj in sess.new):
                    nested_calls["count"] += 1
                    if nested_calls["count"] == 1:
                        raise IntegrityError(
                            "INSERT INTO custody_events",
                            {},
                            Exception("duplicate key value violates unique constraint uq_custody_event_evidence_seq"),
                        )
                return orig_flush(sess, objects)

            with (
                patch("app.services.custody._can_retry_in_nested_transaction", return_value=True),
                patch.object(Session, "flush", _nested_conflict_once),
            ):
                ev4_nested = append_custody(
                    session,
                    evidence_id=evidence_id,
                    action="NESTED_RETRY_STEP_4",
                    actor_id=self.investigator.id,
                    commit=False,
                )
            session.commit()
            self.assertEqual(nested_calls["count"], 2)
            self.assertEqual(ev4_nested.seq, 4)
            self.assertEqual(
                len(
                    session.exec(
                        select(AuditLog).where(
                            AuditLog.target_id == evidence_id,
                            AuditLog.action == "NESTED_RETRY_STEP_4",
                        )
                    ).all()
                ),
                1,
            )
            self.assertTrue(verify_custody_chain(session, evidence_id)["valid"])

    def test_custody_retry_exhaustion_and_non_seq_integrity_error_not_retried(self) -> None:
        upload = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("exhaust.txt", b"MSG_TRUST_08 retry exhaust", "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(upload.status_code, 201)
        evidence_id = upload.json()["evidence_id"]

        # 1. Persistent sequence collision exhausts retries and leaves chain intact
        with Session(self.engine) as session:
            seq_err = IntegrityError(
                "INSERT INTO custody_events",
                {},
                Exception("UNIQUE constraint failed: custody_events.evidence_id, custody_events.seq"),
            )
            with patch.object(Session, "commit", side_effect=seq_err) as mock_commit:
                with self.assertRaises(IntegrityError):
                    append_custody(
                        session,
                        evidence_id=evidence_id,
                        action="WILL_EXHAUST",
                        actor_id=self.investigator.id,
                    )
            self.assertEqual(mock_commit.call_count, 5)
            verified = verify_custody_chain(session, evidence_id)
            self.assertTrue(verified["valid"])
            self.assertEqual(verified["event_count"], 1)

        # 2. Unrelated IntegrityError (e.g., FK/NOT NULL) fails immediately without retrying
        with Session(self.engine) as session:
            fk_err = IntegrityError(
                "INSERT INTO custody_events",
                {},
                Exception("FOREIGN KEY constraint failed"),
            )
            with patch.object(Session, "commit", side_effect=fk_err) as mock_commit:
                with self.assertRaises(IntegrityError):
                    append_custody(
                        session,
                        evidence_id=evidence_id,
                        action="BAD_FK",
                        actor_id="nonexistent-actor",
                    )
            self.assertEqual(mock_commit.call_count, 1)
            verified = verify_custody_chain(session, evidence_id)
            self.assertTrue(verified["valid"])
            self.assertEqual(verified["event_count"], 1)


if __name__ == "__main__":
    unittest.main()
