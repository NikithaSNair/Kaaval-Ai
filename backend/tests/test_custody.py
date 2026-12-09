import os
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.core.config import settings
from app.core.database import get_session
from app.core.security import hash_password
from app.main import app
from app.models.database import AuditLog, CustodyEvent, User, UserRole
from app.services.custody import GENESIS_PREV_HASH, append_custody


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
            session.add(self.investigator)
            session.commit()
            session.refresh(self.investigator)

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


if __name__ == "__main__":
    unittest.main()
