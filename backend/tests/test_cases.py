import os
import tempfile
import threading
import unittest
from datetime import datetime, timezone
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy.exc import IntegrityError
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.api.routes import cases as cases_routes
from app.core.database import get_session
from app.core.security import generate_totp_code, generate_totp_secret, hash_password
from app.main import app
from app.models.database import Case, CaseMember, User, UserRole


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
            self.viewer_user = User(
                email="viewer.c@example.org",
                password_hash=hash_password("pass-v-123"),
                role=UserRole.VIEWER,
                active=True,
            )
            self.admin_secret = generate_totp_secret()
            self.admin_nonmember = User(
                email="admin.d@example.org",
                password_hash=hash_password("pass-adm-123"),
                role=UserRole.ADMIN,
                totp_secret=self.admin_secret,
                mfa_enabled=True,
                active=True,
            )
            session.add(self.user_a)
            session.add(self.user_b)
            session.add(self.viewer_user)
            session.add(self.admin_nonmember)
            session.commit()
            session.refresh(self.user_a)
            session.refresh(self.user_b)
            session.refresh(self.viewer_user)
            session.refresh(self.admin_nonmember)

        self.client = TestClient(app)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()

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

        # Non-member investigator cannot read jobs or trigger analysis on case A
        self.assertEqual(
            self.client.get(f"/api/v1/cases/{case_a['id']}/jobs", headers=headers_b).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(f"/api/v1/cases/{case_a['id']}/analyze", headers=headers_b).status_code,
            403,
        )

        # Even a system admin who is not a CaseMember cannot access case A
        headers_admin = self._auth_headers("admin.d@example.org", "pass-adm-123", self.admin_secret)
        self.assertEqual(
            self.client.get(f"/api/v1/cases/{case_a['id']}", headers=headers_admin).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(f"/api/v1/cases/{case_a['id']}/analyze", headers=headers_admin).status_code,
            403,
        )

        # Viewer cannot create cases and cannot trigger analysis even when added as a viewer member
        headers_viewer = self._auth_headers("viewer.c@example.org", "pass-v-123")
        self.assertEqual(
            self.client.post(
                "/api/v1/cases/",
                json={"title": "VIEWER_SHOULD_FAIL"},
                headers=headers_viewer,
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.get(f"/api/v1/cases/{case_a['id']}", headers=headers_viewer).status_code,
            403,
        )
        with Session(self.engine) as session:
            session.add(
                CaseMember(
                    case_id=case_a["id"],
                    user_id=self.viewer_user.id,
                    role=UserRole.VIEWER,
                )
            )
            session.commit()

        self.assertEqual(
            self.client.get(f"/api/v1/cases/{case_a['id']}", headers=headers_viewer).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(f"/api/v1/cases/{case_a['id']}/jobs", headers=headers_viewer).status_code,
            200,
        )
        self.assertEqual(
            self.client.post(f"/api/v1/cases/{case_a['id']}/analyze", headers=headers_viewer).status_code,
            403,
        )

        # Unauthenticated requests to case detail/jobs/analyze are rejected
        self.assertEqual(self.client.get(f"/api/v1/cases/{case_a['id']}").status_code, 401)
        self.assertEqual(self.client.get(f"/api/v1/cases/{case_a['id']}/jobs").status_code, 401)
        self.assertEqual(self.client.post(f"/api/v1/cases/{case_a['id']}/analyze").status_code, 401)

    def test_case_number_concurrency_and_retry_protection(self) -> None:
        headers = self._auth_headers("investigator.a@example.org", "pass-a-123")
        year = datetime.now(timezone.utc).year

        first = self.client.post(
            "/api/v1/cases/",
            json={"title": "FIRST_CASE"},
            headers=headers,
        )
        self.assertEqual(first.status_code, 201)
        first_num = first.json()["case_number"]
        self.assertEqual(first_num, f"KAAVAL-{year}-001")

        # 1. Simulated duplicate collision on _next_case_number retries cleanly
        orig_next = cases_routes._next_case_number
        calls = {"count": 0}

        def _colliding_once(session: Session) -> str:
            calls["count"] += 1
            if calls["count"] == 1:
                return first_num
            return orig_next(session)

        with patch.object(cases_routes, "_next_case_number", side_effect=_colliding_once):
            second = self.client.post(
                "/api/v1/cases/",
                json={"title": "SECOND_CASE"},
                headers=headers,
            )
        self.assertEqual(second.status_code, 201)
        self.assertEqual(second.json()["case_number"], f"KAAVAL-{year}-002")
        self.assertEqual(calls["count"], 2)

        # 2. Multi-threaded file-backed SQLite concurrent case creation
        with tempfile.TemporaryDirectory() as tmp_dir:
            db_path = Path(tmp_dir) / "concurrent_cases.sqlite3"
            concurrent_engine = create_engine(
                f"sqlite:///{db_path}",
                connect_args={"check_same_thread": False, "timeout": 30},
            )
            SQLModel.metadata.create_all(concurrent_engine)
            try:
                with Session(concurrent_engine) as session:
                    mt_user = User(
                        email="mt.cases@example.org",
                        password_hash=hash_password("mt-cases-123"),
                        role=UserRole.INVESTIGATOR,
                        active=True,
                    )
                    session.add(mt_user)
                    session.commit()

                def _mt_session():
                    with Session(concurrent_engine) as session:
                        yield session

                prev_override = app.dependency_overrides.get(get_session)
                app.dependency_overrides[get_session] = _mt_session
                try:
                    mt_headers = self._auth_headers("mt.cases@example.org", "mt-cases-123")

                    worker_count = 6
                    barrier = threading.Barrier(worker_count)
                    responses: list[tuple[int, str]] = []
                    lock = threading.Lock()

                    def _create_worker(idx: int) -> None:
                        barrier.wait(timeout=5)
                        resp = self.client.post(
                            "/api/v1/cases/",
                            json={"title": f"CONCURRENT_{idx}"},
                            headers=mt_headers,
                        )
                        num = resp.json().get("case_number", "") if resp.status_code == 201 else ""
                        with lock:
                            responses.append((resp.status_code, num))

                    threads = [threading.Thread(target=_create_worker, args=(i,)) for i in range(worker_count)]
                    for t in threads:
                        t.start()
                    for t in threads:
                        t.join(timeout=15)

                    self.assertEqual(len(responses), worker_count)
                    self.assertTrue(all(code == 201 for code, _ in responses), responses)
                    case_numbers = sorted(num for _, num in responses)
                    self.assertEqual(
                        case_numbers,
                        [f"KAAVAL-{year}-{i:03d}" for i in range(1, worker_count + 1)],
                    )
                finally:
                    if prev_override is not None:
                        app.dependency_overrides[get_session] = prev_override
                    else:
                        app.dependency_overrides.pop(get_session, None)
            finally:
                concurrent_engine.dispose()

    def test_case_number_retry_exhaustion_and_unrelated_integrity_error(self) -> None:
        headers = self._auth_headers("investigator.a@example.org", "pass-a-123")
        first = self.client.post(
            "/api/v1/cases/",
            json={"title": "SEED_CASE"},
            headers=headers,
        )
        self.assertEqual(first.status_code, 201)
        existing_num = first.json()["case_number"]

        # 1. Persistent case_number collision exhausts retries and returns 503
        with patch.object(cases_routes, "_next_case_number", return_value=existing_num) as mock_next:
            exhausted = self.client.post(
                "/api/v1/cases/",
                json={"title": "EXHAUST_CASE"},
                headers=headers,
            )
        self.assertEqual(exhausted.status_code, 503)
        self.assertEqual(mock_next.call_count, cases_routes._MAX_CASE_CREATE_RETRIES)

        # Session remains usable after 503 rollback
        with Session(self.engine) as session:
            self.assertEqual(len(session.exec(select(Case)).all()), 1)

        # 2. Unrelated IntegrityError is NOT retried and propagates instead of masking as 503
        orig_flush = Session.flush
        unrelated_calls = {"count": 0}

        def _unrelated_integrity_error(sess, objects=None):
            if any(isinstance(obj, Case) for obj in sess.new):
                unrelated_calls["count"] += 1
                raise IntegrityError(
                    "INSERT INTO case_members",
                    {},
                    Exception("FOREIGN KEY constraint failed"),
                )
            return orig_flush(sess, objects)

        no_raise_client = TestClient(app, raise_server_exceptions=False)
        with patch.object(Session, "flush", _unrelated_integrity_error):
            err_resp = no_raise_client.post(
                "/api/v1/cases/",
                json={"title": "UNRELATED_ERR_CASE"},
                headers=headers,
            )
        self.assertEqual(err_resp.status_code, 500)
        self.assertEqual(unrelated_calls["count"], 1)


if __name__ == "__main__":
    unittest.main()
