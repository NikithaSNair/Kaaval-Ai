import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi import Depends, FastAPI
from fastapi.testclient import TestClient
from sqlmodel import Session, SQLModel, create_engine
from sqlalchemy.pool import StaticPool

from app.api.routes import auth as auth_routes
from app.core.database import get_session
from app.core.security import decode_access_token, hash_password, require_role
from app.main import app as main_app
from app.models.database import User, UserRole


class AuthTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(self.engine)

        self.test_app = FastAPI()
        self.test_app.include_router(auth_routes.router, prefix="/api/v1")

        @self.test_app.get("/api/v1/test-admin-only")
        def admin_only_probe(user: User = Depends(require_role(UserRole.ADMIN))):
            return {"id": user.id, "role": user.role.value}

        def _override_session():
            with Session(self.engine) as session:
                yield session

        self.test_app.dependency_overrides[get_session] = _override_session
        main_app.dependency_overrides[get_session] = _override_session

        with Session(self.engine) as session:
            self.admin_user = User(
                email="admin@example.org",
                password_hash=hash_password("correct-horse-battery"),
                role=UserRole.ADMIN,
                active=True,
            )
            self.viewer_user = User(
                email="viewer@example.org",
                password_hash=hash_password("viewer-pass-123"),
                role=UserRole.VIEWER,
                active=True,
            )
            session.add(self.admin_user)
            session.add(self.viewer_user)
            session.commit()
            session.refresh(self.admin_user)
            session.refresh(self.viewer_user)

        self.client = TestClient(self.test_app)
        self.main_client = TestClient(main_app)

    def tearDown(self) -> None:
        self.test_app.dependency_overrides.clear()
        main_app.dependency_overrides.clear()

    def _login(self, email: str, password: str):
        return self.main_client.post(
            "/api/v1/auth/login",
            json={"email": email, "password": password},
        )

    def test_good_login(self) -> None:
        response = self._login("admin@example.org", "correct-horse-battery")
        self.assertEqual(response.status_code, 200)
        body = response.json()
        self.assertEqual(body["token_type"], "bearer")
        self.assertGreater(body["expires_in"], 0)
        claims = decode_access_token(body["access_token"])
        self.assertEqual(claims["sub"], self.admin_user.id)
        self.assertEqual(claims["role"], "admin")
        self.assertIn("exp", claims)

    def test_bad_login(self) -> None:
        response = self._login("admin@example.org", "wrong-password")
        self.assertEqual(response.status_code, 401)

    def test_role_gate_allowed(self) -> None:
        token = self._login("admin@example.org", "correct-horse-battery").json()["access_token"]
        response = self.client.get(
            "/api/v1/test-admin-only",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response.json()["role"], "admin")

    def test_role_gate_denied(self) -> None:
        token = self._login("viewer@example.org", "viewer-pass-123").json()["access_token"]
        response = self.client.get(
            "/api/v1/test-admin-only",
            headers={"Authorization": f"Bearer {token}"},
        )
        self.assertEqual(response.status_code, 403)


if __name__ == "__main__":
    unittest.main()
