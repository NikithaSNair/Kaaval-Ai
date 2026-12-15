import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy import text
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.core.config import settings
from app.core.database import get_session
from app.core.security import generate_totp_code, generate_totp_secret, hash_password
from app.main import app
from app.models.database import (
    AuditLog,
    CaseMember,
    EvidenceFile,
    FindingReview,
    Indicator,
    IndicatorMessage,
    Message,
    PriorityLevel,
    TimelineEvent,
    User,
    UserRole,
)
from app.services.intelligence import analyze_case_intelligence
from app.worker import run_once


class SecureIntelligenceAPITests(unittest.TestCase):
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

        self.admin_secret = generate_totp_secret()
        with Session(self.engine) as session:
            self.inv_a = User(
                email="intel.a@example.org",
                password_hash=hash_password("pass-a-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            self.inv_b = User(
                email="intel.b@example.org",
                password_hash=hash_password("pass-b-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            self.viewer_a = User(
                email="intel.viewer@example.org",
                password_hash=hash_password("pass-viewer-123"),
                role=UserRole.VIEWER,
                active=True,
            )
            self.admin_user = User(
                email="intel.admin@example.org",
                password_hash=hash_password("pass-admin-123"),
                role=UserRole.ADMIN,
                totp_secret=self.admin_secret,
                mfa_enabled=True,
                active=True,
            )
            session.add(self.inv_a)
            session.add(self.inv_b)
            session.add(self.viewer_a)
            session.add(self.admin_user)
            session.commit()
            session.refresh(self.inv_a)
            session.refresh(self.inv_b)
            session.refresh(self.viewer_a)
            session.refresh(self.admin_user)

        self.client = TestClient(app)
        self.headers_a = self._auth_headers("intel.a@example.org", "pass-a-123")
        self.headers_b = self._auth_headers("intel.b@example.org", "pass-b-123")
        self.headers_viewer = self._auth_headers(
            "intel.viewer@example.org", "pass-viewer-123"
        )
        self.headers_admin = self._auth_headers(
            "intel.admin@example.org", "pass-admin-123", self.admin_secret
        )

        self.case_a_id = self.client.post(
            "/api/v1/cases/",
            json={"title": "INTEL_API_CASE_A"},
            headers=self.headers_a,
        ).json()["id"]
        self.case_b_id = self.client.post(
            "/api/v1/cases/",
            json={"title": "INTEL_API_CASE_B"},
            headers=self.headers_b,
        ).json()["id"]

        with Session(self.engine) as session:
            session.add(
                CaseMember(
                    case_id=self.case_a_id,
                    user_id=self.viewer_a.id,
                    role=UserRole.VIEWER,
                )
            )
            session.commit()

        chat_a1 = (
            "04/05/2026, 20:00 - ContactA: Keep this between us and don't tell your parents\n"
            "04/05/2026, 20:02 - ContactA: Delete our messages after reading\n"
            "04/05/2026, 20:05 - ContactA: Add me on Telegram @handle_a and switch off WhatsApp\n"
        ).encode("utf-8")
        chat_a2 = (
            "05/05/2026, 21:00 - ContactA2: Send me a private photo tonight when you are alone\n"
            "05/05/2026, 21:02 - ContactA2: Keep our photos secret\n"
        ).encode("utf-8")
        chat_b1 = (
            "06/05/2026, 22:00 - ContactB: Don't tell anyone and meet me alone after school\n"
            "06/05/2026, 22:02 - ContactB: Message me on Snapchat instead\n"
        ).encode("utf-8")

        up_a1 = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/evidence",
            files={"file": ("chat_a1.txt", chat_a1, "text/plain")},
            data={"source_label": "phone_a1"},
            headers=self.headers_a,
        )
        self.assertEqual(up_a1.status_code, 201)
        self.ev_a1_id = up_a1.json()["evidence_id"]

        up_a2 = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/evidence",
            files={"file": ("chat_a2.txt", chat_a2, "text/plain")},
            data={"source_label": "phone_a2"},
            headers=self.headers_a,
        )
        self.assertEqual(up_a2.status_code, 201)
        self.ev_a2_id = up_a2.json()["evidence_id"]

        up_b1 = self.client.post(
            f"/api/v1/cases/{self.case_b_id}/evidence",
            files={"file": ("chat_b1.txt", chat_b1, "text/plain")},
            data={"source_label": "phone_b1"},
            headers=self.headers_b,
        )
        self.assertEqual(up_b1.status_code, 201)
        self.ev_b1_id = up_b1.json()["evidence_id"]

        self.assertEqual(
            self.client.post(
                f"/api/v1/cases/{self.case_a_id}/analyze", headers=self.headers_a
            ).status_code,
            202,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/cases/{self.case_b_id}/analyze", headers=self.headers_b
            ).status_code,
            202,
        )

        with Session(self.engine) as session:
            while run_once(session):
                pass

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.data_dir_patcher.stop()
        self.temp_dir.cleanup()
        self.engine.dispose()

    def _auth_headers(
        self, email: str, password: str, totp_secret: str | None = None
    ) -> dict[str, str]:
        resp = self.client.post(
            "/api/v1/auth/login", json={"email": email, "password": password}
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        if body.get("mfa_required"):
            assert totp_secret is not None
            code = generate_totp_code(totp_secret)
            verify = self.client.post(
                "/api/v1/auth/mfa/verify",
                json={"challenge_token": body["challenge_token"], "otp": code},
            )
            self.assertEqual(verify.status_code, 200)
            token = verify.json()["access_token"]
        else:
            token = body["access_token"]
        return {"Authorization": f"Bearer {token}"}

    def _case_finding_ids(self, case_id: str, headers: dict[str, str]) -> list[str]:
        resp = self.client.get(
            f"/api/v1/cases/{case_id}/findings", headers=headers
        )
        self.assertEqual(resp.status_code, 200)
        return [item["id"] for item in resp.json()["items"]]

    def test_auth_rbac_and_cross_case_isolation(self) -> None:
        finding_a_id = self._case_finding_ids(self.case_a_id, self.headers_a)[0]
        finding_b_id = self._case_finding_ids(self.case_b_id, self.headers_b)[0]

        endpoints = [
            ("GET", f"/api/v1/cases/{self.case_a_id}/findings", None),
            ("GET", f"/api/v1/cases/{self.case_a_id}/findings/{finding_a_id}", None),
            (
                "POST",
                f"/api/v1/cases/{self.case_a_id}/findings/{finding_a_id}/review",
                {"status": "accepted"},
            ),
            ("GET", f"/api/v1/cases/{self.case_a_id}/timeline", None),
        ]

        for method, path, body in endpoints:
            unauth = self.client.request(method, path, json=body)
            self.assertEqual(unauth.status_code, 401)

            non_member = self.client.request(
                method, path, json=body, headers=self.headers_b
            )
            self.assertEqual(non_member.status_code, 403)

            non_member_admin = self.client.request(
                method, path, json=body, headers=self.headers_admin
            )
            self.assertEqual(non_member_admin.status_code, 403)

        # Viewer can read findings and timeline, but cannot review
        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{self.case_a_id}/findings",
                headers=self.headers_viewer,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{self.case_a_id}/findings/{finding_a_id}",
                headers=self.headers_viewer,
            ).status_code,
            200,
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{self.case_a_id}/timeline",
                headers=self.headers_viewer,
            ).status_code,
            200,
        )
        viewer_review = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/findings/{finding_a_id}/review",
            json={"status": "accepted"},
            headers=self.headers_viewer,
        )
        self.assertEqual(viewer_review.status_code, 403)

        # Member of Case A querying Case B's finding UUID under Case A gets 404 (no cross-case leakage)
        cross_detail = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings/{finding_b_id}",
            headers=self.headers_a,
        )
        self.assertEqual(cross_detail.status_code, 404)
        cross_review = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/findings/{finding_b_id}/review",
            json={"status": "accepted"},
            headers=self.headers_a,
        )
        self.assertEqual(cross_review.status_code, 404)

        # Non-member querying a nonexistent UUID still gets 403 (no existence oracle)
        fake_uuid = "00000000-0000-4000-8000-000000000999"
        oracle_probe = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings/{fake_uuid}",
            headers=self.headers_b,
        )
        self.assertEqual(oracle_probe.status_code, 403)

    def test_findings_filters_pagination_ordering_and_provenance(self) -> None:
        all_resp = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings", headers=self.headers_a
        )
        self.assertEqual(all_resp.status_code, 200)
        body = all_resp.json()
        self.assertEqual(body["case_id"], self.case_a_id)
        self.assertGreaterEqual(body["total"], 3)

        # Verify Case B findings never leak into Case A
        serialized = all_resp.text
        self.assertNotIn(self.ev_b1_id, serialized)
        self.assertNotIn("Snapchat instead", serialized)
        self.assertNotIn("stored_path", serialized)
        self.assertNotIn("media_path", serialized)

        # Deterministic ordering: detected_at desc, id asc
        order_keys = [
            (datetime.fromisoformat(it["detected_at"]), it["id"])
            for it in body["items"]
        ]
        sorted_keys = sorted(order_keys, key=lambda x: (-x[0].timestamp(), x[1]))
        self.assertEqual(order_keys, sorted_keys)

        # Verify expected metadata and provenance fields on first item
        first = body["items"][0]
        self.assertEqual(first["detector_type"], "rule")
        self.assertEqual(first["model_version"], "rules-v1")
        self.assertIn("rule_ids", first["detector_meta"])
        self.assertGreater(len(first["provenance"]["source_messages"]), 0)
        self.assertGreater(len(first["provenance"]["evidence_files"]), 0)
        self.assertGreater(len(first["provenance"]["timeline_events"]), 0)
        roles = {m["role"] for m in first["provenance"]["source_messages"]}
        self.assertIn("primary", roles)

        # Filter by indicator_type
        sec_resp = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            params={"indicator_type": "secrecy_request"},
            headers=self.headers_a,
        )
        self.assertEqual(sec_resp.status_code, 200)
        self.assertGreaterEqual(sec_resp.json()["total"], 1)
        for item in sec_resp.json()["items"]:
            self.assertEqual(item["indicator_type"], "secrecy_request")

        # Filter by evidence_id scopes strictly to that evidence file
        ev2_resp = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            params={"evidence_id": self.ev_a2_id},
            headers=self.headers_a,
        )
        self.assertEqual(ev2_resp.status_code, 200)
        self.assertGreaterEqual(ev2_resp.json()["total"], 1)
        for item in ev2_resp.json()["items"]:
            ev_ids = {ef["evidence_id"] for ef in item["provenance"]["evidence_files"]}
            self.assertIn(self.ev_a2_id, ev_ids)
            self.assertNotIn(self.ev_a1_id, ev_ids)

        # Cross-case evidence_id filter returns empty safely
        foreign_ev_resp = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            params={"evidence_id": self.ev_b1_id},
            headers=self.headers_a,
        )
        self.assertEqual(foreign_ev_resp.status_code, 200)
        self.assertEqual(foreign_ev_resp.json()["total"], 0)
        self.assertEqual(foreign_ev_resp.json()["items"], [])

        # Pagination
        p1 = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            params={"limit": 1, "offset": 0},
            headers=self.headers_a,
        ).json()
        p2 = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            params={"limit": 1, "offset": 1},
            headers=self.headers_a,
        ).json()
        self.assertEqual(len(p1["items"]), 1)
        self.assertEqual(len(p2["items"]), 1)
        self.assertNotEqual(p1["items"][0]["id"], p2["items"][0]["id"])

        # Validation errors -> 422
        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{self.case_a_id}/findings",
                params={"evidence_id": "not-a-uuid"},
                headers=self.headers_a,
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{self.case_a_id}/findings",
                params={"limit": 201},
                headers=self.headers_a,
            ).status_code,
            422,
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{self.case_a_id}/findings",
                params={"indicator_type": "deferred_invalid_category"},
                headers=self.headers_a,
            ).status_code,
            422,
        )

    def test_snapshot_compatibility_reextraction_and_isolation(self) -> None:
        # 1. Multi-evidence by_evidence snapshot + cross-case poisoning exclusion
        with Session(self.engine) as session:
            ind_by_ev = Indicator(
                case_id=self.case_a_id,
                evidence_file_id=self.ev_a1_id,
                indicator_type="secrecy_request",
                description="Multi-evidence snapshot test finding",
                detection_strength=0.72,
                strength_band="high",
                evidence_completeness=1.0,
                priority=PriorityLevel.MEDIUM,
                detector_type="rule",
                model_version="rules-v1",
                detector_meta={
                    "rule_ids": ["SEC_01"],
                    "stored_path": "/secret/path/should_be_stripped",
                },
                dedup_key="test-by-ev-snapshot-key",
                review_status="accepted",
                evidence_stale=True,
                evidence_stale_at=datetime.now(timezone.utc),
                evidence_snapshot={
                    "by_evidence": {
                        self.ev_a1_id: {
                            "evidence_file_id": self.ev_a1_id,
                            "captured_at": "2026-05-04T21:00:00+00:00",
                            "reason": "reextraction",
                            "messages": [
                                {
                                    "message_id": "snap-m1",
                                    "evidence_file_id": self.ev_a1_id,
                                    "role": "primary",
                                    "sender": "ContactA",
                                    "content": "Snapshot EV1 primary line",
                                    "content_sha256": "aaa111",
                                    "raw_metadata": {"line_start": 1, "secret_key": "drop"},
                                },
                                {
                                    # Poisoned foreign evidence_file_id inside ev_a1 bucket
                                    "message_id": "poison-foreign-msg",
                                    "evidence_file_id": self.ev_a2_id,
                                    "role": "context",
                                    "sender": "Intruder",
                                    "content": "Must never merge across files",
                                },
                            ],
                        },
                        self.ev_a2_id: {
                            "evidence_file_id": self.ev_a2_id,
                            "captured_at": "2026-05-05T21:00:00+00:00",
                            "reason": "reextraction",
                            "messages": [
                                {
                                    "message_id": "snap-m2",
                                    "evidence_file_id": self.ev_a2_id,
                                    "role": "context",
                                    "sender": "ContactA2",
                                    "content": "Snapshot EV2 isolated line",
                                    "content_sha256": "bbb222",
                                }
                            ],
                        },
                        self.ev_b1_id: {
                            # Poisoned Case B snapshot bucket
                            "evidence_file_id": self.ev_b1_id,
                            "captured_at": "2026-05-06T22:00:00+00:00",
                            "messages": [
                                {
                                    "message_id": "snap-b-secret",
                                    "evidence_file_id": self.ev_b1_id,
                                    "role": "primary",
                                    "sender": "ContactB",
                                    "content": "CROSS_CASE_SECRET_SNAPSHOT",
                                }
                            ],
                        },
                    }
                },
            )
            ind_legacy = Indicator(
                case_id=self.case_a_id,
                evidence_file_id=self.ev_a1_id,
                indicator_type="platform_migration",
                description="Legacy single-evidence snapshot test finding",
                detection_strength=0.61,
                strength_band="moderate",
                evidence_completeness=0.5,
                priority=PriorityLevel.LOW,
                detector_type="rule",
                model_version="rules-v1",
                dedup_key="test-legacy-snapshot-key",
                review_status="accepted",
                evidence_stale=True,
                evidence_stale_at=datetime.now(timezone.utc),
                evidence_snapshot={
                    "evidence_file_id": self.ev_a1_id,
                    "captured_at": "2026-05-04T21:05:00+00:00",
                    "reason": "legacy_reextraction",
                    "messages": [
                        {
                            "message_id": "legacy-m1",
                            "evidence_file_id": self.ev_a1_id,
                            "role": "primary",
                            "sender": "ContactA",
                            "content": "Legacy snapshot preserved line",
                            "content_sha256": "ccc333",
                        }
                    ],
                },
            )
            session.add(ind_by_ev)
            session.add(ind_legacy)
            session.commit()
            session.refresh(ind_by_ev)
            session.refresh(ind_legacy)
            by_ev_id = ind_by_ev.id
            legacy_id = ind_legacy.id

            # Also inject a poisoned cross-case IndicatorMessage pointing to Case B's message
            msg_b = session.exec(
                select(Message).where(Message.case_id == self.case_b_id)
            ).first()
            assert msg_b is not None
            session.add(
                IndicatorMessage(
                    case_id=self.case_b_id,
                    indicator_id=by_ev_id,
                    message_id=msg_b.id,
                    role="primary",
                )
            )
            session.commit()

        d1 = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings/{by_ev_id}",
            headers=self.headers_a,
        )
        self.assertEqual(d1.status_code, 200)
        self.assertNotIn("CROSS_CASE_SECRET_SNAPSHOT", d1.text)
        self.assertNotIn("Must never merge across files", d1.text)
        self.assertNotIn("should_be_stripped", d1.text)
        self.assertNotIn("secret_key", d1.text)

        snaps = d1.json()["provenance"]["evidence_snapshots"]
        self.assertEqual(len(snaps), 2)
        snap_by_file = {s["evidence_file_id"]: s for s in snaps}
        self.assertEqual(
            [m["content"] for m in snap_by_file[self.ev_a1_id]["messages"]],
            ["Snapshot EV1 primary line"],
        )
        self.assertEqual(
            [m["content"] for m in snap_by_file[self.ev_a2_id]["messages"]],
            ["Snapshot EV2 isolated line"],
        )
        # Ensure live cross-case ORM IndicatorMessage was excluded while falling back cleanly to the 2 isolated Case A snapshot messages in sorted evidence_file_id order
        src_msgs = d1.json()["provenance"]["source_messages"]
        self.assertEqual(d1.json()["provenance"]["source_messages_total"], 2)
        expected_msg_by_ev = {self.ev_a1_id: "snap-m1", self.ev_a2_id: "snap-m2"}
        expected_order = [
            expected_msg_by_ev[eid]
            for eid in sorted([self.ev_a1_id, self.ev_a2_id])
        ]
        self.assertEqual([m["message_id"] for m in src_msgs], expected_order)
        self.assertTrue(all(m["from_snapshot"] for m in src_msgs))

        d2 = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings/{legacy_id}",
            headers=self.headers_a,
        )
        self.assertEqual(d2.status_code, 200)
        legacy_snaps = d2.json()["provenance"]["evidence_snapshots"]
        self.assertEqual(len(legacy_snaps), 1)
        self.assertEqual(legacy_snaps[0]["evidence_file_id"], self.ev_a1_id)
        self.assertEqual(
            legacy_snaps[0]["messages"][0]["content"],
            "Legacy snapshot preserved line",
        )

        # 2. End-to-end WhatsApp re-extraction after review preserves snapshot via API
        ev1_findings = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            params={"evidence_id": self.ev_a1_id, "evidence_stale": False},
            headers=self.headers_a,
        ).json()["items"]
        target_id = ev1_findings[0]["id"]
        rev_resp = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/findings/{target_id}/review",
            json={"status": "accepted", "notes": "Verified before re-extract"},
            headers=self.headers_a,
        )
        self.assertEqual(rev_resp.status_code, 200)

        # Re-extract ev_a1 directly via whatsapp extractor inside transaction
        from pathlib import Path
        from app.services.extract.whatsapp import extract_whatsapp_file

        with Session(self.engine) as session:
            ev1 = session.get(EvidenceFile, self.ev_a1_id)
            assert ev1 is not None
            extract_whatsapp_file(
                session,
                case_id=self.case_a_id,
                evidence_file_id=ev1.id,
                file_path=Path(ev1.stored_path),
            )
            session.commit()

        stale_detail = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings/{target_id}",
            headers=self.headers_a,
        )
        self.assertEqual(stale_detail.status_code, 200)
        stale_json = stale_detail.json()
        self.assertTrue(stale_json["evidence_stale"])
        self.assertIsNotNone(stale_json["evidence_stale_at"])
        self.assertEqual(len(stale_json["provenance"]["evidence_snapshots"]), 1)
        self.assertGreater(
            len(stale_json["provenance"]["evidence_snapshots"][0]["messages"]), 0
        )
        # Verify evidence_stale query filter isolates stale finding
        stale_list = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            params={"evidence_stale": True},
            headers=self.headers_a,
        ).json()
        self.assertIn(target_id, {it["id"] for it in stale_list["items"]})

    def test_review_state_machine_history_priority_override_and_validation(self) -> None:
        findings = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            headers=self.headers_a,
        ).json()["items"]
        f_accept = findings[0]
        f_reject = findings[1]

        # Reject without notes or whitespace-only notes -> 422
        self.assertEqual(
            self.client.post(
                f"/api/v1/cases/{self.case_a_id}/findings/{f_reject['id']}/review",
                json={"status": "rejected", "notes": "   "},
                headers=self.headers_a,
            ).status_code,
            422,
        )
        # Priority override without notes -> 422
        diff_prio = (
            PriorityLevel.LOW.value
            if f_accept["priority"] != PriorityLevel.LOW.value
            else PriorityLevel.HIGH.value
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/cases/{self.case_a_id}/findings/{f_accept['id']}/review",
                json={"status": "accepted", "priority": diff_prio},
                headers=self.headers_a,
            ).status_code,
            422,
        )
        # Notes exceeding 2000 chars -> 422
        self.assertEqual(
            self.client.post(
                f"/api/v1/cases/{self.case_a_id}/findings/{f_accept['id']}/review",
                json={"status": "accepted", "notes": "x" * 2001},
                headers=self.headers_a,
            ).status_code,
            422,
        )
        # Extra field -> 422
        self.assertEqual(
            self.client.post(
                f"/api/v1/cases/{self.case_a_id}/findings/{f_accept['id']}/review",
                json={"status": "accepted", "review_status": "rejected"},
                headers=self.headers_a,
            ).status_code,
            422,
        )

        # Valid multi-step transition: pending -> needs_review -> accepted with priority override
        step1 = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/findings/{f_accept['id']}/review",
            json={
                "status": "needs_review",
                "notes": "Escalating for second investigator opinion",
                "expected_status": "pending",
                "expected_updated_at": f_accept["updated_at"],
            },
            headers=self.headers_a,
        )
        self.assertEqual(step1.status_code, 200)
        s1 = step1.json()
        self.assertEqual(s1["review_status"], "needs_review")
        self.assertEqual(len(s1["review_history"]), 1)

        # Invalid transition: needs_review -> pending -> 422 (not in ReviewTargetStatus)
        self.assertEqual(
            self.client.post(
                f"/api/v1/cases/{self.case_a_id}/findings/{f_accept['id']}/review",
                json={"status": "pending"},
                headers=self.headers_a,
            ).status_code,
            422,
        )

        step2 = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/findings/{f_accept['id']}/review",
            json={
                "status": "accepted",
                "priority": diff_prio,
                "notes": "Confirmed after context check; adjusted priority",
                "expected_status": "needs_review",
                "expected_updated_at": s1["updated_at"],
            },
            headers=self.headers_a,
        )
        self.assertEqual(step2.status_code, 200)
        s2 = step2.json()
        self.assertEqual(s2["review_status"], "accepted")
        self.assertEqual(s2["priority"], diff_prio)
        self.assertTrue(s2["priority_overridden"])
        self.assertEqual(s2["reviewed_by"], self.inv_a.id)
        self.assertEqual(len(s2["review_history"]), 2)
        self.assertEqual(s2["review_history"][0]["previous_status"], "pending")
        self.assertEqual(s2["review_history"][0]["new_status"], "needs_review")
        self.assertEqual(s2["review_history"][1]["previous_status"], "needs_review")
        self.assertEqual(s2["review_history"][1]["new_status"], "accepted")
        self.assertEqual(s2["review_history"][1]["new_priority"], diff_prio)

        # Invalid transition from terminal accepted -> rejected -> 409
        invalid_term = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/findings/{f_accept['id']}/review",
            json={"status": "rejected", "notes": "Trying to overwrite accepted"},
            headers=self.headers_a,
        )
        self.assertEqual(invalid_term.status_code, 409)

        # Re-analysis preserves accepted decision and overridden priority
        with Session(self.engine) as session:
            analyze_case_intelligence(session, self.case_a_id)
            session.commit()
        after_reanalysis = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings/{f_accept['id']}",
            headers=self.headers_a,
        ).json()
        self.assertEqual(after_reanalysis["review_status"], "accepted")
        self.assertEqual(after_reanalysis["priority"], diff_prio)
        self.assertTrue(after_reanalysis["priority_overridden"])
        self.assertEqual(len(after_reanalysis["review_history"]), 2)

        # Reject with valid notes
        rej_resp = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/findings/{f_reject['id']}/review",
            json={"status": "rejected", "notes": "False positive in context"},
            headers=self.headers_a,
        )
        self.assertEqual(rej_resp.status_code, 200)
        self.assertEqual(rej_resp.json()["review_status"], "rejected")

        # Audit entries recorded for all 3 accepted review operations
        with Session(self.engine) as session:
            audits = list(
                session.exec(
                    select(AuditLog).where(
                        AuditLog.case_id == self.case_a_id,
                        AuditLog.action == "FINDING_REVIEW",
                    )
                ).all()
            )
            self.assertEqual(len(audits), 3)

    def test_review_optimistic_and_atomic_concurrency_conflict(self) -> None:
        finding = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            headers=self.headers_a,
        ).json()["items"][0]
        fid = finding["id"]
        stale_updated_at = finding["updated_at"]

        # Stale expected_status
        resp_bad_status = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/findings/{fid}/review",
            json={"status": "accepted", "expected_status": "needs_review"},
            headers=self.headers_a,
        )
        self.assertEqual(resp_bad_status.status_code, 409)

        # Simulate conditional UPDATE rowcount == 0 (lost race between SELECT and UPDATE)
        class _ZeroRowResult:
            rowcount = 0

        with Session(self.engine) as session:
            before_reviews = len(
                session.exec(
                    select(FindingReview).where(FindingReview.indicator_id == fid)
                ).all()
            )

        real_execute = Session.execute

        def _intercept_update(sess, statement, *args, **kwargs):
            if getattr(statement, "is_update", False):
                return _ZeroRowResult()
            return real_execute(sess, statement, *args, **kwargs)

        with patch.object(Session, "execute", _intercept_update):
            race_resp = self.client.post(
                f"/api/v1/cases/{self.case_a_id}/findings/{fid}/review",
                json={"status": "accepted", "expected_updated_at": stale_updated_at},
                headers=self.headers_a,
            )
        self.assertEqual(race_resp.status_code, 409)

        with Session(self.engine) as session:
            after_reviews = len(
                session.exec(
                    select(FindingReview).where(FindingReview.indicator_id == fid)
                ).all()
            )
            self.assertEqual(after_reviews, before_reviews)

        # First real review succeeds; replay with old expected_updated_at fails with 409
        ok = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/findings/{fid}/review",
            json={"status": "needs_review", "notes": "First reviewer"},
            headers=self.headers_a,
        )
        self.assertEqual(ok.status_code, 200)

        stale_replay = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/findings/{fid}/review",
            json={
                "status": "accepted",
                "expected_status": "needs_review",
                "expected_updated_at": stale_updated_at,
            },
            headers=self.headers_a,
        )
        self.assertEqual(stale_replay.status_code, 409)

    def test_timeline_ordering_filters_and_isolation(self) -> None:
        base_resp = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/timeline", headers=self.headers_a
        )
        self.assertEqual(base_resp.status_code, 200)
        body = base_resp.json()
        self.assertGreaterEqual(body["total"], 2)
        self.assertNotIn(self.ev_b1_id, base_resp.text)
        self.assertNotIn("stored_path", base_resp.text)

        # Inject two equal-timestamp events to verify deterministic tie-breaking by id asc,
        # plus one event poisoned with Case B references that must be suppressed.
        same_ts = datetime(2026, 5, 4, 12, 0, 0, tzinfo=timezone.utc)
        with Session(self.engine) as session:
            msg_b = session.exec(
                select(Message).where(Message.case_id == self.case_b_id)
            ).first()
            ind_b = session.exec(
                select(Indicator).where(Indicator.case_id == self.case_b_id)
            ).first()
            assert msg_b is not None and ind_b is not None

            te_z = TimelineEvent(
                id="00000000-0000-4000-8000-000000000202",
                case_id=self.case_a_id,
                evidence_file_id=self.ev_a1_id,
                event_time=same_ts,
                event_type="manual_note",
                description="Second tie-break event",
                importance=2,
                related_message_ids=[],
            )
            te_a = TimelineEvent(
                id="00000000-0000-4000-8000-000000000101",
                case_id=self.case_a_id,
                evidence_file_id=self.ev_b1_id,  # poisoned Case B evidence
                source_indicator_id=ind_b.id,  # poisoned Case B indicator
                event_time=same_ts,
                event_type="manual_note",
                description="First tie-break event with poisoned refs",
                importance=3,
                related_message_ids=[msg_b.id],  # poisoned Case B message
            )
            session.add(te_z)
            session.add(te_a)
            session.commit()

        tie_resp = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/timeline",
            params={
                "event_type": "manual_note",
                "date_from": same_ts.isoformat(),
                "date_to": (same_ts + timedelta(minutes=1)).isoformat(),
            },
            headers=self.headers_a,
        )
        self.assertEqual(tie_resp.status_code, 200)
        tie_items = tie_resp.json()["items"]
        self.assertEqual(
            [item["id"] for item in tie_items],
            [
                "00000000-0000-4000-8000-000000000101",
                "00000000-0000-4000-8000-000000000202",
            ],
        )
        # Poisoned foreign references must be hidden/nullified
        poisoned_item = tie_items[0]
        self.assertIsNone(poisoned_item["evidence_file_id"])
        self.assertIsNone(poisoned_item["source_indicator_id"])
        self.assertIsNone(poisoned_item["evidence"])
        self.assertIsNone(poisoned_item["finding"])
        self.assertEqual(poisoned_item["related_message_ids"], [])

        # Reversed date range -> 422
        bad_dates = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/timeline",
            params={
                "date_from": "2026-05-10T00:00:00Z",
                "date_to": "2026-05-01T00:00:00Z",
            },
            headers=self.headers_a,
        )
        self.assertEqual(bad_dates.status_code, 422)

    def test_mixed_live_and_snapshot_provenance_dedup_truncation_and_evidence_filter(
        self,
    ) -> None:
        live_ts = datetime(2026, 5, 5, 12, 0, tzinfo=timezone.utc)
        snap_ts = datetime(2026, 5, 4, 12, 0, tzinfo=timezone.utc)

        with Session(self.engine) as session:
            live_msg = Message(
                case_id=self.case_a_id,
                evidence_file_id=self.ev_a2_id,
                source="whatsapp",
                sender="ContactB",
                timestamp=live_ts,
                content="Live evidence B reference",
            )
            session.add(live_msg)
            session.flush()
            live_msg_id = live_msg.id

            # Finding points primary evidence_file_id to ev_a2 (live), while also holding
            # a frozen snapshot for ev_a1 AND a duplicate entry matching live_msg.
            mixed_ind = Indicator(
                case_id=self.case_a_id,
                evidence_file_id=self.ev_a2_id,
                indicator_type="secrecy_request",
                description="Mixed live ev_a2 + snapshot ev_a1 finding",
                detection_strength=0.75,
                strength_band="high",
                evidence_completeness=1.0,
                priority=PriorityLevel.MEDIUM,
                detector_type="rule",
                model_version="rules-v1",
                dedup_key="test-mixed-live-snap-key",
                review_status="accepted",
                evidence_stale=True,
                evidence_stale_at=datetime.now(timezone.utc),
                evidence_snapshot={
                    "by_evidence": {
                        self.ev_a1_id: {
                            "evidence_file_id": self.ev_a1_id,
                            "captured_at": "2026-05-04T15:00:00+00:00",
                            "reason": "whatsapp_reextracted",
                            "messages": [
                                {
                                    "message_id": "snap-only-a1",
                                    "evidence_file_id": self.ev_a1_id,
                                    "role": "primary",
                                    "sender": "ContactA",
                                    "timestamp": snap_ts.isoformat(),
                                    "content": "Snapshot evidence A reference",
                                    "content_sha256": "aaa111",
                                }
                            ],
                        },
                        self.ev_a2_id: {
                            "evidence_file_id": self.ev_a2_id,
                            "captured_at": "2026-05-05T15:00:00+00:00",
                            "reason": "whatsapp_reextracted",
                            "messages": [
                                {
                                    # Duplicate of live_msg (same id & evidence_file_id)
                                    "message_id": live_msg_id,
                                    "evidence_file_id": self.ev_a2_id,
                                    "role": "context",
                                    "sender": "ContactB",
                                    "timestamp": live_ts.isoformat(),
                                    "content": "Duplicate snapshot copy",
                                    "content_sha256": "dup222",
                                }
                            ],
                        },
                        self.ev_b1_id: {
                            # Poisoned foreign-case snapshot must never match or leak
                            "evidence_file_id": self.ev_b1_id,
                            "messages": [
                                {
                                    "message_id": "poison-b-msg",
                                    "evidence_file_id": self.ev_b1_id,
                                    "role": "primary",
                                    "content": "FOREIGN_MIXED_SECRET",
                                }
                            ],
                        },
                    }
                },
            )
            session.add(mixed_ind)
            session.flush()
            session.add(
                IndicatorMessage(
                    case_id=self.case_a_id,
                    indicator_id=mixed_ind.id,
                    message_id=live_msg_id,
                    role="primary",
                )
            )

            # Second finding with legacy top-level snapshot pointing to ev_a1 while top
            # Indicator.evidence_file_id points to ev_a2 (testing legacy SQL evidence filter).
            legacy_only_ind = Indicator(
                case_id=self.case_a_id,
                evidence_file_id=self.ev_a2_id,
                indicator_type="isolation_attempt",
                description="Legacy top-level snapshot matching ev_a1 filter",
                detection_strength=0.65,
                strength_band="moderate",
                evidence_completeness=0.5,
                priority=PriorityLevel.LOW,
                detector_type="rule",
                model_version="rules-v1",
                dedup_key="test-legacy-filter-key",
                review_status="accepted",
                evidence_stale=True,
                evidence_snapshot={
                    "evidence_file_id": self.ev_a1_id,
                    "messages": [
                        {
                            "message_id": "legacy-filter-m1",
                            "evidence_file_id": self.ev_a1_id,
                            "role": "primary",
                            "content": "Legacy ev_a1 message",
                        }
                    ],
                },
            )
            session.add(legacy_only_ind)

            # Third finding with 30 live messages + 30 snapshot messages (> 50 cap)
            cap_ind = Indicator(
                case_id=self.case_a_id,
                evidence_file_id=self.ev_a2_id,
                indicator_type="platform_migration",
                description="Over-50 mixed provenance cap finding",
                detection_strength=0.80,
                strength_band="high",
                evidence_completeness=1.0,
                priority=PriorityLevel.MEDIUM,
                detector_type="rule",
                model_version="rules-v1",
                dedup_key="test-over-50-mixed-cap-key",
                review_status="accepted",
                evidence_stale=True,
                evidence_snapshot={
                    "by_evidence": {
                        self.ev_a1_id: {
                            "evidence_file_id": self.ev_a1_id,
                            "messages": [
                                {
                                    "message_id": f"cap-snap-{idx:02d}",
                                    "evidence_file_id": self.ev_a1_id,
                                    "role": "context",
                                    "timestamp": (
                                        snap_ts + timedelta(minutes=idx)
                                    ).isoformat(),
                                    "content": f"Cap snap message {idx}",
                                }
                                for idx in range(30)
                            ],
                        }
                    }
                },
            )
            session.add(cap_ind)
            session.flush()

            for idx in range(30):
                m_cap = Message(
                    case_id=self.case_a_id,
                    evidence_file_id=self.ev_a2_id,
                    source="whatsapp",
                    sender="CapSender",
                    timestamp=live_ts + timedelta(minutes=idx),
                    content=f"Cap live message {idx}",
                )
                session.add(m_cap)
                session.flush()
                session.add(
                    IndicatorMessage(
                        case_id=self.case_a_id,
                        indicator_id=cap_ind.id,
                        message_id=m_cap.id,
                        role="context" if idx > 0 else "primary",
                    )
                )

            session.commit()
            mixed_id = mixed_ind.id
            legacy_only_id = legacy_only_ind.id
            cap_id = cap_ind.id

        # 1. Detail view of mixed_id includes both ev_a1 snapshot & ev_a2 live, deduplicated
        detail = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings/{mixed_id}",
            headers=self.headers_a,
        )
        self.assertEqual(detail.status_code, 200)
        self.assertNotIn("FOREIGN_MIXED_SECRET", detail.text)
        prov = detail.json()["provenance"]
        self.assertEqual(prov["source_messages_total"], 2)
        self.assertFalse(prov["source_messages_truncated"])
        src_msgs = prov["source_messages"]
        self.assertEqual(
            [m["message_id"] for m in src_msgs],
            ["snap-only-a1", live_msg_id],
        )
        self.assertEqual(src_msgs[0]["evidence_file_id"], self.ev_a1_id)
        self.assertTrue(src_msgs[0]["from_snapshot"])
        self.assertEqual(src_msgs[1]["evidence_file_id"], self.ev_a2_id)
        self.assertFalse(src_msgs[1]["from_snapshot"])
        self.assertEqual(
            {ef["evidence_id"] for ef in prov["evidence_files"]},
            {self.ev_a1_id, self.ev_a2_id},
        )
        self.assertEqual(len(prov["evidence_snapshots"]), 2)

        # 2. evidence_id=A matches mixed_id (snapshot), legacy_only_id (legacy snapshot), and cap_id
        list_ev_a1 = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            params={"evidence_id": self.ev_a1_id},
            headers=self.headers_a,
        )
        self.assertEqual(list_ev_a1.status_code, 200)
        ev_a1_ids = {it["id"] for it in list_ev_a1.json()["items"]}
        self.assertIn(mixed_id, ev_a1_ids)
        self.assertIn(legacy_only_id, ev_a1_ids)
        self.assertIn(cap_id, ev_a1_ids)
        self.assertEqual(list_ev_a1.json()["total"], len(list_ev_a1.json()["items"]))

        # evidence_id=B also returns mixed_id
        list_ev_a2 = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            params={"evidence_id": self.ev_a2_id},
            headers=self.headers_a,
        )
        self.assertEqual(list_ev_a2.status_code, 200)
        ev_a2_ids = {it["id"] for it in list_ev_a2.json()["items"]}
        self.assertIn(mixed_id, ev_a2_ids)

        # Foreign-case evidence_id never matches even though mixed_ind held a poisoned ev_b1 bucket
        list_ev_b1 = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            params={"evidence_id": self.ev_b1_id},
            headers=self.headers_a,
        )
        self.assertEqual(list_ev_b1.status_code, 200)
        self.assertEqual(list_ev_b1.json()["total"], 0)
        self.assertEqual(list_ev_b1.json()["items"], [])

        # 3. Combined > 50 cap truncation check
        cap_detail = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings/{cap_id}",
            headers=self.headers_a,
        )
        self.assertEqual(cap_detail.status_code, 200)
        cap_prov = cap_detail.json()["provenance"]
        self.assertEqual(cap_prov["source_messages_total"], 60)
        self.assertTrue(cap_prov["source_messages_truncated"])
        self.assertEqual(len(cap_prov["source_messages"]), 50)
        self.assertTrue(all(m["from_snapshot"] for m in cap_prov["source_messages"][:30]))
        self.assertTrue(all(not m["from_snapshot"] for m in cap_prov["source_messages"][30:]))

    def test_malformed_snapshots_handled_safely_without_500_or_leaks(self) -> None:
        with Session(self.engine) as session:
            bad_ind_1 = Indicator(
                case_id=self.case_a_id,
                evidence_file_id=self.ev_a2_id,
                indicator_type="secrecy_request",
                description="Malformed bucket mismatch snapshot",
                detection_strength=0.4,
                strength_band="low",
                evidence_completeness=0.5,
                priority=PriorityLevel.LOW,
                dedup_key="bad-snap-1",
                evidence_snapshot={
                    "by_evidence": {
                        # Bucket key claims ev_a1, inner ID smuggles ev_b1
                        self.ev_a1_id: {
                            "evidence_file_id": self.ev_b1_id,
                            "messages": [
                                {
                                    "message_id": "smuggled-b1",
                                    "content": "SMUGGLED_FOREIGN_DATA",
                                }
                            ],
                        },
                        "non-dict-bucket": "invalid",
                    }
                },
            )
            bad_ind_2 = Indicator(
                case_id=self.case_a_id,
                evidence_file_id=self.ev_a2_id,
                indicator_type="threats_coercion",
                description="Malformed scalar/list snapshot fields",
                detection_strength=0.4,
                strength_band="low",
                evidence_completeness=0.5,
                priority=PriorityLevel.LOW,
                dedup_key="bad-snap-2",
                evidence_snapshot={
                    "by_evidence": {
                        self.ev_a2_id: {
                            "evidence_file_id": self.ev_a2_id,
                            "messages": "not-a-list",
                        }
                    }
                },
            )
            bad_ind_3 = Indicator(
                case_id=self.case_a_id,
                evidence_file_id=self.ev_a2_id,
                indicator_type="emotional_manipulation",
                description="Raw non-object JSON snapshot",
                detection_strength=0.4,
                strength_band="low",
                evidence_completeness=0.5,
                priority=PriorityLevel.LOW,
                dedup_key="bad-snap-3",
                evidence_snapshot=None,
            )
            session.add_all([bad_ind_1, bad_ind_2, bad_ind_3])
            session.commit()
            id1, id2, id3 = bad_ind_1.id, bad_ind_2.id, bad_ind_3.id
            # Inject raw malformed JSON array directly into SQLite text column for bad_ind_3
            session.execute(
                text("UPDATE indicators SET evidence_snapshot = :raw WHERE id = :id"),
                {"raw": '["not-an-object"]', "id": id3},
            )
            session.commit()

        # Listing, detail, and evidence_id filter all return 200 without leaks
        for fid in (id1, id2, id3):
            resp = self.client.get(
                f"/api/v1/cases/{self.case_a_id}/findings/{fid}",
                headers=self.headers_a,
            )
            self.assertEqual(resp.status_code, 200)
            self.assertNotIn("SMUGGLED_FOREIGN_DATA", resp.text)
            self.assertNotIn(self.ev_b1_id, resp.text)

        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{self.case_a_id}/findings/{id1}",
                headers=self.headers_a,
            ).json()["provenance"]["evidence_snapshots"],
            [],
        )

        # Mismatched bucket claiming ev_a1 key + ev_b1 inner ID must NOT match ?evidence_id=ev_a1
        ev1_filter = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            params={"evidence_id": self.ev_a1_id},
            headers=self.headers_a,
        )
        self.assertEqual(ev1_filter.status_code, 200)
        self.assertNotIn(id1, {it["id"] for it in ev1_filter.json()["items"]})

    def test_review_rollback_on_post_update_failure(self) -> None:
        finding = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/findings",
            headers=self.headers_a,
        ).json()["items"][0]
        fid = finding["id"]
        orig_priority = finding["priority"]

        no_raise_client = TestClient(app, raise_server_exceptions=False)
        with patch(
            "app.api.routes.intelligence.audit",
            side_effect=RuntimeError("simulated audit write failure"),
        ):
            resp = no_raise_client.post(
                f"/api/v1/cases/{self.case_a_id}/findings/{fid}/review",
                json={
                    "status": "rejected",
                    "priority": (
                        PriorityLevel.LOW.value
                        if orig_priority != PriorityLevel.LOW.value
                        else PriorityLevel.HIGH.value
                    ),
                    "notes": "Should roll back cleanly",
                },
                headers=self.headers_a,
            )
        self.assertEqual(resp.status_code, 500)

        # Verify Indicator, FindingReview, and AuditLog were rolled back atomically
        with Session(self.engine) as session:
            ind = session.get(Indicator, fid)
            assert ind is not None
            self.assertEqual(ind.review_status, "pending")
            self.assertEqual(ind.priority.value, orig_priority)
            self.assertFalse(ind.priority_overridden)
            self.assertIsNone(ind.reviewed_by)
            self.assertIsNone(ind.reviewed_at)

            reviews = session.exec(
                select(FindingReview).where(FindingReview.indicator_id == fid)
            ).all()
            self.assertEqual(reviews, [])

            audits = session.exec(
                select(AuditLog).where(
                    AuditLog.case_id == self.case_a_id,
                    AuditLog.target_id == fid,
                    AuditLog.action == "FINDING_REVIEW",
                )
            ).all()
            self.assertEqual(audits, [])
