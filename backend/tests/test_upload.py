import hashlib
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.core.config import settings
from app.core.database import get_session
from app.core.security import generate_totp_code, generate_totp_secret, hash_password
from app.main import app
from app.models.database import CaseMember, EvidenceFile, User, UserRole


class UploadTests(unittest.TestCase):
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
                email="investigator@example.org",
                password_hash=hash_password("investigator-pass"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            self.other_investigator = User(
                email="other.inv@example.org",
                password_hash=hash_password("other-inv-pass"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            self.viewer_user = User(
                email="viewer.upload@example.org",
                password_hash=hash_password("viewer-upload-pass"),
                role=UserRole.VIEWER,
                active=True,
            )
            self.admin_secret = generate_totp_secret()
            self.admin_nonmember = User(
                email="admin.upload@example.org",
                password_hash=hash_password("admin-upload-pass"),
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
            json={
                "email": "investigator@example.org",
                "password": "investigator-pass",
            },
        )
        self.assertEqual(login_resp.status_code, 200)
        self.headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

        case_resp = self.client.post(
            "/api/v1/cases/",
            json={"title": "UPLOAD_CASE"},
            headers=self.headers,
        )
        self.assertEqual(case_resp.status_code, 201)
        self.case_id = case_resp.json()["id"]

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.data_dir_patcher.stop()
        self.temp_dir.cleanup()

    def test_upload_new_evidence(self) -> None:
        payload = b"MSG_TRUST_01 neutral fixture content\n"
        expected_hash = hashlib.sha256(payload).hexdigest()

        resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("chat_export.txt", payload, "text/plain")},
            data={"source_label": "whatsapp_export", "kind": "raw"},
            headers=self.headers,
        )
        self.assertEqual(resp.status_code, 201)
        body = resp.json()
        self.assertFalse(body["deduplicated"])
        self.assertEqual(body["sha256_hash"], expected_hash)
        self.assertEqual(body["file_size"], len(payload))
        self.assertEqual(body["original_filename"], "chat_export.txt")
        self.assertEqual(body["uploader_id"], self.investigator.id)
        self.assertEqual(body["source_label"], "whatsapp_export")
        self.assertEqual(body["kind"], "raw")

        expected_path = Path(self.temp_dir.name) / "evidence" / self.case_id / expected_hash
        self.assertEqual(Path(body["stored_path"]), expected_path)
        self.assertTrue(expected_path.is_file())
        self.assertEqual(expected_path.read_bytes(), payload)
        self.assertEqual(stat.S_IMODE(os.stat(expected_path).st_mode), 0o444)

    def test_upload_duplicate_evidence(self) -> None:
        payload = b"MSG_TRUST_02 duplicate check payload"
        expected_hash = hashlib.sha256(payload).hexdigest()

        first = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("first.txt", payload, "text/plain")},
            headers=self.headers,
        )
        second = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("second.txt", payload, "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(first.status_code, 201)
        self.assertEqual(second.status_code, 201)
        self.assertFalse(first.json()["deduplicated"])
        self.assertTrue(second.json()["deduplicated"])
        self.assertNotEqual(first.json()["evidence_id"], second.json()["evidence_id"])
        self.assertEqual(first.json()["stored_path"], second.json()["stored_path"])
        self.assertEqual(second.json()["sha256_hash"], expected_hash)

        with Session(self.engine) as session:
            rows = session.exec(
                select(EvidenceFile).where(
                    EvidenceFile.case_id == self.case_id,
                    EvidenceFile.sha256_hash == expected_hash,
                )
            ).all()
            self.assertEqual(len(rows), 2)

    def test_upload_oversize_rejected(self) -> None:
        oversize_payload = b"A" * (1024 * 1024 + 1)
        with patch.object(settings, "MAX_UPLOAD_MB", 1):
            resp = self.client.post(
                f"/api/v1/cases/{self.case_id}/evidence",
                files={"file": ("large.bin", oversize_payload, "application/octet-stream")},
                headers=self.headers,
            )
        self.assertEqual(resp.status_code, 413)

        case_dir = Path(self.temp_dir.name) / "evidence" / self.case_id
        if case_dir.exists():
            self.assertEqual(list(case_dir.iterdir()), [])

        with Session(self.engine) as session:
            rows = session.exec(
                select(EvidenceFile).where(EvidenceFile.case_id == self.case_id)
            ).all()
            self.assertEqual(rows, [])

    def test_upload_path_traversal_filename_ignored_for_path(self) -> None:
        payload = b"MSG_TRUST_03 path traversal safety"
        expected_hash = hashlib.sha256(payload).hexdigest()

        resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("../../etc/passwd", payload, "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(resp.status_code, 201)
        body = resp.json()
        self.assertEqual(body["original_filename"], "../../etc/passwd")

        expected_path = (Path(self.temp_dir.name) / "evidence" / self.case_id / expected_hash).resolve()
        stored_path = Path(body["stored_path"]).resolve()
        self.assertEqual(stored_path, expected_path)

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

    def test_upload_missing_case_404(self) -> None:
        resp = self.client.post(
            "/api/v1/cases/nonexistent-case-id/evidence",
            files={"file": ("note.txt", b"MSG_TRUST_04", "text/plain")},
            headers=self.headers,
        )
        self.assertEqual(resp.status_code, 404)

    def test_cross_user_and_role_evidence_authorization(self) -> None:
        # Unauthenticated requests rejected
        self.assertEqual(
            self.client.post(
                f"/api/v1/cases/{self.case_id}/evidence",
                files={"file": ("unauth.txt", b"MSG_TRUST_05", "text/plain")},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.client.get(f"/api/v1/cases/{self.case_id}/evidence").status_code,
            401,
        )

        # Non-member investigator and non-member admin denied upload & read
        for email, pw, secret in (
            ("other.inv@example.org", "other-inv-pass", None),
            ("admin.upload@example.org", "admin-upload-pass", self.admin_secret),
        ):
            headers = self._auth_headers(email, pw, secret)
            self.assertEqual(
                self.client.post(
                    f"/api/v1/cases/{self.case_id}/evidence",
                    files={"file": ("blocked.txt", b"MSG_TRUST_06", "text/plain")},
                    headers=headers,
                ).status_code,
                403,
            )
            self.assertEqual(
                self.client.get(
                    f"/api/v1/cases/{self.case_id}/evidence",
                    headers=headers,
                ).status_code,
                403,
            )

        # Viewer member can list evidence, but cannot upload new evidence
        with Session(self.engine) as session:
            session.add(
                CaseMember(
                    case_id=self.case_id,
                    user_id=self.viewer_user.id,
                    role=UserRole.VIEWER,
                )
            )
            session.commit()

        viewer_headers = self._auth_headers("viewer.upload@example.org", "viewer-upload-pass")
        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{self.case_id}/evidence",
                headers=viewer_headers,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/cases/{self.case_id}/evidence",
                files={"file": ("viewer.txt", b"MSG_TRUST_07", "text/plain")},
                headers=viewer_headers,
            ).status_code,
            403,
        )


if __name__ == "__main__":
    unittest.main()
