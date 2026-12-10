import os
import shutil
import stat
import tempfile
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import List, Optional, Tuple

import filetype
from fastapi import HTTPException, status

ALLOWED_EXTENSIONS = {"txt", "jpg", "png", "pdf", "wav", "mp3", "m4a", "ogg", "zip"}
ALLOWED_SIGNATURE_EXTENSIONS = ALLOWED_EXTENSIONS - {"txt"}

MAX_ZIP_DEPTH = 2
MAX_ZIP_FILES = 200
MAX_ZIP_TOTAL_BYTES = 200 * 1024 * 1024  # 200 MB
MAX_ZIP_COMPRESSION_RATIO = 100
ZIP_RATIO_MIN_UNCOMPRESSED_BYTES = 64 * 1024  # 64 KiB
ZIP_READ_CHUNK_SIZE = 64 * 1024


class UnsafeZipError(HTTPException):
    """Raised when a ZIP archive fails safety validation."""


@dataclass
class ExtractedZipMember:
    original_filename: str
    temp_path: Path
    file_size: int
    detected_type: str
    mime_type: str
    children: List["ExtractedZipMember"]


def _is_valid_plain_text(file_path: Path) -> bool:
    """Return True if the file is non-empty valid UTF-8 text without NUL or binary control bytes."""
    size = file_path.stat().st_size
    if size == 0:
        return False

    decoder = None
    with open(file_path, "rb") as f:
        while True:
            chunk = f.read(64 * 1024)
            if not chunk:
                break
            if b"\x00" in chunk:
                return False
            try:
                if decoder is None:
                    import codecs

                    decoder = codecs.getincrementaldecoder("utf-8")()
                text = decoder.decode(chunk, final=False)
            except UnicodeDecodeError:
                return False
            for ch in text:
                if ch not in ("\t", "\n", "\r") and not ch.isprintable():
                    return False

        if decoder is not None:
            try:
                tail = decoder.decode(b"", final=True)
            except UnicodeDecodeError:
                return False
            for ch in tail:
                if ch not in ("\t", "\n", "\r") and not ch.isprintable():
                    return False

    return True


def detect_file_type(file_path: Path) -> Tuple[str, str]:
    """Detect file kind by magic signature (or UTF-8 plain text), never by filename extension."""
    kind = filetype.guess(str(file_path))
    if kind is not None:
        if kind.extension in ALLOWED_SIGNATURE_EXTENSIONS:
            return kind.extension, kind.mime
        raise HTTPException(
            status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
            detail=f"Unsupported file signature: {kind.extension}",
        )

    if _is_valid_plain_text(file_path):
        return "txt", "text/plain"

    raise HTTPException(
        status_code=status.HTTP_415_UNSUPPORTED_MEDIA_TYPE,
        detail="Unsupported or unrecognized file type",
    )


def _validate_zip_member_name(name: str) -> str:
    if not name or "\x00" in name:
        raise UnsafeZipError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Invalid ZIP member filename",
        )
    if name.startswith(("/", "\\")):
        raise UnsafeZipError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Absolute path not allowed in ZIP: {name}",
        )
    if len(name) >= 2 and name[1] == ":":
        raise UnsafeZipError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Drive-prefixed path not allowed in ZIP: {name}",
        )

    normalized = name.replace("\\", "/")
    parts = PurePosixPath(normalized).parts
    if any(part == ".." for part in parts):
        raise UnsafeZipError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Path traversal not allowed in ZIP: {name}",
        )
    return normalized


def _validate_zip_member_mode(info: zipfile.ZipInfo) -> None:
    unix_mode = info.external_attr >> 16
    if unix_mode == 0:
        return
    if stat.S_ISLNK(unix_mode):
        raise UnsafeZipError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Symlink not allowed in ZIP: {info.filename}",
        )
    file_type_bits = stat.S_IFMT(unix_mode)
    if file_type_bits != 0 and not info.is_dir() and not stat.S_ISREG(unix_mode):
        raise UnsafeZipError(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=f"Non-regular file not allowed in ZIP: {info.filename}",
        )


def _check_ratio(uncompressed_size: int, compress_size: int, filename: str) -> None:
    if uncompressed_size > ZIP_RATIO_MIN_UNCOMPRESSED_BYTES:
        ratio = uncompressed_size / max(compress_size, 1)
        if ratio > MAX_ZIP_COMPRESSION_RATIO:
            raise UnsafeZipError(
                status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                detail=f"ZIP member exceeds compression ratio guard: {filename}",
            )


def safe_unzip(
    zip_path: Path,
    *,
    work_dir: Optional[Path] = None,
    max_depth: int = MAX_ZIP_DEPTH,
    max_files: int = MAX_ZIP_FILES,
    max_total_bytes: int = MAX_ZIP_TOTAL_BYTES,
) -> Tuple[List[ExtractedZipMember], Path]:
    """Safely extract and validate ZIP members recursively into a temporary staging directory."""
    staging_root = Path(
        tempfile.mkdtemp(prefix="safe_unzip_", dir=str(work_dir) if work_dir else None)
    )
    state = {"files": 0, "bytes": 0}

    def _extract_recursive(current_zip: Path, depth: int) -> List[ExtractedZipMember]:
        if depth > max_depth:
            raise UnsafeZipError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail=f"Nested ZIP exceeds maximum depth of {max_depth}",
            )

        extracted: List[ExtractedZipMember] = []
        try:
            zf = zipfile.ZipFile(current_zip, "r")
        except zipfile.BadZipFile as exc:
            raise UnsafeZipError(
                status_code=status.HTTP_400_BAD_REQUEST,
                detail="Corrupt or invalid ZIP archive",
            ) from exc

        with zf:
            for info in zf.infolist():
                _validate_zip_member_mode(info)
                clean_name = _validate_zip_member_name(info.filename)
                if info.is_dir():
                    continue

                state["files"] += 1
                if state["files"] > max_files:
                    raise UnsafeZipError(
                        status_code=status.HTTP_400_BAD_REQUEST,
                        detail=f"ZIP exceeds maximum of {max_files} files",
                    )

                _check_ratio(info.file_size, info.compress_size, clean_name)
                if state["bytes"] + info.file_size > max_total_bytes:
                    raise UnsafeZipError(
                        status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                        detail=f"ZIP exceeds maximum extracted size of {max_total_bytes} bytes",
                    )

                member_bytes = 0
                with tempfile.NamedTemporaryFile(
                    dir=staging_root, prefix="member_", delete=False
                ) as out_file:
                    member_path = Path(out_file.name)
                    with zf.open(info, "r") as member_stream:
                        while True:
                            chunk = member_stream.read(ZIP_READ_CHUNK_SIZE)
                            if not chunk:
                                break
                            member_bytes += len(chunk)
                            state["bytes"] += len(chunk)
                            if state["bytes"] > max_total_bytes:
                                raise UnsafeZipError(
                                    status_code=status.HTTP_413_CONTENT_TOO_LARGE,
                                    detail=f"ZIP exceeds maximum extracted size of {max_total_bytes} bytes",
                                )
                            _check_ratio(member_bytes, info.compress_size, clean_name)
                            out_file.write(chunk)

                detected_type, mime_type = detect_file_type(member_path)
                nested_children: List[ExtractedZipMember] = []
                if detected_type == "zip":
                    nested_children = _extract_recursive(member_path, depth + 1)

                extracted.append(
                    ExtractedZipMember(
                        original_filename=clean_name,
                        temp_path=member_path,
                        file_size=member_bytes,
                        detected_type=detected_type,
                        mime_type=mime_type,
                        children=nested_children,
                    )
                )
        return extracted

    try:
        members = _extract_recursive(zip_path, depth=1)
        return members, staging_root
    except Exception:
        shutil.rmtree(staging_root, ignore_errors=True)
        raise
