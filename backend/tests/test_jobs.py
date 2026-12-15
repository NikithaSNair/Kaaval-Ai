import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.core.config import settings
from app.core.database import get_session
from app.core.security import hash_password
from app.main import app
from app.models.database import Case, Entity, EvidenceFile, Job, JobStatus, JobType, Message, User, UserRole
from app.services.jobs import claim_ready, enqueue
from app.worker import run_once
from sqlmodel import select


class JobQueueTests(unittest.TestCase):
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
                email="worker@example.org",
                password_hash=hash_password("worker-pass-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            session.add(user)
            session.commit()

        self.client = TestClient(app)
        login_resp = self.client.post(
            "/api/v1/auth/login",
            json={"email": "worker@example.org", "password": "worker-pass-123"},
        )
        self.assertEqual(login_resp.status_code, 200)
        self.headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

        case_resp = self.client.post(
            "/api/v1/cases/",
            json={"title": "JOBS_CASE"},
            headers=self.headers,
        )
        self.assertEqual(case_resp.status_code, 201)
        self.case_id = case_resp.json()["id"]

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.data_dir_patcher.stop()
        self.temp_dir.cleanup()

    def test_claim_ready_fifo_and_worker_stub_done(self) -> None:
        with Session(self.engine) as session:
            first = enqueue(
                session,
                job_type=JobType.EXTRACT,
                case_id=self.case_id,
                payload={"evidence_id": "ev-1"},
            )
            first.created_at = datetime.now(timezone.utc) - timedelta(seconds=10)
            session.add(first)
            session.commit()

            second = enqueue(
                session,
                job_type=JobType.ANALYZE_CASE,
                case_id=self.case_id,
                payload={"step": "all"},
            )

            claimed = claim_ready(session)
            self.assertIsNotNone(claimed)
            self.assertEqual(claimed.id, first.id)
            self.assertEqual(claimed.status, JobStatus.RUNNING)
            self.assertEqual(claimed.attempts, 1)
            self.assertIsNotNone(claimed.claimed_at)

            processed = run_once(session)
            self.assertIsNotNone(processed)
            self.assertEqual(processed.id, second.id)
            self.assertEqual(processed.status, JobStatus.DONE)
            self.assertEqual(processed.attempts, 1)

            self.assertIsNone(claim_ready(session))

    def test_worker_retries_up_to_max_attempts_then_fails(self) -> None:
        def _boom(session: Session, job: Job) -> None:
            raise RuntimeError("transient worker error")

        with Session(self.engine) as session:
            job = enqueue(
                session,
                job_type=JobType.EXTRACT,
                case_id=self.case_id,
                payload={"evidence_id": "ev-retry"},
            )
            custom_handlers = {JobType.EXTRACT.value: _boom}

            res1 = run_once(session, handlers=custom_handlers)
            self.assertEqual(res1.status, JobStatus.RETRY)
            self.assertEqual(res1.attempts, 1)
            self.assertIn("RuntimeError", res1.error)

            res2 = run_once(session, handlers=custom_handlers)
            self.assertEqual(res2.status, JobStatus.RETRY)
            self.assertEqual(res2.attempts, 2)

            res3 = run_once(session, handlers=custom_handlers)
            self.assertEqual(res3.status, JobStatus.FAILED)
            self.assertEqual(res3.attempts, 3)
            self.assertEqual(res3.id, job.id)

            self.assertIsNone(claim_ready(session))

    def test_upload_enqueues_extract_and_analyze_case_endpoint(self) -> None:
        upload_resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("notes.txt", b"MSG_TRUST_01 queued extract", "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(upload_resp.status_code, 201)
        evidence_id = upload_resp.json()["evidence_id"]

        analyze_resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/analyze",
            headers=self.headers,
        )
        self.assertEqual(analyze_resp.status_code, 202)
        self.assertEqual(analyze_resp.json()["type"], "ANALYZE_CASE")
        self.assertEqual(analyze_resp.json()["status"], "queued")

        jobs_resp = self.client.get(
            f"/api/v1/cases/{self.case_id}/jobs",
            headers=self.headers,
        )
        self.assertEqual(jobs_resp.status_code, 200)
        jobs = jobs_resp.json()
        types = {job["type"] for job in jobs}
        self.assertEqual(types, {"EXTRACT", "ANALYZE_CASE"})
        extract_job = next(job for job in jobs if job["type"] == "EXTRACT")
        self.assertEqual(extract_job["payload"]["evidence_id"], evidence_id)

    def test_extract_missing_or_invalid_evidence_fails_not_done(self) -> None:
        with Session(self.engine) as session:
            empty_payload_job = enqueue(
                session,
                job_type=JobType.EXTRACT,
                case_id=self.case_id,
                payload={},
            )
            res_empty = run_once(session)
            self.assertIsNotNone(res_empty)
            self.assertEqual(res_empty.id, empty_payload_job.id)
            self.assertEqual(res_empty.status, JobStatus.FAILED)
            self.assertEqual(res_empty.result_status, "missing_evidence")

            missing_row_job = enqueue(
                session,
                job_type=JobType.EXTRACT,
                case_id=self.case_id,
                payload={"evidence_id": "nonexistent-evidence"},
            )
            res_missing = run_once(session)
            self.assertIsNotNone(res_missing)
            self.assertEqual(res_missing.id, missing_row_job.id)
            self.assertEqual(res_missing.status, JobStatus.FAILED)
            self.assertEqual(res_missing.result_status, "missing_evidence")

            missing_blob_ev = EvidenceFile(
                case_id=self.case_id,
                original_filename="vanished.txt",
                stored_path=os.path.join(self.temp_dir.name, "missing_blob.txt"),
                file_type="txt",
                sha256_hash="a" * 64,
                processing_status="pending",
            )
            session.add(missing_blob_ev)
            session.commit()
            session.refresh(missing_blob_ev)

            missing_blob_job = enqueue(
                session,
                job_type=JobType.EXTRACT,
                case_id=self.case_id,
                payload={"evidence_id": missing_blob_ev.id},
            )
            res_blob = run_once(session)
            self.assertEqual(res_blob.id, missing_blob_job.id)
            self.assertEqual(res_blob.status, JobStatus.FAILED)
            self.assertEqual(res_blob.result_status, "missing_evidence_file")
            self.assertEqual(
                session.get(EvidenceFile, missing_blob_ev.id).processing_status,
                "missing_evidence_file",
            )

            other_case = Case(case_number="KAAVAL-2099-999", title="OTHER")
            session.add(other_case)
            session.commit()
            session.refresh(other_case)

            blob_path = os.path.join(self.temp_dir.name, "real_blob.bin")
            with open(blob_path, "wb") as f:
                f.write(b"%PDF-1.4 dummy")

            mismatch_ev = EvidenceFile(
                case_id=other_case.id,
                original_filename="other.txt",
                stored_path=blob_path,
                file_type="txt",
                sha256_hash="b" * 64,
                processing_status="pending",
            )
            unsupported_ev = EvidenceFile(
                case_id=self.case_id,
                original_filename="doc.pdf",
                stored_path=blob_path,
                file_type="pdf",
                sha256_hash="c" * 64,
                processing_status="pending",
            )
            session.add(mismatch_ev)
            session.add(unsupported_ev)
            session.commit()
            session.refresh(mismatch_ev)
            session.refresh(unsupported_ev)

            mismatch_job = enqueue(
                session,
                job_type=JobType.EXTRACT,
                case_id=self.case_id,
                payload={"evidence_id": mismatch_ev.id},
            )
            res_mismatch = run_once(session)
            self.assertEqual(res_mismatch.id, mismatch_job.id)
            self.assertEqual(res_mismatch.status, JobStatus.FAILED)
            self.assertEqual(res_mismatch.result_status, "invalid_evidence")
            # Cross-case evidence row must NOT be mutated by mismatched job
            self.assertEqual(
                session.get(EvidenceFile, mismatch_ev.id).processing_status,
                "pending",
            )

            unsupported_job = enqueue(
                session,
                job_type=JobType.EXTRACT,
                case_id=self.case_id,
                payload={"evidence_id": unsupported_ev.id},
            )
            res_unsup = run_once(session)
            self.assertEqual(res_unsup.id, unsupported_job.id)
            self.assertEqual(res_unsup.status, JobStatus.FAILED)
            self.assertEqual(res_unsup.result_status, "unsupported_file_type")
            self.assertEqual(
                session.get(EvidenceFile, unsupported_ev.id).processing_status,
                "unsupported_file_type",
            )

    def test_extract_transient_failure_exhausts_retries_and_marks_evidence_failed(self) -> None:
        upload_resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("retry_chat.txt", b"04/05/2026, 10:00 - Sam: hello\n", "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(upload_resp.status_code, 201)
        evidence_id = upload_resp.json()["evidence_id"]

        with patch(
            "app.worker.extract_whatsapp_file",
            side_effect=RuntimeError("transient extractor error"),
        ):
            with Session(self.engine) as session:
                res1 = run_once(session)
                self.assertEqual(res1.status, JobStatus.RETRY)
                self.assertEqual(res1.attempts, 1)
                self.assertEqual(session.get(EvidenceFile, evidence_id).processing_status, "pending")

                res2 = run_once(session)
                self.assertEqual(res2.status, JobStatus.RETRY)
                self.assertEqual(res2.attempts, 2)
                self.assertEqual(session.get(EvidenceFile, evidence_id).processing_status, "pending")

                res3 = run_once(session)
                self.assertEqual(res3.status, JobStatus.FAILED)
                self.assertEqual(res3.attempts, 3)
                self.assertEqual(res3.result_status, "failed")
                self.assertEqual(session.get(EvidenceFile, evidence_id).processing_status, "failed")

        jobs_resp = self.client.get(
            f"/api/v1/cases/{self.case_id}/jobs",
            headers=self.headers,
        )
        self.assertEqual(jobs_resp.status_code, 200)
        job_item = jobs_resp.json()[0]
        self.assertEqual(job_item["status"], "failed")
        self.assertEqual(job_item["result_status"], "failed")
        self.assertEqual(job_item["status_detail"]["code"], "failed")


if __name__ == "__main__":
    unittest.main()
