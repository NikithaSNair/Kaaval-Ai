import wave
from pathlib import Path
from typing import Any, List, Optional, Tuple

from sqlmodel import Session, delete

from app.core.config import settings
from app.models.database import Artifact

try:
    from faster_whisper import WhisperModel
except ImportError:  # pragma: no cover - optional at import time until installed
    WhisperModel = None  # type: ignore[assignment]

AUDIO_EXTENSIONS = {"wav", "mp3", "m4a", "ogg"}


def get_audio_duration_seconds(file_path: Path, file_type: Optional[str] = None) -> float:
    """Return audio duration in seconds using stdlib wave or PyAV."""
    if file_type == "wav":
        with wave.open(str(file_path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate <= 0:
                raise ValueError("Invalid WAV framerate")
            return frames / float(rate)

    try:
        with wave.open(str(file_path), "rb") as wf:
            frames = wf.getnframes()
            rate = wf.getframerate()
            if rate > 0:
                return frames / float(rate)
    except wave.Error:
        pass

    import av

    with av.open(str(file_path)) as container:
        if container.duration is not None:
            return float(container.duration) / 1_000_000.0
        for stream in container.streams.audio:
            if stream.duration is not None and stream.time_base is not None:
                return float(stream.duration * stream.time_base)
    raise ValueError("Unable to determine audio duration")


def get_whisper_model(model_size: str) -> Any:
    """Instantiate a faster-whisper model for CPU inference."""
    if WhisperModel is None:
        raise RuntimeError("faster-whisper is not installed")
    return WhisperModel(model_size, device="cpu", compute_type="int8")


def extract_audio_file(
    session: Session,
    *,
    case_id: str,
    evidence_file_id: str,
    file_path: Path,
    file_type: str,
    audio_max_sec: int = 300,
    min_logprob: Optional[float] = None,
    model_size: Optional[str] = None,
) -> Tuple[str, List[Artifact]]:
    """Transcribe audio with faster-whisper if within audioMaxSec; return (status, artifacts)."""
    duration_sec = get_audio_duration_seconds(file_path, file_type=file_type)
    if duration_sec > audio_max_sec:
        return "needs_split_or_reject", []

    resolved_model_size = model_size or settings.ASR_MODEL_SIZE
    resolved_min_logprob = (
        min_logprob if min_logprob is not None else settings.ASR_MIN_LOGPROB
    )

    model = get_whisper_model(resolved_model_size)
    raw_segments, _info = model.transcribe(str(file_path))
    segments = list(raw_segments)

    session.exec(
        delete(Artifact).where(
            Artifact.evidence_file_id == evidence_file_id,
            Artifact.artifact_type == "transcript_segment",
        )
    )

    artifacts: List[Artifact] = []
    logprobs: List[float] = []
    for seg in segments:
        t_start = float(getattr(seg, "start", 0.0))
        t_end = float(getattr(seg, "end", 0.0))
        avg_logprob = float(getattr(seg, "avg_logprob", 0.0))
        text = (getattr(seg, "text", "") or "").strip()

        artifact = Artifact(
            case_id=case_id,
            evidence_file_id=evidence_file_id,
            artifact_type="transcript_segment",
            content=text,
            meta={
                "tStart": t_start,
                "tEnd": t_end,
                "avg_logprob": avg_logprob,
            },
        )
        session.add(artifact)
        artifacts.append(artifact)
        logprobs.append(avg_logprob)

    session.flush()

    if not logprobs:
        return "asr_low_conf", artifacts

    mean_logprob = sum(logprobs) / len(logprobs)
    if mean_logprob < resolved_min_logprob or min(logprobs) < resolved_min_logprob:
        return "asr_low_conf", artifacts

    return "completed", artifacts
