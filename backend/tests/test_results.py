import json
import os
import tempfile
import unittest
from datetime import datetime, timedelta, timezone
from unittest.mock import patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy import event
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine

from app.api.routes.results import MAX_ENTITY_SOURCE_MESSAGES
from app.core.config import settings
from app.core.database import get_session
from app.core.security import generate_totp_code, generate_totp_secret, hash_password
from app.main import app
from app.models.database import (
    CaseMember,
    Entity,
    EntityLink,
    EntityMessage,
    EvidenceFile,
    JobStatus,
    Message,
    User,
    UserRole,
)
from app.worker import run_once


class SecureResultsAPITests(unittest.TestCase):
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
                email="results.a@example.org",
                password_hash=hash_password("pass-a-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            self.inv_b = User(
                email="results.b@example.org",
                password_hash=hash_password("pass-b-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            self.viewer_a = User(
                email="results.viewer@example.org",
                password_hash=hash_password("pass-viewer-123"),
                role=UserRole.VIEWER,
                active=True,
            )
            self.admin_user = User(
                email="results.admin@example.org",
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
        self.headers_a = self._auth_headers("results.a@example.org", "pass-a-123")
        self.headers_b = self._auth_headers("results.b@example.org", "pass-b-123")
        self.headers_viewer = self._auth_headers("results.viewer@example.org", "pass-viewer-123")
        self.headers_admin = self._auth_headers(
            "results.admin@example.org", "pass-admin-123", self.admin_secret
        )

        # Create Case A (with Viewer A as member) and Case B
        self.case_a_id = self.client.post(
            "/api/v1/cases/",
            json={"title": "RESULTS_CASE_A"},
            headers=self.headers_a,
        ).json()["id"]
        self.case_b_id = self.client.post(
            "/api/v1/cases/",
            json={"title": "RESULTS_CASE_B"},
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

        # Realistic WhatsApp chat exports uploaded & processed via worker for Case A and Case B
        chat_a1 = (
            "04/05/2026, 09:00 - Messages are end-to-end encrypted.\n"
            "04/05/2026, 14:30 - Asha: Contact me at asha@example.org or +91 98765 43210\n"
            "04/05/2026, 14:35 - Rohan: 100% confirmed, check @asha_123 on https://example.com\n"
        ).encode("utf-8")
        chat_a2 = (
            "05/05/2026, 10:15 - Asha: Second log with under_score literal token\n"
        ).encode("utf-8")
        # Case B intentionally shares asha@example.org and +91 98765 43210 to test isolation
        chat_b1 = (
            "06/05/2026, 11:00 - Asha: Case B contact asha@example.org and +91 98765 43210\n"
        ).encode("utf-8")

        up_a1 = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/evidence",
            files={"file": ("whatsapp_a1.txt", chat_a1, "text/plain")},
            data={"source_label": "phone_dump_1"},
            headers=self.headers_a,
        )
        self.assertEqual(up_a1.status_code, 201)
        self.ev_a1_id = up_a1.json()["evidence_id"]
        self.ev_a1_sha = up_a1.json()["sha256_hash"]

        up_a2 = self.client.post(
            f"/api/v1/cases/{self.case_a_id}/evidence",
            files={"file": ("whatsapp_a2.txt", chat_a2, "text/plain")},
            data={"source_label": "phone_dump_2"},
            headers=self.headers_a,
        )
        self.assertEqual(up_a2.status_code, 201)
        self.ev_a2_id = up_a2.json()["evidence_id"]

        up_b1 = self.client.post(
            f"/api/v1/cases/{self.case_b_id}/evidence",
            files={"file": ("whatsapp_b1.txt", chat_b1, "text/plain")},
            data={"source_label": "other_case_dump"},
            headers=self.headers_b,
        )
        self.assertEqual(up_b1.status_code, 201)
        self.ev_b1_id = up_b1.json()["evidence_id"]

        # Queue ANALYZE_CASE for both cases and execute all queued jobs via worker.run_once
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
            processed = 0
            while True:
                job = run_once(session)
                if job is None:
                    break
                self.assertEqual(job.status, JobStatus.DONE)
                processed += 1
            self.assertEqual(processed, 5)

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.data_dir_patcher.stop()
        self.temp_dir.cleanup()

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
            mfa = self.client.post(
                "/api/v1/auth/mfa/verify",
                json={
                    "challenge_token": body["challenge_token"],
                    "otp": generate_totp_code(totp_secret or ""),
                },
            )
            self.assertEqual(mfa.status_code, 200)
            return {"Authorization": f"Bearer {mfa.json()['access_token']}"}
        return {"Authorization": f"Bearer {body['access_token']}"}

    def test_messages_list_search_filters_pagination_and_provenance(self) -> None:
        resp = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages",
            headers=self.headers_a,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["case_id"], self.case_a_id)
        self.assertEqual(body["total"], 4)
        self.assertEqual(len(body["items"]), 4)

        # No internal storage paths or media_path exposed
        serialized = json.dumps(body)
        self.assertNotIn("stored_path", serialized)
        self.assertNotIn("media_path", serialized)
        self.assertNotIn(self.temp_dir.name, serialized)

        # Ordered chronologically
        timestamps = [item["timestamp"] for item in body["items"]]
        self.assertEqual(timestamps, sorted(timestamps))

        # Provenance populated from real EvidenceFile & raw_metadata
        msg_with_sender = body["items"][1]
        self.assertEqual(msg_with_sender["sender"], "Asha")
        self.assertEqual(msg_with_sender["source"], "whatsapp")
        prov = msg_with_sender["provenance"]
        self.assertEqual(prov["case_id"], self.case_a_id)
        self.assertEqual(prov["evidence_id"], self.ev_a1_id)
        self.assertEqual(prov["line_start"], 2)
        self.assertEqual(prov["line_end"], 2)
        self.assertEqual(prov["ts_raw"], "04/05/2026, 14:30")
        self.assertEqual(prov["tz"], "Asia/Kolkata")
        self.assertEqual(prov["evidence"]["original_filename"], "whatsapp_a1.txt")
        self.assertEqual(prov["evidence"]["source_label"], "phone_dump_1")
        self.assertEqual(prov["evidence"]["sha256_hash"], self.ev_a1_sha)

        # Individual message retrieval (both case-scoped and object-ID endpoints)
        msg_id = msg_with_sender["id"]
        by_case = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages/{msg_id}",
            headers=self.headers_a,
        )
        by_id = self.client.get(
            f"/api/v1/messages/{msg_id}",
            headers=self.headers_a,
        )
        self.assertEqual(by_case.status_code, 200)
        self.assertEqual(by_id.status_code, 200)
        self.assertEqual(by_case.json()["id"], msg_id)
        self.assertEqual(by_id.json()["provenance"]["evidence"]["original_filename"], "whatsapp_a1.txt")

        # Filter by evidence_id
        ev2_only = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages",
            params={"evidence_id": self.ev_a2_id},
            headers=self.headers_a,
        )
        self.assertEqual(ev2_only.status_code, 200)
        self.assertEqual(ev2_only.json()["total"], 1)
        self.assertEqual(
            ev2_only.json()["items"][0]["provenance"]["evidence"]["original_filename"],
            "whatsapp_a2.txt",
        )

        # Cross-case evidence_id passed as filter yields 0 results without leaking Case B data
        cross_ev_filter = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages",
            params={"evidence_id": self.ev_b1_id},
            headers=self.headers_a,
        )
        self.assertEqual(cross_ev_filter.status_code, 200)
        self.assertEqual(cross_ev_filter.json()["total"], 0)
        self.assertEqual(cross_ev_filter.json()["items"], [])

        # Search message content including literal LIKE wildcards (% and _)
        pct_search = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages",
            params={"q": "100%"},
            headers=self.headers_a,
        )
        self.assertEqual(pct_search.status_code, 200)
        self.assertEqual(pct_search.json()["total"], 1)
        self.assertEqual(pct_search.json()["items"][0]["sender"], "Rohan")

        underscore_search = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages",
            params={"q": "under_score"},
            headers=self.headers_a,
        )
        self.assertEqual(underscore_search.status_code, 200)
        self.assertEqual(underscore_search.json()["total"], 1)

        # Filter by sender and source
        asha_msgs = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages",
            params={"sender": "asha", "source": "WHATSAPP"},
            headers=self.headers_a,
        )
        self.assertEqual(asha_msgs.status_code, 200)
        self.assertEqual(asha_msgs.json()["total"], 2)

        # Date range filter (IST 09:00 = 03:30 UTC is excluded; 14:30 = 09:00 UTC and 14:35 = 09:05 UTC match)
        may4_msgs = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages",
            params={
                "date_from": "2026-05-04T08:59:00Z",
                "date_to": "2026-05-04T23:59:59Z",
            },
            headers=self.headers_a,
        )
        self.assertEqual(may4_msgs.status_code, 200)
        self.assertEqual(may4_msgs.json()["total"], 2)

        # Pagination slice checks
        p1 = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages",
            params={"limit": 2, "offset": 0},
            headers=self.headers_a,
        ).json()
        p2 = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages",
            params={"limit": 2, "offset": 2},
            headers=self.headers_a,
        ).json()
        p3 = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages",
            params={"limit": 2, "offset": 10},
            headers=self.headers_a,
        ).json()
        self.assertEqual(p1["total"], 4)
        self.assertEqual(len(p1["items"]), 2)
        self.assertEqual(len(p2["items"]), 2)
        self.assertEqual(p3["total"], 4)
        self.assertEqual(p3["items"], [])
        self.assertEqual(
            [m["id"] for m in p1["items"] + p2["items"]],
            [m["id"] for m in body["items"]],
        )

    def test_entities_list_search_filters_provenance_and_links(self) -> None:
        resp = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/entities",
            headers=self.headers_a,
        )
        self.assertEqual(resp.status_code, 200)
        body = resp.json()
        self.assertEqual(body["case_id"], self.case_a_id)
        # Expected entities in Case A: Asha, Rohan, asha@example.org, 919876543210, @asha_123, https://example.com
        self.assertEqual(body["total"], 6)

        serialized = json.dumps(body)
        self.assertNotIn("stored_path", serialized)
        self.assertNotIn(self.temp_dir.name, serialized)

        # Filter by entity_type
        phones = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/entities",
            params={"entity_type": "phone"},
            headers=self.headers_a,
        )
        self.assertEqual(phones.status_code, 200)
        self.assertEqual(phones.json()["total"], 1)
        phone_ent = phones.json()["items"][0]
        self.assertEqual(phone_ent["normalized_value"], "919876543210")
        self.assertEqual(len(phone_ent["source_message_ids"]), 1)
        self.assertEqual(
            phone_ent["provenance"]["evidence_files"][0]["original_filename"],
            "whatsapp_a1.txt",
        )
        self.assertEqual(
            phone_ent["provenance"]["source_messages"][0]["evidence_file_id"],
            self.ev_a1_id,
        )

        # Filter by q across value / normalized_value
        email_search = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/entities",
            params={"q": "asha@example"},
            headers=self.headers_a,
        )
        self.assertEqual(email_search.status_code, 200)
        self.assertEqual(email_search.json()["total"], 1)
        email_ent = email_search.json()["items"][0]

        # Filter by evidence_id (ev_a2 only has Asha)
        ev2_entities = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/entities",
            params={"evidence_id": self.ev_a2_id},
            headers=self.headers_a,
        )
        self.assertEqual(ev2_entities.status_code, 200)
        self.assertEqual(ev2_entities.json()["total"], 1)
        self.assertEqual(ev2_entities.json()["items"][0]["normalized_value"], "asha")
        ev_filenames = {
            ev["original_filename"]
            for ev in ev2_entities.json()["items"][0]["provenance"]["evidence_files"]
        }
        self.assertEqual(ev_filenames, {"whatsapp_a1.txt", "whatsapp_a2.txt"})

        # Add a real EntityLink in Case A and confirm GET /entities/{id} and /cases/{id}/entities/{id} surface it
        with Session(self.engine) as session:
            link = EntityLink(
                case_id=self.case_a_id,
                source_entity_id=email_ent["id"],
                target_entity_id=phone_ent["id"],
                relation_type="co_mentioned_with",
                confidence=0.9,
                evidence="Same WhatsApp message",
            )
            session.add(link)
            session.commit()

        ent_detail_case = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/entities/{email_ent['id']}",
            headers=self.headers_a,
        )
        ent_detail_obj = self.client.get(
            f"/api/v1/entities/{email_ent['id']}",
            headers=self.headers_a,
        )
        self.assertEqual(ent_detail_case.status_code, 200)
        self.assertEqual(ent_detail_obj.status_code, 200)
        self.assertEqual(len(ent_detail_obj.json()["provenance"]["links"]), 1)
        self.assertEqual(
            ent_detail_obj.json()["provenance"]["links"][0]["relation_type"],
            "co_mentioned_with",
        )

    def test_unlinked_provenance_never_fabricated_and_empty_case(self) -> None:
        empty_case_id = self.client.post(
            "/api/v1/cases/",
            json={"title": "EMPTY_RESULTS_CASE"},
            headers=self.headers_a,
        ).json()["id"]

        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{empty_case_id}/messages", headers=self.headers_a
            ).json(),
            {"case_id": empty_case_id, "total": 0, "limit": 50, "offset": 0, "items": []},
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{empty_case_id}/entities", headers=self.headers_a
            ).json(),
            {"case_id": empty_case_id, "total": 0, "limit": 50, "offset": 0, "items": []},
        )

        # Insert message without evidence_file_id and entity without source_message_ids
        with Session(self.engine) as session:
            unlinked_msg = Message(
                case_id=empty_case_id,
                evidence_file_id=None,
                source="manual_import",
                content="Unlinked message note",
                raw_metadata=None,
            )
            unlinked_ent = Entity(
                case_id=empty_case_id,
                entity_type="username",
                value="@orphan",
                normalized_value="@orphan",
                source_message_ids=None,
            )
            session.add(unlinked_msg)
            session.add(unlinked_ent)
            session.commit()
            session.refresh(unlinked_msg)
            session.refresh(unlinked_ent)
            msg_id = unlinked_msg.id
            ent_id = unlinked_ent.id

        msg_body = self.client.get(
            f"/api/v1/messages/{msg_id}", headers=self.headers_a
        ).json()
        self.assertIsNone(msg_body["provenance"]["evidence_id"])
        self.assertIsNone(msg_body["provenance"]["evidence"])
        self.assertIsNone(msg_body["provenance"]["line_start"])

        ent_body = self.client.get(
            f"/api/v1/entities/{ent_id}", headers=self.headers_a
        ).json()
        self.assertEqual(ent_body["source_message_ids"], [])
        self.assertEqual(ent_body["provenance"]["source_messages"], [])
        self.assertEqual(ent_body["provenance"]["evidence_files"], [])
        self.assertEqual(ent_body["provenance"]["links"], [])

    def test_cross_case_isolation_rbac_and_invalid_parameters(self) -> None:
        case_a_msg_id = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages", headers=self.headers_a
        ).json()["items"][0]["id"]
        case_a_email_id = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/entities",
            params={"entity_type": "email"},
            headers=self.headers_a,
        ).json()["items"][0]["id"]
        case_b_email_id = self.client.get(
            f"/api/v1/cases/{self.case_b_id}/entities",
            params={"entity_type": "email"},
            headers=self.headers_b,
        ).json()["items"][0]["id"]

        # Same email exists in Case A and Case B as strictly separate entities
        self.assertNotEqual(case_a_email_id, case_b_email_id)
        case_b_entities = self.client.get(
            f"/api/v1/cases/{self.case_b_id}/entities", headers=self.headers_b
        ).json()
        for ent in case_b_entities["items"]:
            for ev_meta in ent["provenance"]["evidence_files"]:
                self.assertEqual(ev_meta["original_filename"], "whatsapp_b1.txt")

        # 1. Unauthenticated requests -> 401
        for path in (
            f"/api/v1/cases/{self.case_a_id}/messages",
            f"/api/v1/cases/{self.case_a_id}/messages/{case_a_msg_id}",
            f"/api/v1/messages/{case_a_msg_id}",
            f"/api/v1/cases/{self.case_a_id}/entities",
            f"/api/v1/cases/{self.case_a_id}/entities/{case_a_email_id}",
            f"/api/v1/entities/{case_a_email_id}",
        ):
            self.assertEqual(self.client.get(path).status_code, 401, path)

        # 2. Non-member Investigator B & non-member MFA-authenticated Admin denied (403) on Case A & object IDs
        for headers in (self.headers_b, self.headers_admin):
            for path in (
                f"/api/v1/cases/{self.case_a_id}/messages",
                f"/api/v1/cases/{self.case_a_id}/messages/{case_a_msg_id}",
                f"/api/v1/messages/{case_a_msg_id}",
                f"/api/v1/cases/{self.case_a_id}/entities",
                f"/api/v1/cases/{self.case_a_id}/entities/{case_a_email_id}",
                f"/api/v1/entities/{case_a_email_id}",
            ):
                self.assertEqual(self.client.get(path, headers=headers).status_code, 403, path)

        # 3. Cross-case nested ID lookup returns 404 (User B is member of Case B, asking for Case A's object)
        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{self.case_b_id}/messages/{case_a_msg_id}",
                headers=self.headers_b,
            ).status_code,
            404,
        )
        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{self.case_b_id}/entities/{case_a_email_id}",
                headers=self.headers_b,
            ).status_code,
            404,
        )

        # 4. Viewer member can read Case A results (200), but still cannot create/upload/analyze (403)
        for path in (
            f"/api/v1/cases/{self.case_a_id}/messages",
            f"/api/v1/messages/{case_a_msg_id}",
            f"/api/v1/cases/{self.case_a_id}/entities",
            f"/api/v1/entities/{case_a_email_id}",
        ):
            self.assertEqual(self.client.get(path, headers=self.headers_viewer).status_code, 200, path)

        self.assertEqual(
            self.client.post(
                f"/api/v1/cases/{self.case_a_id}/analyze",
                headers=self.headers_viewer,
            ).status_code,
            403,
        )
        self.assertEqual(
            self.client.post(
                f"/api/v1/cases/{self.case_a_id}/evidence",
                files={"file": ("v.txt", b"viewer blocked", "text/plain")},
                headers=self.headers_viewer,
            ).status_code,
            403,
        )

        # 5. Admin added as CaseMember CAN read Case A results (200)
        with Session(self.engine) as session:
            session.add(
                CaseMember(
                    case_id=self.case_a_id,
                    user_id=self.admin_user.id,
                    role=UserRole.ADMIN,
                )
            )
            session.commit()
        self.assertEqual(
            self.client.get(
                f"/api/v1/cases/{self.case_a_id}/messages",
                headers=self.headers_admin,
            ).status_code,
            200,
        )

        # 6. Invalid IDs (404) & invalid pagination/filter parameters (422)
        for missing_path in (
            "/api/v1/cases/missing-case/messages",
            "/api/v1/cases/missing-case/entities",
            f"/api/v1/cases/{self.case_a_id}/messages/missing-msg",
            f"/api/v1/cases/{self.case_a_id}/entities/missing-ent",
            "/api/v1/messages/missing-msg",
            "/api/v1/entities/missing-ent",
        ):
            self.assertEqual(
                self.client.get(missing_path, headers=self.headers_a).status_code,
                404,
                missing_path,
            )

        for bad_params in (
            {"limit": 0},
            {"limit": 201},
            {"offset": -1},
            {"date_from": "not-a-date"},
            {"date_from": "2026-05-10T00:00:00Z", "date_to": "2026-05-01T00:00:00Z"},
        ):
            self.assertEqual(
                self.client.get(
                    f"/api/v1/cases/{self.case_a_id}/messages",
                    params=bad_params,
                    headers=self.headers_a,
                ).status_code,
                422,
                bad_params,
            )

        for bad_ent_params in ({"limit": 0}, {"limit": 201}, {"offset": -1}):
            self.assertEqual(
                self.client.get(
                    f"/api/v1/cases/{self.case_a_id}/entities",
                    params=bad_ent_params,
                    headers=self.headers_a,
                ).status_code,
                422,
                bad_ent_params,
            )

        # Non-UTC offset (+05:30) and naive UTC date filters
        ist_msgs = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages",
            params={
                "date_from": "2026-05-04T14:29:00+05:30",
                "date_to": "2026-05-04T14:36:00+05:30",
            },
            headers=self.headers_a,
        )
        self.assertEqual(ist_msgs.status_code, 200)
        self.assertEqual(ist_msgs.json()["total"], 2)

        naive_msgs = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/messages",
            params={
                "date_from": "2026-05-05T04:40:00",
                "date_to": "2026-05-05T04:50:00",
            },
            headers=self.headers_a,
        )
        self.assertEqual(naive_msgs.status_code, 200)
        self.assertEqual(naive_msgs.json()["total"], 1)

    def test_raw_metadata_allowlist_and_malformed_cross_case_provenance_blocked(self) -> None:
        case_b_msg_id = self.client.get(
            f"/api/v1/cases/{self.case_b_id}/messages", headers=self.headers_b
        ).json()["items"][0]["id"]
        case_b_ent_id = self.client.get(
            f"/api/v1/cases/{self.case_b_id}/entities", headers=self.headers_b
        ).json()["items"][0]["id"]

        with Session(self.engine) as session:
            # Message in Case A with disallowed raw_metadata keys, wrong types, and Case B evidence_file_id
            poisoned_msg = Message(
                case_id=self.case_a_id,
                evidence_file_id=self.ev_b1_id,
                source="whatsapp",
                sender="PoisonTest",
                content="Poisoned provenance test",
                raw_metadata={
                    "line_start": 7,
                    "line_end": True,  # bool must NOT pass int check
                    "ts_raw": "04/05/2026, 15:00",
                    "tz": 12345,  # non-str must be stripped
                    "is_system": False,
                    "stored_path": "/secret/disk/path",
                    "internal_token": "leak-me-not",
                },
            )
            session.add(poisoned_msg)
            session.flush()

            valid_msg = Message(
                case_id=self.case_a_id,
                evidence_file_id=self.ev_a1_id,
                source="whatsapp",
                sender="CleanMsg",
                content="Valid Case A message",
            )
            session.add(valid_msg)
            session.flush()

            case_a_ent_other = Entity(
                case_id=self.case_a_id,
                entity_type="username",
                value="@valid_partner",
                normalized_value="@valid_partner",
                source_message_ids=[valid_msg.id],
            )
            # Legacy entity with duplicate Case A IDs, Case B ID, and missing ID
            poisoned_ent = Entity(
                case_id=self.case_a_id,
                entity_type="username",
                value="@poisoned_legacy",
                normalized_value="@poisoned_legacy",
                source_message_ids=[valid_msg.id, valid_msg.id, case_b_msg_id, "missing-id"],
            )
            # Normalized Case A entity that also receives deliberate direct-ORM cross-case EntityMessage rows
            orm_poisoned_ent = Entity(
                case_id=self.case_a_id,
                entity_type="username",
                value="@orm_cross_case",
                normalized_value="@orm_cross_case",
                source_message_ids=[valid_msg.id],
            )
            session.add(case_a_ent_other)
            session.add(poisoned_ent)
            session.add(orm_poisoned_ent)
            session.flush()

            session.add(
                EntityMessage(
                    case_id=self.case_a_id,
                    entity_id=orm_poisoned_ent.id,
                    message_id=valid_msg.id,
                )
            )
            # Deliberately bypass service layer with direct-ORM cross-case EntityMessage rows
            session.add(
                EntityMessage(
                    case_id=self.case_a_id,
                    entity_id=orm_poisoned_ent.id,
                    message_id=case_b_msg_id,
                )
            )

            # One valid Case A EntityLink + one malformed link with Case B target_entity_id
            session.add(
                EntityLink(
                    case_id=self.case_a_id,
                    source_entity_id=poisoned_ent.id,
                    target_entity_id=case_a_ent_other.id,
                    relation_type="valid_link",
                )
            )
            session.add(
                EntityLink(
                    case_id=self.case_a_id,
                    source_entity_id=poisoned_ent.id,
                    target_entity_id=case_b_ent_id,
                    relation_type="cross_case_leak_attempt",
                )
            )
            session.commit()
            p_msg_id = poisoned_msg.id
            p_ent_id = poisoned_ent.id
            orm_p_ent_id = orm_poisoned_ent.id
            v_msg_id = valid_msg.id

        msg_resp = self.client.get(
            f"/api/v1/messages/{p_msg_id}", headers=self.headers_a
        )
        self.assertEqual(msg_resp.status_code, 200)
        msg_body = msg_resp.json()
        self.assertIsNone(msg_body["evidence_file_id"])
        self.assertIsNone(msg_body["provenance"]["evidence_id"])
        self.assertIsNone(msg_body["provenance"]["evidence"])
        self.assertEqual(
            msg_body["raw_metadata"],
            {"line_start": 7, "ts_raw": "04/05/2026, 15:00", "is_system": False},
        )
        self.assertNotIn("stored_path", json.dumps(msg_body))
        self.assertNotIn("internal_token", json.dumps(msg_body))

        ent_resp = self.client.get(
            f"/api/v1/entities/{p_ent_id}", headers=self.headers_a
        )
        self.assertEqual(ent_resp.status_code, 200)
        ent_body = ent_resp.json()
        # Deduplicated and restricted strictly to Case A
        self.assertEqual(ent_body["source_message_ids"], [v_msg_id])
        self.assertEqual(ent_body["provenance"]["source_messages_total"], 1)
        self.assertFalse(ent_body["provenance"]["source_messages_truncated"])
        self.assertNotIn(case_b_msg_id, json.dumps(ent_body))
        self.assertEqual(
            [lk["relation_type"] for lk in ent_body["provenance"]["links"]],
            ["valid_link"],
        )
        self.assertNotIn(case_b_ent_id, json.dumps(ent_body))

        # Direct-ORM cross-case EntityMessage is excluded from both detail hydration and evidence filter
        orm_detail = self.client.get(
            f"/api/v1/entities/{orm_p_ent_id}", headers=self.headers_a
        ).json()
        self.assertEqual(orm_detail["source_message_ids"], [v_msg_id])
        self.assertEqual(orm_detail["provenance"]["source_messages_total"], 1)
        self.assertNotIn(case_b_msg_id, json.dumps(orm_detail))

        orm_filtered = self.client.get(
            f"/api/v1/cases/{self.case_a_id}/entities",
            params={"evidence_id": self.ev_b1_id},
            headers=self.headers_a,
        ).json()
        self.assertEqual(orm_filtered["total"], 0)
        self.assertEqual(orm_filtered["items"], [])

    def test_large_over_1000_messages_provenance_bounded_and_query_count_constant(self) -> None:
        scale_case_id = self.client.post(
            "/api/v1/cases/",
            json={"title": "SCALE_TEST_CASE"},
            headers=self.headers_a,
        ).json()["id"]

        with Session(self.engine) as session:
            ev1 = EvidenceFile(
                case_id=scale_case_id,
                original_filename="part1.txt",
                stored_path="/tmp/part1.txt",
                file_type="txt",
                sha256_hash="1" * 64,
            )
            ev2 = EvidenceFile(
                case_id=scale_case_id,
                original_filename="part2.txt",
                stored_path="/tmp/part2.txt",
                file_type="txt",
                sha256_hash="2" * 64,
            )
            ev3 = EvidenceFile(
                case_id=scale_case_id,
                original_filename="part3.txt",
                stored_path="/tmp/part3.txt",
                file_type="txt",
                sha256_hash="3" * 64,
            )
            session.add_all([ev1, ev2, ev3])
            session.flush()
            ev_ids = [ev1.id, ev2.id, ev3.id]

            base_ts = datetime(2026, 6, 1, 0, 0, tzinfo=timezone.utc)
            msg_objs = [
                Message(
                    case_id=scale_case_id,
                    evidence_file_id=ev_ids[i % 3],
                    source="whatsapp",
                    sender="HeavySender",
                    timestamp=base_ts + timedelta(seconds=i),
                    content=f"Scaled message #{i}",
                )
                for i in range(1200)
            ]
            session.add_all(msg_objs)
            session.flush()
            msg_ids = [m.id for m in msg_objs]

            # Normalized entity_messages entity with 1,200 references
            heavy_ent = Entity(
                case_id=scale_case_id,
                entity_type="person",
                value="HeavySender",
                normalized_value="heavysender",
                confidence=0.9,
                first_seen_at=base_ts,
                source_message_ids=msg_ids,
            )
            # Legacy entity with 1,200 JSON source_message_ids (+ duplicates) and no EntityMessage rows
            legacy_heavy_ent = Entity(
                case_id=scale_case_id,
                entity_type="username",
                value="@legacy_heavy",
                normalized_value="@legacy_heavy",
                confidence=0.95,
                first_seen_at=base_ts,
                source_message_ids=msg_ids + msg_ids[:50],
            )
            session.add_all([heavy_ent, legacy_heavy_ent])
            session.flush()
            session.add_all(
                [
                    EntityMessage(
                        case_id=scale_case_id,
                        entity_id=heavy_ent.id,
                        message_id=mid,
                    )
                    for mid in msg_ids
                ]
            )

            # Create 40 extra entities linked to first message for pagination + query-count tests
            extra_ents = [
                Entity(
                    case_id=scale_case_id,
                    entity_type="email",
                    value=f"user{idx:03d}@example.org",
                    normalized_value=f"user{idx:03d}@example.org",
                    confidence=0.95,
                    first_seen_at=base_ts + timedelta(minutes=idx + 1),
                    source_message_ids=[msg_ids[idx % 3]],
                )
                for idx in range(40)
            ]
            session.add_all(extra_ents)
            session.flush()
            session.add_all(
                [
                    EntityMessage(
                        case_id=scale_case_id,
                        entity_id=ent.id,
                        message_id=msg_ids[idx % 3],
                    )
                    for idx, ent in enumerate(extra_ents)
                ]
            )
            session.commit()
            heavy_ent_id = heavy_ent.id
            legacy_heavy_id = legacy_heavy_ent.id
            ev1_id = ev1.id
            ev2_id = ev2.id
            ev3_id = ev3.id

        # Multi-evidence entity appears under every linked evidence_id filter
        for ev_filter_id in (ev1_id, ev2_id, ev3_id):
            ev_filtered = self.client.get(
                f"/api/v1/cases/{scale_case_id}/entities",
                params={"evidence_id": ev_filter_id, "entity_type": "person"},
                headers=self.headers_a,
            ).json()
            self.assertEqual(ev_filtered["total"], 1)
            self.assertEqual(ev_filtered["items"][0]["id"], heavy_ent_id)

        # 1. Both normalized (>1000 EntityMessage) and legacy (>1000 JSON) bound payloads & preserve all evidence files
        for eid in (heavy_ent_id, legacy_heavy_id):
            detail = self.client.get(
                f"/api/v1/cases/{scale_case_id}/entities/{eid}",
                headers=self.headers_a,
            )
            self.assertEqual(detail.status_code, 200)
            body = detail.json()
            self.assertEqual(len(body["source_message_ids"]), MAX_ENTITY_SOURCE_MESSAGES)
            self.assertEqual(len(body["provenance"]["source_messages"]), MAX_ENTITY_SOURCE_MESSAGES)
            self.assertEqual(body["provenance"]["source_messages_total"], 1200)
            self.assertTrue(body["provenance"]["source_messages_truncated"])
            self.assertEqual(
                {ev["original_filename"] for ev in body["provenance"]["evidence_files"]},
                {"part1.txt", "part2.txt", "part3.txt"},
            )

        # 2. SQL EXISTS filtering by evidence_id combined with pagination (limit + offset)
        executed: list[str] = []

        def _capture_sql(conn, cursor, statement, parameters, context, executemany):
            executed.append(statement)

        event.listen(self.engine, "before_cursor_execute", _capture_sql)
        try:
            page_5 = self.client.get(
                f"/api/v1/cases/{scale_case_id}/entities",
                params={"evidence_id": ev2_id, "entity_type": "email", "limit": 5, "offset": 0},
                headers=self.headers_a,
            )
            queries_5 = len(executed)
            self.assertEqual(page_5.status_code, 200)
            self.assertEqual(page_5.json()["total"], 13)
            self.assertEqual(len(page_5.json()["items"]), 5)
            # Confirm SQL EXISTS against entity_messages ran rather than full-table Python scan
            self.assertTrue(any("EXISTS" in sql and "entity_messages" in sql for sql in executed))

            executed.clear()
            page_40 = self.client.get(
                f"/api/v1/cases/{scale_case_id}/entities",
                params={"entity_type": "email", "limit": 40, "offset": 0},
                headers=self.headers_a,
            )
            queries_40 = len(executed)
            self.assertEqual(page_40.status_code, 200)
            self.assertEqual(len(page_40.json()["items"]), 40)
            # Bounded O(1) query count regardless of page size (no N+1)
            self.assertLessEqual(queries_40, 12)
            self.assertEqual(queries_5, queries_40)

            page_next = self.client.get(
                f"/api/v1/cases/{scale_case_id}/entities",
                params={"evidence_id": ev2_id, "entity_type": "email", "limit": 5, "offset": 10},
                headers=self.headers_a,
            )
            self.assertEqual(page_next.status_code, 200)
            self.assertEqual(page_next.json()["total"], 13)
            self.assertEqual(len(page_next.json()["items"]), 3)
        finally:
            event.remove(self.engine, "before_cursor_execute", _capture_sql)


if __name__ == "__main__":
    unittest.main()
