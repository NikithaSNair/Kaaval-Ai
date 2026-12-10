import io
import os
import tempfile
import unittest
import zipfile
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.core.config import settings
from app.core.database import get_session
from app.core.security import hash_password
from app.main import app
from app.models.database import AuditLog, EvidenceFile, User, UserRole

MINIMAL_PNG = (
    b"\x89PNG\r\n\x1a\n"
    b"\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x02\x00\x00\x00\x90wS\xde"
    b"\x00\x00\x00\x0cIDATx\x9cc\xf8\xcf\xc0\x00\x00\x03\x01\x01\x00\x18\xdd\x8d\xb0"
    b"\x00\x00\x00\x00IEND\xaeB`\x82"
)


def _make_zip_bytes(entries: list[tuple[str, bytes]], compress: bool = True) -> bytes:
    buf = io.BytesIO()
    compression = zipfile.ZIP_DEFLATED if compress else zipfile.ZIP_STORED
    with zipfile.ZipFile(buf, "w", compression=compression) as zf:
        for name, data in entries:
            zf.writestr(name, data)
    return buf.getvalue()


class FileTypeAndSafeZipTests(unittest.TestCase):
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
                email="zipcheck@example.org",
                password_hash=hash_password("zipcheck-pass-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            session.add(user)
            session.commit()

        self.client = TestClient(app)
        login_resp = self.client.post(
            "/api/v1/auth/login",
            json={"email": "zipcheck@example.org", "password": "zipcheck-pass-123"},
        )
        self.assertEqual(login_resp.status_code, 200)
        self.headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

        case_resp = self.client.post(
            "/api/v1/cases/",
            json={"title": "ZIP_SAFETY_CASE"},
            headers=self.headers,
        )
        self.assertEqual(case_resp.status_code, 201)
        self.case_id = case_resp.json()["id"]

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.data_dir_patcher.stop()
        self.temp_dir.cleanup()

    def test_zip_bomb_rejected(self) -> None:
        bomb_zip = _make_zip_bytes([("bomb.txt", b"A" * 200_000)], compress=True)
        resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("bomb.zip", bomb_zip, "application/zip")},
            headers=self.headers,
        )
        self.assertEqual(resp.status_code, 413)

        with Session(self.engine) as session:
            self.assertEqual(
                session.exec(select(EvidenceFile).where(EvidenceFile.case_id == self.case_id)).all(),
                [],
            )
            audits = session.exec(
                select(AuditLog).where(
                    AuditLog.case_id == self.case_id,
                    AuditLog.action == "REJECT_UNSAFE_ZIP",
                )
            ).all()
            self.assertEqual(len(audits), 1)

    def test_zip_traversal_member_rejected(self) -> None:
        traversal_zip = _make_zip_bytes([("../escape.txt", b"MSG_TRUST_01")])
        resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("traversal.zip", traversal_zip, "application/zip")},
            headers=self.headers,
        )
        self.assertEqual(resp.status_code, 400)

        with Session(self.engine) as session:
            self.assertEqual(
                session.exec(select(EvidenceFile).where(EvidenceFile.case_id == self.case_id)).all(),
                [],
            )
            audits = session.exec(
                select(AuditLog).where(
                    AuditLog.case_id == self.case_id,
                    AuditLog.action == "REJECT_UNSAFE_ZIP",
                )
            ).all()
            self.assertEqual(len(audits), 1)

    def test_nested_zip_over_depth_rejected(self) -> None:
        deep_zip = _make_zip_bytes([("leaf.txt", b"MSG_TRUST_02 deep")])
        mid_zip = _make_zip_bytes([("deep.zip", deep_zip)])
        outer_zip = _make_zip_bytes([("mid.zip", mid_zip)])

        resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("outer.zip", outer_zip, "application/zip")},
            headers=self.headers,
        )
        self.assertEqual(resp.status_code, 400)

        with Session(self.engine) as session:
            self.assertEqual(
                session.exec(select(EvidenceFile).where(EvidenceFile.case_id == self.case_id)).all(),
                [],
            )
            audits = session.exec(
                select(AuditLog).where(
                    AuditLog.case_id == self.case_id,
                    AuditLog.action == "REJECT_UNSAFE_ZIP",
                )
            ).all()
            self.assertEqual(len(audits), 1)

    def test_valid_zip_ingests_members_with_parent_evidence_id(self) -> None:
        inner_zip = _make_zip_bytes([("shot.dat", MINIMAL_PNG)])
        bundle_zip = _make_zip_bytes(
            [
                ("chat.log", b"MSG_TRUST_03 neutral zip content"),
                ("nested.zip", inner_zip),
            ]
        )

        # Upload with misleading .bin extension; signature detection must identify zip/txt/png
        resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("bundle.bin", bundle_zip, "application/octet-stream")},
            headers=self.headers,
        )
        self.assertEqual(resp.status_code, 201)
        body = resp.json()
        self.assertEqual(body["file_type"], "zip")
        self.assertEqual(len(body["children"]), 3)

        by_name = {child["original_filename"]: child for child in body["children"]}
        self.assertEqual(by_name["chat.log"]["file_type"], "txt")
        self.assertEqual(by_name["chat.log"]["parent_evidence_id"], body["evidence_id"])
        self.assertEqual(by_name["nested.zip"]["file_type"], "zip")
        self.assertEqual(by_name["nested.zip"]["parent_evidence_id"], body["evidence_id"])
        self.assertEqual(by_name["shot.dat"]["file_type"], "png")
        self.assertEqual(
            by_name["shot.dat"]["parent_evidence_id"],
            by_name["nested.zip"]["evidence_id"],
        )

        verify_child = self.client.get(
            f"/api/v1/evidence/{by_name['shot.dat']['evidence_id']}/custody/verify",
            headers=self.headers,
        )
        self.assertEqual(verify_child.status_code, 200)
        self.assertTrue(verify_child.json()["valid"])


if __name__ == "__main__":
    unittest.main()
