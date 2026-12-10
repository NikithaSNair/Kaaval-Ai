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
from app.models.database import EvidenceFile, JobStatus, Message, User, UserRole
from app.services.extract.whatsapp import parse_whatsapp_text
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


if __name__ == "__main__":
    unittest.main()
