import io
import os
import unittest
from contextlib import redirect_stdout
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

import jwt
from fastapi import Depends, FastAPI, HTTPException
from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.api.routes import auth as auth_routes
from app.core.config import settings
from app.core.database import get_session
from app.core.security import (
    clear_revoked_tokens,
    confirm_totp_enrollment,
    create_mfa_challenge_token,
    decode_access_token,
    enforce_rate_limit,
    enforce_rate_limits,
    generate_totp_code,
    generate_totp_secret,
    hash_password,
    require_role,
    reset_rate_limits,
    revoke_token,
    verify_totp_code,
)
from app.main import app as main_app
from app.models.database import User, UserRole
import scripts.create_admin as create_admin_script
from scripts.create_admin import create_admin_user
from scripts.seed_demo_officer import main as seed_demo_main, provision_demo_officer


class AuthTests(unittest.TestCase):
    def setUp(self) -> None:
        clear_revoked_tokens()
        reset_rate_limits()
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

        self.admin_secret = generate_totp_secret()
        with Session(self.engine) as session:
            self.admin_user = User(
                email="admin@example.org",
                password_hash=hash_password("correct-horse-battery"),
                role=UserRole.ADMIN,
                totp_secret=self.admin_secret,
                mfa_enabled=True,
                active=True,
            )
            self.pending_admin = User(
                email="pending.admin@example.org",
                officer_id="ADM-PEND",
                password_hash=hash_password("pending-admin-pass-123"),
                role=UserRole.ADMIN,
                totp_secret=generate_totp_secret(),
                mfa_enabled=False,
                active=True,
            )
            self.viewer_user = User(
                email="viewer@example.org",
                password_hash=hash_password("viewer-pass-123"),
                role=UserRole.VIEWER,
                active=True,
            )
            self.inactive_user = User(
                email="inactive@demo.kaaval.ai",
                officer_id="DEMO-OFF",
                password_hash=hash_password("inactive-pass-123"),
                role=UserRole.INVESTIGATOR,
                totp_secret=generate_totp_secret(),
                mfa_enabled=True,
                active=False,
            )
            session.add(self.admin_user)
            session.add(self.pending_admin)
            session.add(self.viewer_user)
            session.add(self.inactive_user)
            session.commit()
            session.refresh(self.admin_user)
            session.refresh(self.pending_admin)
            session.refresh(self.viewer_user)
            self.admin_user_id = self.admin_user.id
            self.pending_admin_id = self.pending_admin.id

            self.demo_password = "demo-unit-test-password"
            self.demo_secret = generate_totp_secret()
            with (
                patch.object(settings, "APP_ENV", "development"),
                patch.object(settings, "ALLOW_DEMO_AUTH", True),
            ):
                self.demo_user, _, created = provision_demo_officer(
                    session,
                    password=self.demo_password,
                    totp_secret=self.demo_secret,
                )
                self.assertTrue(created)
                self.demo_user_id = self.demo_user.id

        self.client = TestClient(self.test_app)
        self.main_client = TestClient(main_app)

    def tearDown(self) -> None:
        self.test_app.dependency_overrides.clear()
        main_app.dependency_overrides.clear()
        clear_revoked_tokens()
        reset_rate_limits()

    def _login(self, identifier: str, password: str):
        return self.main_client.post(
            "/api/v1/auth/login",
            json={"identifier": identifier, "password": password},
        )

    def _login_enrolled_admin(self) -> str:
        step1 = self._login("admin@example.org", "correct-horse-battery")
        self.assertEqual(step1.status_code, 200)
        challenge = step1.json()["challenge_token"]
        otp = generate_totp_code(self.admin_secret)
        step2 = self.main_client.post(
            "/api/v1/auth/mfa/verify",
            json={"challenge_token": challenge, "otp": otp},
        )
        self.assertEqual(step2.status_code, 200)
        return step2.json()["access_token"]

    def test_good_login_enrolled_admin(self) -> None:
        token = self._login_enrolled_admin()
        claims = decode_access_token(token)
        self.assertEqual(claims["sub"], self.admin_user_id)
        self.assertEqual(claims["role"], "admin")
        self.assertEqual(claims["typ"], "access")
        self.assertIn("jti", claims)
        self.assertIn("iat", claims)
        self.assertIn("exp", claims)

    def test_admin_pending_mfa_enrollment_flow(self) -> None:
        step1 = self._login("pending.admin@example.org", "pending-admin-pass-123")
        self.assertEqual(step1.status_code, 200)
        body = step1.json()
        self.assertIsNone(body["access_token"])
        self.assertTrue(body["mfa_required"])
        self.assertTrue(body["mfa_enrollment_required"])
        enroll_token = body["challenge_token"]

        # Enrollment challenge token must NOT work as an access token
        self.assertEqual(
            self.main_client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {enroll_token}"},
            ).status_code,
            401,
        )
        self.assertEqual(
            self.main_client.get(
                "/api/v1/cases/",
                headers={"Authorization": f"Bearer {enroll_token}"},
            ).status_code,
            401,
        )

        # Bad OTP fails and does NOT enable MFA (and consumes the one-time challenge)
        with Session(self.engine) as session:
            admin_row = session.get(User, self.pending_admin_id)
            secret = admin_row.totp_secret
        live_otp = generate_totp_code(secret)
        wrong_otp = "000000" if live_otp != "000000" else "999999"
        bad_verify = self.main_client.post(
            "/api/v1/auth/mfa/verify",
            json={"challenge_token": enroll_token, "otp": wrong_otp},
        )
        self.assertEqual(bad_verify.status_code, 401)
        with Session(self.engine) as session:
            self.assertFalse(session.get(User, self.pending_admin_id).mfa_enabled)

        # Re-authenticate to get a fresh enrollment challenge, then verify valid OTP
        step1_retry = self._login("ADM-PEND", "pending-admin-pass-123")
        self.assertEqual(step1_retry.status_code, 200)
        fresh_enroll = step1_retry.json()["challenge_token"]
        good_verify = self.main_client.post(
            "/api/v1/auth/mfa/verify",
            json={"challenge_token": fresh_enroll, "otp": live_otp},
        )
        self.assertEqual(good_verify.status_code, 200)
        access_token = good_verify.json()["access_token"]
        self.assertTrue(access_token)
        with Session(self.engine) as session:
            self.assertTrue(session.get(User, self.pending_admin_id).mfa_enabled)

        me = self.main_client.get(
            "/api/v1/auth/me",
            headers={"Authorization": f"Bearer {access_token}"},
        )
        self.assertEqual(me.status_code, 200)
        self.assertEqual(me.json()["role"], "admin")

    def test_valid_demo_login_with_pending_enrollment_and_totp(self) -> None:
        with (
            patch.object(settings, "APP_ENV", "development"),
            patch.object(settings, "ALLOW_DEMO_AUTH", True),
        ):
            # Newly provisioned demo user starts with mfa_enabled=False
            with Session(self.engine) as session:
                self.assertFalse(session.get(User, self.demo_user_id).mfa_enabled)

            step1 = self._login("DEMO-001", self.demo_password)
            self.assertEqual(step1.status_code, 200)
            step1_body = step1.json()
            self.assertTrue(step1_body["mfa_required"])
            self.assertTrue(step1_body["mfa_enrollment_required"])
            self.assertIsNone(step1_body["access_token"])
            challenge_token = step1_body["challenge_token"]

            live_otp = generate_totp_code(self.demo_secret)
            step2 = self.main_client.post(
                "/api/v1/auth/mfa/verify",
                json={"challenge_token": challenge_token, "otp": live_otp},
            )
            self.assertEqual(step2.status_code, 200)
            access_token = step2.json()["access_token"]

            with Session(self.engine) as session:
                self.assertTrue(session.get(User, self.demo_user_id).mfa_enabled)

            me = self.main_client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {access_token}"},
            )
            self.assertEqual(me.status_code, 200)
            self.assertEqual(me.json()["email"], "officer@demo.kaaval.ai")
            self.assertEqual(me.json()["officer_id"], "DEMO-001")
            self.assertEqual(me.json()["organisation"], "Demo Cyber Investigation Unit")

            # Subsequent login by email issues normal mfa_challenge (enrollment_required=False)
            email_step1 = self._login("officer@demo.kaaval.ai", self.demo_password)
            self.assertEqual(email_step1.status_code, 200)
            self.assertTrue(email_step1.json()["mfa_required"])
            self.assertFalse(email_step1.json()["mfa_enrollment_required"])

    def test_mfa_challenge_one_time_use_prevents_replay(self) -> None:
        with (
            patch.object(settings, "APP_ENV", "development"),
            patch.object(settings, "ALLOW_DEMO_AUTH", True),
        ):
            step1 = self._login("DEMO-001", self.demo_password)
            challenge = step1.json()["challenge_token"]
            live_otp = generate_totp_code(self.demo_secret)

            first = self.main_client.post(
                "/api/v1/auth/mfa/verify",
                json={"challenge_token": challenge, "otp": live_otp},
            )
            self.assertEqual(first.status_code, 200)

            # Replaying the same challenge token must fail
            replay = self.main_client.post(
                "/api/v1/auth/mfa/verify",
                json={"challenge_token": challenge, "otp": live_otp},
            )
            self.assertEqual(replay.status_code, 401)

    def test_demo_script_hides_secrets_by_default(self) -> None:
        with (
            patch.object(settings, "APP_ENV", "development"),
            patch.object(settings, "ALLOW_DEMO_AUTH", True),
            patch("scripts.seed_demo_officer.engine", self.engine),
        ):
            buf_default = io.StringIO()
            with (
                patch("sys.argv", ["seed_demo_officer.py"]),
                redirect_stdout(buf_default),
            ):
                rc = seed_demo_main()
            self.assertEqual(rc, 0)
            out_default = buf_default.getvalue()
            self.assertNotIn(self.demo_secret, out_default)
            self.assertNotIn("otpauth://", out_default)
            self.assertNotIn("Current OTP", out_default)

            buf_prov = io.StringIO()
            with (
                patch("sys.argv", ["seed_demo_officer.py", "--show-provisioning"]),
                redirect_stdout(buf_prov),
            ):
                rc2 = seed_demo_main()
            self.assertEqual(rc2, 0)
            out_prov = buf_prov.getvalue()
            self.assertIn(self.demo_secret, out_prov)
            self.assertIn("otpauth://totp/", out_prov)

    def test_jwt_validation_rejects_malformed_claims_and_invalid_revoke(self) -> None:
        now = int(datetime.now(timezone.utc).timestamp())
        missing_jti = jwt.encode(
            {"sub": self.admin_user_id, "typ": "access", "iat": now, "exp": now + 300},
            settings.JWT_SECRET,
            algorithm=settings.JWT_ALGORITHM,
        )
        with self.assertRaises(HTTPException):
            decode_access_token(missing_jti)
        with self.assertRaises(HTTPException):
            revoke_token(missing_jti)

        bad_timestamps = jwt.encode(
            {
                "sub": self.admin_user_id,
                "typ": "access",
                "jti": "abc",
                "iat": now + 100,
                "exp": now + 50,
            },
            settings.JWT_SECRET,
            algorithm=settings.JWT_ALGORITHM,
        )
        with self.assertRaises(HTTPException):
            decode_access_token(bad_timestamps)

        expired_token = jwt.encode(
            {
                "sub": self.admin_user_id,
                "typ": "access",
                "jti": "expired-jti",
                "iat": now - 600,
                "exp": now - 60,
            },
            settings.JWT_SECRET,
            algorithm=settings.JWT_ALGORITHM,
        )
        with self.assertRaises(HTTPException):
            decode_access_token(expired_token)

    def test_totp_narrow_exception_and_rate_limiter_bounds(self) -> None:
        # Invalid Base32 returns False cleanly
        self.assertFalse(verify_totp_code("!!!NOT_BASE32!!!", "123456"))
        # Unexpected programming error (non-string secret) is NOT silently hidden
        with self.assertRaises(AttributeError):
            verify_totp_code(None, "123456")  # type: ignore[arg-type]

        with self.assertRaises(ValueError):
            enforce_rate_limit("k", max_attempts=0, window_sec=60)

        # Bounded bucket eviction works cleanly
        for i in range(5):
            enforce_rate_limit(
                f"ip-{i}", max_attempts=2, window_sec=60, max_buckets=3
            )

    def test_login_and_mfa_rate_limiting_enforced(self) -> None:
        with patch.object(settings, "AUTH_RATE_LIMIT_MAX", 2):
            # 1. Single-IP password spraying across distinct identifiers trips per-IP bucket.
            self.assertEqual(self._login("spray1@example.org", "bad").status_code, 401)
            self.assertEqual(self._login("spray2@example.org", "bad").status_code, 401)
            self.assertEqual(self._login("spray3@example.org", "bad").status_code, 429)

            # Blocking spray3 at IP level must not poison spray3's per-identifier bucket for other IPs.
            other_ip_client = TestClient(main_app, client=("10.0.0.99", 50000))
            self.assertEqual(
                other_ip_client.post(
                    "/api/v1/auth/login",
                    json={"identifier": "spray3@example.org", "password": "bad"},
                ).status_code,
                401,
            )

            # 2. Distributed brute-force from distinct IPs on one identifier trips per-ID bucket.
            reset_rate_limits()
            c1 = TestClient(main_app, client=("10.0.0.1", 50001))
            c2 = TestClient(main_app, client=("10.0.0.2", 50002))
            c3 = TestClient(main_app, client=("10.0.0.3", 50003))
            self.assertEqual(
                c1.post(
                    "/api/v1/auth/login",
                    json={"identifier": "officer@demo.kaaval.ai", "password": "bad1"},
                ).status_code,
                401,
            )
            self.assertEqual(
                c2.post(
                    "/api/v1/auth/login",
                    json={"identifier": "officer@demo.kaaval.ai", "password": "bad2"},
                ).status_code,
                401,
            )
            self.assertEqual(
                c3.post(
                    "/api/v1/auth/login",
                    json={"identifier": "officer@demo.kaaval.ai", "password": "bad3"},
                ).status_code,
                429,
            )

            # 3. MFA per-IP rate limiting stops repeated invalid challenge attempts.
            reset_rate_limits()
            self.assertEqual(
                self.main_client.post(
                    "/api/v1/auth/mfa/verify",
                    json={"challenge_token": "bad", "otp": "000000"},
                ).status_code,
                401,
            )
            self.assertEqual(
                self.main_client.post(
                    "/api/v1/auth/mfa/verify",
                    json={"challenge_token": "bad", "otp": "000000"},
                ).status_code,
                401,
            )
            self.assertEqual(
                self.main_client.post(
                    "/api/v1/auth/mfa/verify",
                    json={"challenge_token": "bad", "otp": "000000"},
                ).status_code,
                429,
            )

            # 4. MFA per-user rate limiting stops distributed OTP guessing across IPs.
            reset_rate_limits()
            ch1 = create_mfa_challenge_token(self.admin_user_id, enrollment_pending=False)
            ch2 = create_mfa_challenge_token(self.admin_user_id, enrollment_pending=False)
            ch3 = create_mfa_challenge_token(self.admin_user_id, enrollment_pending=False)
            self.assertEqual(
                c1.post(
                    "/api/v1/auth/mfa/verify",
                    json={"challenge_token": ch1, "otp": "000000"},
                ).status_code,
                401,
            )
            self.assertEqual(
                c2.post(
                    "/api/v1/auth/mfa/verify",
                    json={"challenge_token": ch2, "otp": "000000"},
                ).status_code,
                401,
            )
            self.assertEqual(
                c3.post(
                    "/api/v1/auth/mfa/verify",
                    json={"challenge_token": ch3, "otp": "000000"},
                ).status_code,
                429,
            )

        with self.assertRaises(ValueError):
            enforce_rate_limits(())

    def test_bad_login_incorrect_password(self) -> None:
        response = self._login("officer@demo.kaaval.ai", "wrong-password")
        self.assertEqual(response.status_code, 401)
        self.assertEqual(
            response.json()["detail"],
            "Unable to sign in. Check your credentials or contact your administrator.",
        )

    def test_invalid_otp_rejected(self) -> None:
        with (
            patch.object(settings, "APP_ENV", "development"),
            patch.object(settings, "ALLOW_DEMO_AUTH", True),
        ):
            step1 = self._login("DEMO-001", self.demo_password)
            challenge = step1.json()["challenge_token"]
            live_otp = generate_totp_code(self.demo_secret)
            wrong_otp = "000000" if live_otp != "000000" else "999999"

            bad_mfa = self.main_client.post(
                "/api/v1/auth/mfa/verify",
                json={"challenge_token": challenge, "otp": wrong_otp},
            )
            self.assertEqual(bad_mfa.status_code, 401)
            self.assertEqual(
                bad_mfa.json()["detail"],
                "Unable to sign in. Check your credentials or contact your administrator.",
            )

    def test_inactive_account_rejected(self) -> None:
        resp = self._login("inactive@demo.kaaval.ai", "inactive-pass-123")
        self.assertEqual(resp.status_code, 403)
        self.assertEqual(
            resp.json()["detail"],
            "Your account is inactive. Contact your administrator.",
        )

    def test_demo_requires_both_app_env_and_allow_demo_auth(self) -> None:
        self.assertEqual(self.main_client.get("/api/v1/cases/").status_code, 401)
        self.assertEqual(self.main_client.get("/api/v1/auth/me").status_code, 401)

        with (
            patch.object(settings, "APP_ENV", "production"),
            patch.object(settings, "ALLOW_DEMO_AUTH", True),
        ):
            self.assertEqual(self._login("DEMO-001", self.demo_password).status_code, 401)
            with Session(self.engine) as session:
                with self.assertRaises(RuntimeError):
                    provision_demo_officer(session)

        with (
            patch.object(settings, "APP_ENV", "development"),
            patch.object(settings, "ALLOW_DEMO_AUTH", False),
        ):
            self.assertEqual(self._login("DEMO-001", self.demo_password).status_code, 401)
            with Session(self.engine) as session:
                with self.assertRaises(RuntimeError):
                    provision_demo_officer(session)

    def test_demo_provisioning_idempotent_no_overwrite(self) -> None:
        with (
            patch.object(settings, "APP_ENV", "development"),
            patch.object(settings, "ALLOW_DEMO_AUTH", True),
        ):
            with Session(self.engine) as session:
                user_before = session.get(User, self.demo_user_id)
                original_hash = user_before.password_hash
                original_secret = user_before.totp_secret

                user_again, new_pw, created = provision_demo_officer(
                    session,
                    password="attempted-overwrite-password",
                    totp_secret=generate_totp_secret(),
                    reset=False,
                )
                self.assertFalse(created)
                self.assertIsNone(new_pw)
                self.assertEqual(user_again.password_hash, original_hash)
                self.assertEqual(user_again.totp_secret, original_secret)

    def test_first_admin_bootstrap_and_pending_mfa_enrollment(self) -> None:
        bootstrap_engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(bootstrap_engine)
        with Session(bootstrap_engine) as session:
            admin = create_admin_user(
                session,
                "first.admin@example.org",
                "StrongBootstrapPass#2026",
                officer_id="ADM-001",
            )
            self.assertEqual(admin.role, UserRole.ADMIN)
            self.assertFalse(admin.mfa_enabled)
            self.assertIsNotNone(admin.totp_secret)

            self.assertFalse(confirm_totp_enrollment(admin, "000000"))
            self.assertFalse(admin.mfa_enabled)

            valid_otp = generate_totp_code(admin.totp_secret or "")
            self.assertTrue(confirm_totp_enrollment(admin, valid_otp))
            self.assertTrue(admin.mfa_enabled)

            with self.assertRaises(ValueError):
                create_admin_user(
                    session,
                    "second.admin@example.org",
                    "AnotherStrongPass#2026",
                )

    def test_create_admin_cli_rejects_password_arg_and_prompts_securely(self) -> None:
        bootstrap_engine = create_engine(
            "sqlite://",
            connect_args={"check_same_thread": False},
            poolclass=StaticPool,
        )
        SQLModel.metadata.create_all(bootstrap_engine)

        with patch.object(create_admin_script, "engine", bootstrap_engine):
            with patch(
                "sys.argv",
                ["create_admin.py", "--email", "cli.admin@example.org", "--password", "SecretPass#2026"],
            ):
                with self.assertRaises(SystemExit) as ctx:
                    create_admin_script.main()
                self.assertNotEqual(ctx.exception.code, 0)

            with (
                patch("sys.argv", ["create_admin.py", "--email", "cli.admin@example.org"]),
                patch("getpass.getpass", side_effect=["StrongBootstrapPass#2026", "MismatchPass#2026"]),
            ):
                self.assertEqual(create_admin_script.main(), 1)

            buf_default = io.StringIO()
            with (
                patch("sys.argv", ["create_admin.py", "--email", "cli.admin@example.org"]),
                patch("getpass.getpass", side_effect=["StrongBootstrapPass#2026", "StrongBootstrapPass#2026"]),
                redirect_stdout(buf_default),
            ):
                self.assertEqual(create_admin_script.main(), 0)
            self.assertNotIn("otpauth://", buf_default.getvalue())

            with Session(bootstrap_engine) as session:
                created_admin = session.exec(
                    select(User).where(User.email == "cli.admin@example.org")
                ).first()
                self.assertIsNotNone(created_admin)
                self.assertFalse(created_admin.mfa_enabled)

            bootstrap_engine_2 = create_engine(
                "sqlite://",
                connect_args={"check_same_thread": False},
                poolclass=StaticPool,
            )
            SQLModel.metadata.create_all(bootstrap_engine_2)
            with patch.object(create_admin_script, "engine", bootstrap_engine_2):
                buf_show = io.StringIO()
                with (
                    patch(
                        "sys.argv",
                        ["create_admin.py", "--email", "cli2.admin@example.org", "--show-provisioning"],
                    ),
                    patch("getpass.getpass", side_effect=["StrongBootstrapPass#2026", "StrongBootstrapPass#2026"]),
                    redirect_stdout(buf_show),
                ):
                    self.assertEqual(create_admin_script.main(), 0)
                self.assertIn("Provisioning URI: otpauth://totp/", buf_show.getvalue())

    def test_jti_revocation(self) -> None:
        token = self._login_enrolled_admin()
        self.assertEqual(
            self.main_client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {token}"},
            ).status_code,
            200,
        )
        revoke_token(token)
        self.assertEqual(
            self.main_client.get(
                "/api/v1/auth/me",
                headers={"Authorization": f"Bearer {token}"},
            ).status_code,
            401,
        )

    def test_role_gate_allowed(self) -> None:
        token = self._login_enrolled_admin()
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

    def test_officer_registration_domain_gate(self) -> None:
        rejected = self.main_client.post(
            "/api/v1/auth/register",
            json={"email": "user@gmail.com", "password": "officer-pass-123"},
        )
        self.assertEqual(rejected.status_code, 400)

        allowed = self.main_client.post(
            "/api/v1/auth/register",
            json={
                "email": "si.tvm@cybercell.keralapolice.gov.in",
                "password": "officer-pass-123",
            },
        )
        self.assertEqual(allowed.status_code, 201)
        claims = decode_access_token(allowed.json()["access_token"])
        self.assertEqual(claims["role"], "investigator")


if __name__ == "__main__":
    unittest.main()
