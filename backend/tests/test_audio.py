import io
import os
import tempfile
import unittest
import wave
from types import SimpleNamespace
from unittest.mock import MagicMock, patch

os.environ.setdefault("DATABASE_URL", "sqlite://")

from fastapi.testclient import TestClient
from sqlalchemy.pool import StaticPool
from sqlmodel import Session, SQLModel, create_engine, select

from app.core.config import settings
from app.core.database import get_session
from app.core.security import hash_password
from app.main import app
from app.models.database import Artifact, EvidenceFile, JobStatus, User, UserRole
from app.services.jobs import EXTRACTION_STATUS_MAP
from app.worker import run_once


def _make_wav_bytes(duration_sec: float, sample_rate: int = 8000) -> bytes:
    buf = io.BytesIO()
    nframes = int(duration_sec * sample_rate)
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(b"\x00\x00" * nframes)
    return buf.getvalue()


class AudioASRTests(unittest.TestCase):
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
                email="asr@example.org",
                password_hash=hash_password("asr-pass-123"),
                role=UserRole.INVESTIGATOR,
                active=True,
            )
            session.add(user)
            session.commit()

        self.client = TestClient(app)
        login_resp = self.client.post(
            "/api/v1/auth/login",
            json={"email": "asr@example.org", "password": "asr-pass-123"},
        )
        self.assertEqual(login_resp.status_code, 200)
        self.headers = {"Authorization": f"Bearer {login_resp.json()['access_token']}"}

        case_resp = self.client.post(
            "/api/v1/cases/",
            json={
                "title": "AUDIO_CASE",
                "settings": {"audioMaxSec": 5},
            },
            headers=self.headers,
        )
        self.assertEqual(case_resp.status_code, 201)
        self.case_id = case_resp.json()["id"]

    def tearDown(self) -> None:
        app.dependency_overrides.clear()
        self.data_dir_patcher.stop()
        self.temp_dir.cleanup()

    def test_audio_exceeding_max_sec_marked_needs_split_or_reject(self) -> None:
        long_wav = _make_wav_bytes(duration_sec=8.0)
        upload_resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("long.wav", long_wav, "audio/wav")},
            headers=self.headers,
        )
        self.assertEqual(upload_resp.status_code, 201)
        evidence_id = upload_resp.json()["evidence_id"]

        with patch("app.services.extract.audio.get_whisper_model") as mock_get_model:
            with Session(self.engine) as session:
                job = run_once(session)
                self.assertIsNotNone(job)
                self.assertEqual(job.status, JobStatus.FAILED)
                self.assertEqual(job.result_status, "needs_split_or_reject")

                evidence = session.get(EvidenceFile, evidence_id)
                self.assertEqual(evidence.processing_status, "needs_split_or_reject")
                artifacts = session.exec(
                    select(Artifact).where(Artifact.evidence_file_id == evidence_id)
                ).all()
                self.assertEqual(artifacts, [])
            mock_get_model.assert_not_called()

        jobs_resp = self.client.get(
            f"/api/v1/cases/{self.case_id}/jobs",
            headers=self.headers,
        )
        self.assertEqual(jobs_resp.status_code, 200)
        self.assertEqual(jobs_resp.json()[0]["result_status"], "needs_split_or_reject")
        self.assertEqual(
            jobs_resp.json()[0]["status_detail"]["code"],
            "needs_split_or_reject",
        )

    def test_audio_transcription_saves_transcript_segments(self) -> None:
        short_wav = _make_wav_bytes(duration_sec=2.0)
        upload_resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("clip.wav", short_wav, "audio/wav")},
            headers=self.headers,
        )
        self.assertEqual(upload_resp.status_code, 201)
        evidence_id = upload_resp.json()["evidence_id"]

        mock_model = MagicMock()
        mock_model.transcribe.return_value = (
            [
                SimpleNamespace(start=0.0, end=1.1, avg_logprob=-0.25, text=" MSG_TRUST_01 hello "),
                SimpleNamespace(start=1.1, end=2.0, avg_logprob=-0.35, text=" library study "),
            ],
            SimpleNamespace(language="en"),
        )

        with patch("app.services.extract.audio.get_whisper_model", return_value=mock_model) as mock_loader:
            with Session(self.engine) as session:
                job = run_once(session)
                self.assertEqual(job.status, JobStatus.DONE)
                self.assertEqual(job.result_status, "completed")

                evidence = session.get(EvidenceFile, evidence_id)
                self.assertEqual(evidence.processing_status, "completed")

                artifacts = session.exec(
                    select(Artifact)
                    .where(Artifact.evidence_file_id == evidence_id)
                    .order_by(Artifact.id)
                ).all()
                self.assertEqual(len(artifacts), 2)
                self.assertTrue(all(a.artifact_type == "transcript_segment" for a in artifacts))
                contents = {a.content: a.meta for a in artifacts}
                self.assertEqual(
                    contents["MSG_TRUST_01 hello"],
                    {"tStart": 0.0, "tEnd": 1.1, "avg_logprob": -0.25},
                )
                self.assertEqual(
                    contents["library study"],
                    {"tStart": 1.1, "tEnd": 2.0, "avg_logprob": -0.35},
                )
            mock_loader.assert_called_once_with(settings.ASR_MODEL_SIZE)

    def test_audio_low_logprob_sets_asr_low_conf_and_surfaces_status_mapping(self) -> None:
        self.assertEqual(
            {"parse_failed", "extract_ocr_empty", "asr_low_conf"}.issubset(
                EXTRACTION_STATUS_MAP.keys()
            ),
            True,
        )

        short_wav = _make_wav_bytes(duration_sec=2.0)
        upload_resp = self.client.post(
            f"/api/v1/cases/{self.case_id}/evidence",
            files={"file": ("noisy.wav", short_wav, "audio/wav")},
            headers=self.headers,
        )
        self.assertEqual(upload_resp.status_code, 201)
        evidence_id = upload_resp.json()["evidence_id"]

        mock_model = MagicMock()
        mock_model.transcribe.return_value = (
            [SimpleNamespace(start=0.0, end=1.8, avg_logprob=-1.8, text="unclear audio")],
            SimpleNamespace(language="en"),
        )

        with patch.object(settings, "ASR_MIN_LOGPROB", -1.0):
            with patch("app.services.extract.audio.get_whisper_model", return_value=mock_model):
                with Session(self.engine) as session:
                    job = run_once(session)
                    self.assertEqual(job.status, JobStatus.DONE)
                    self.assertEqual(job.result_status, "asr_low_conf")

                    evidence = session.get(EvidenceFile, evidence_id)
                    self.assertEqual(evidence.processing_status, "asr_low_conf")

                    artifacts = session.exec(
                        select(Artifact).where(Artifact.evidence_file_id == evidence_id)
                    ).all()
                    self.assertEqual(len(artifacts), 1)
                    self.assertEqual(artifacts[0].meta["avg_logprob"], -1.8)

        jobs_resp = self.client.get(
            f"/api/v1/cases/{self.case_id}/jobs",
            headers=self.headers,
        )
        self.assertEqual(jobs_resp.status_code, 200)
        job_item = jobs_resp.json()[0]
        self.assertEqual(job_item["result_status"], "asr_low_conf")
        self.assertEqual(job_item["status_detail"]["code"], "asr_low_conf")
        self.assertEqual(job_item["status_detail"]["severity"], "warning")


if __name__ == "__main__":
    unittest.main()
