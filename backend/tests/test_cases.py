import os
import unittest
from datetime import datetime, timezone

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.core.database import get_session
from app.core.security import hash_password
from app.main import app
from app.models.database import CaseMember, User, UserRole


class CaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(self.engine)

        def _override_session():
            with Session(self.engine) as session:
                yield session

        app.dependency_overrides[get_session] = _override_session

        with Session(self.engine) as session:
            self.user_a = User(
                email="investigator.a@example.org",
                password_hash=hash_password("pass-a-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            self.user_b = User(
                email="investigator.b@example.org",
                password_hash=hash_password("pass-b-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            session.add(self.user_a)
            session.add(self.user_b)
            session.commit()
            session.refresh(self.user_a)
            session.refresh(self.user_b)

        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()

    def _auth_headers(self, email: str, password: str) -> dict[str, str]:
        resp = self.client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        )
        self.assertEqual(resp.status_code, 200)
        return {"Authorization": f"Bearer {resp.json()['access_token']}"}

    def test_create_case_defaults_and_auto_number(self) -> None:
        headers = self._auth_headers("investigator.a@example.org", "pass-a-123")
        year = datetime.now(timezone.utc).year

        resp1 = self.client.post(
            "/api/v1/cases/",
            json={"title": "CASE_ALPHA", "description": "MSG_TRUST_01"},
            headers=headers,
        )
        self.assertEqual(resp1.status_code, 201)
        body1 = resp1.json()
        self.assertEqual(body1["case_number"], f"KAAVAL-{year}-001")
        self.assertEqual(body1["data_class"], "unknown")
        self.assertEqual(body1["tz"], "Asia/Kolkata")
        self.assertEqual(
            body1["settings"],
            {
                "dateOrder": "dd/mm",
                "ocrLangs": "eng",
                "audioMaxSec": 300,
                "windowN": 10,
                "windowStep": 5,
            },
        )

        resp2 = self.client.post(
            "/api/v1/cases/",
            json={"title": "CASE_BETA", "data_class": "synthetic"},
            headers=headers,
        )
        self.assertEqual(resp2.status_code, 201)
        self.assertEqual(resp2.json()["case_number"], f"KAAVAL-{year}-002")
        self.assertEqual(resp2.json()["data_class"], "synthetic")

        with Session(self.engine) as session:
            members = session.exec(
                select(CaseMember).where(CaseMember.case_id == body1["id"])
            ).all()
            self.assertEqual(len(members), 1)
            self.assertEqual(members[0].user_id, self.user_a.id)

    def test_cases_require_auth(self) -> None:
        self.assertEqual(
            self.client.post("/api/v1/cases/", json={"title": "NO_AUTH"}).status_code,
            401,
        )
        self.assertEqual(self.client.get("/api/v1/cases/").status_code, 401)

    def test_list_and_get_member_case(self) -> None:
        headers = self._auth_headers("investigator.a@example.org", "pass-a-123")
        created = self.client.post(
            "/api/v1/cases/",
            json={"title": "CASE_MEMBER"},
            headers=headers,
        ).json()

        listed = self.client.get("/api/v1/cases/", headers=headers)
        self.assertEqual(listed.status_code, 200)
        self.assertEqual([c["id"] for c in listed.json()], [created["id"]])

        fetched = self.client.get(f"/api/v1/cases/{created['id']}", headers=headers)
        self.assertEqual(fetched.status_code, 200)
        self.assertEqual(fetched.json()["case_number"], created["case_number"])

    def test_cross_case_access_denied(self) -> None:
        headers_a = self._auth_headers("investigator.a@example.org", "pass-a-123")
        headers_b = self._auth_headers("investigator.b@example.org", "pass-b-123")

        case_a = self.client.post(
            "/api/v1/cases/",
            json={"title": "CASE_A_PRIVATE"},
            headers=headers_a,
        ).json()

        denied = self.client.get(f"/api/v1/cases/{case_a['id']}", headers=headers_b)
        self.assertEqual(denied.status_code, 403)

        list_b = self.client.get("/api/v1/cases/", headers=headers_b)
        self.assertEqual(list_b.status_code, 200)
        self.assertEqual(list_b.json(), [])


if __name__ == "__main__":
    unittest.main()
