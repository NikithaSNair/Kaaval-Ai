import base64
import binascii
import hashlib
import hmac
import secrets
import struct
import threading
import time
from collections import OrderedDict, deque
from datetime import datetime, timedelta, timezone
from typing import Any, Callable, Deque, Dict, Optional, Sequence, Tuple, Union
from urllib.parse import quote

import jwt
from argon2 import PasswordHasher, Type
from argon2.exceptions import InvalidHashError, VerificationError, VerifyMismatchError
from fastapi import Depends, HTTPException, status
from fastapi.security import HTTPAuthorizationCredentials, HTTPBearer
from sqlmodel import Session

from app.core.config import settings
from app.core.database import get_session
from app.models.database import User, UserRole

_password_hasher = PasswordHasher(type=Type.ID)
_bearer_scheme = HTTPBearer(auto_error=False)

# Single-process in-memory prototype stores.
# Production multi-worker deployments must replace these with Redis or a shared DB store.
_LOCK = threading.Lock()
_REVOKED_JTIS: Dict[str, int] = {}
_CONSUMED_CHALLENGES: Dict[str, int] = {}
_RATE_LIMIT_BUCKETS: OrderedDict[str, Deque[float]] = OrderedDict()

_REQUIRED_JWT_CLAIMS = ["sub", "typ", "jti", "iat", "exp"]


def hash_password(password: str) -> str:
    """Hash a plaintext password using Argon2id."""
    return _password_hasher.hash(password)


def verify_password(password: str, password_hash: str) -> bool:
    """Verify a plaintext password against an Argon2id hash."""
    try:
        return _password_hasher.verify(password_hash, password)
    except (VerifyMismatchError, InvalidHashError, VerificationError):
        return False


def generate_totp_secret() -> str:
    """Generate a random 160-bit Base32 TOTP secret."""
    return base64.b32encode(secrets.token_bytes(20)).decode("ascii")


def _decode_base32_secret(secret: str) -> bytes:
    cleaned = secret.strip().replace(" ", "").upper()
    if not cleaned:
        raise ValueError("Empty TOTP secret")
    padding = (-len(cleaned)) % 8
    return base64.b32decode(cleaned + ("=" * padding), casefold=False)


def generate_totp_code(
    secret: str,
    *,
    for_time: Optional[int] = None,
    period: int = 30,
    digits: int = 6,
) -> str:
    """Compute an RFC 6238 HMAC-SHA1 TOTP code."""
    timestamp = int(time.time()) if for_time is None else int(for_time)
    counter = timestamp // period
    key = _decode_base32_secret(secret)
    msg = struct.pack(">Q", counter)
    digest = hmac.new(key, msg, hashlib.sha1).digest()
    offset = digest[-1] & 0x0F
    code_int = (struct.unpack(">I", digest[offset : offset + 4])[0] & 0x7FFFFFFF) % (
        10**digits
    )
    return f"{code_int:0{digits}d}"


def verify_totp_code(
    secret: str,
    otp: str,
    *,
    for_time: Optional[int] = None,
    period: int = 30,
    digits: int = 6,
    valid_window: int = 1,
) -> bool:
    """Verify a 6-digit TOTP code within +/- valid_window time steps."""
    candidate = otp.strip()
    if len(candidate) != digits or not candidate.isdigit():
        return False
    now = int(time.time()) if for_time is None else int(for_time)
    try:
        _decode_base32_secret(secret)
    except (binascii.Error, ValueError):
        return False

    for offset in range(-valid_window, valid_window + 1):
        expected = generate_totp_code(
            secret,
            for_time=now + (offset * period),
            period=period,
            digits=digits,
        )
        if hmac.compare_digest(candidate, expected):
            return True
    return False


def confirm_totp_enrollment(user: User, otp: str) -> bool:
    """
    Confirm pending TOTP enrollment by verifying the user's first OTP.
    Sets user.mfa_enabled=True only after verification succeeds.
    """
    if not user.totp_secret:
        return False
    if not verify_totp_code(user.totp_secret, otp):
        return False
    user.mfa_enabled = True
    return True


def build_totp_uri(secret: str, email: str, issuer: str = "KAAVAL AI") -> str:
    """Build an otpauth:// URI for authenticator app provisioning."""
    label = quote(f"{issuer}:{email}")
    issuer_q = quote(issuer)
    return (
        f"otpauth://totp/{label}?secret={secret}"
        f"&issuer={issuer_q}&algorithm=SHA1&digits=6&period=30"
    )


def create_access_token(
    subject: str,
    role: Union[UserRole, str],
    expires_delta: Optional[timedelta] = None,
) -> str:
    """Create a short-lived signed JWT access token with unique jti."""
    now = datetime.now(timezone.utc)
    delta = expires_delta or timedelta(minutes=settings.JWT_EXPIRE_MINUTES)
    role_value = role.value if isinstance(role, UserRole) else str(role)
    payload: dict[str, Any] = {
        "sub": subject,
        "role": role_value,
        "typ": "access",
        "jti": secrets.token_hex(16),
        "iat": int(now.timestamp()),
        "exp": int((now + delta).timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def create_mfa_challenge_token(
    subject: str,
    *,
    enrollment_pending: bool = False,
    expires_delta: Optional[timedelta] = None,
) -> str:
    """
    Create a short-lived one-time JWT for MFA verification (typ='mfa_challenge')
    or mandatory first-time MFA enrollment (typ='mfa_enroll').
    """
    now = datetime.now(timezone.utc)
    delta = expires_delta or timedelta(minutes=settings.MFA_CHALLENGE_EXPIRE_MINUTES)
    token_type = "mfa_enroll" if enrollment_pending else "mfa_challenge"
    payload: dict[str, Any] = {
        "sub": subject,
        "typ": token_type,
        "jti": secrets.token_hex(16),
        "iat": int(now.timestamp()),
        "exp": int((now + delta).timestamp()),
    }
    return jwt.encode(payload, settings.JWT_SECRET, algorithm=settings.JWT_ALGORITHM)


def _prune_expiring_map_locked(store: Dict[str, int], now_ts: int) -> None:
    expired = [key for key, exp in store.items() if exp <= now_ts]
    for key in expired:
        store.pop(key, None)


def _validate_jwt_claims(
    payload: Dict[str, Any], *, expected_types: Tuple[str, ...]
) -> Dict[str, Any]:
    for claim in _REQUIRED_JWT_CLAIMS:
        if claim not in payload:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="Malformed token claims",
                headers={"WWW-Authenticate": "Bearer"},
            )

    sub = payload.get("sub")
    typ = payload.get("typ")
    jti = payload.get("jti")
    iat = payload.get("iat")
    exp = payload.get("exp")

    if not isinstance(sub, str) or not sub.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token subject",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not isinstance(typ, str) or typ not in expected_types:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token type",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if not isinstance(jti, str) or not jti.strip():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token identifier",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if (
        isinstance(iat, bool)
        or isinstance(exp, bool)
        or not isinstance(iat, (int, float))
        or not isinstance(exp, (int, float))
        or exp <= iat
    ):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token timestamps",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return payload


def decode_jwt_with_types(
    token: str, *, expected_types: Tuple[str, ...]
) -> dict[str, Any]:
    """Decode and strictly validate a JWT against expected token types and claims."""
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET,
            algorithms=[settings.JWT_ALGORITHM],
            options={"require": _REQUIRED_JWT_CLAIMS},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid or expired token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    validated = _validate_jwt_claims(payload, expected_types=expected_types)
    if is_token_revoked(validated["jti"]):
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Token has been revoked",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return validated


def decode_access_token(token: str, *, expected_type: str = "access") -> dict[str, Any]:
    """Decode and validate a JWT token of a single expected type."""
    return decode_jwt_with_types(token, expected_types=(expected_type,))


def consume_mfa_challenge_token(token: str) -> dict[str, Any]:
    """
    Validate and atomically mark an MFA challenge/enrollment JWT as used (one-time-use).
    Single-process prototype implementation; multi-worker production requires Redis/DB.
    """
    payload = decode_jwt_with_types(
        token, expected_types=("mfa_challenge", "mfa_enroll")
    )
    jti = payload["jti"]
    exp_ts = int(payload["exp"])
    now_ts = int(time.time())

    with _LOCK:
        _prune_expiring_map_locked(_CONSUMED_CHALLENGES, now_ts)
        if jti in _CONSUMED_CHALLENGES:
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail="MFA challenge has already been used",
                headers={"WWW-Authenticate": "Bearer"},
            )
        _CONSUMED_CHALLENGES[jti] = exp_ts

    return payload


def revoke_token(token: str) -> None:
    """
    Revoke a JWT by jti in the single-process in-memory blocklist.
    Rejects tokens with missing or invalid exp/jti claims rather than inventing a fallback.
    """
    try:
        payload = jwt.decode(
            token,
            settings.JWT_SECRET,
            algorithms=[settings.JWT_ALGORITHM],
            options={"verify_exp": False, "require": _REQUIRED_JWT_CLAIMS},
        )
    except jwt.PyJWTError as exc:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Invalid token",
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    validated = _validate_jwt_claims(
        payload, expected_types=("access", "mfa_challenge", "mfa_enroll")
    )
    jti = validated["jti"]
    exp_ts = int(validated["exp"])
    now_ts = int(time.time())
    with _LOCK:
        _prune_expiring_map_locked(_REVOKED_JTIS, now_ts)
        _REVOKED_JTIS[jti] = exp_ts


def is_token_revoked(jti: Optional[str]) -> bool:
    """Return True if a token jti has been revoked in this process."""
    if not jti:
        return False
    now_ts = int(time.time())
    with _LOCK:
        _prune_expiring_map_locked(_REVOKED_JTIS, now_ts)
        return jti in _REVOKED_JTIS


def clear_revoked_tokens() -> None:
    """Clear in-memory revoked tokens and consumed MFA challenges (intended for tests)."""
    with _LOCK:
        _REVOKED_JTIS.clear()
        _CONSUMED_CHALLENGES.clear()


def enforce_rate_limits(
    keys: Sequence[str],
    *,
    max_attempts: Optional[int] = None,
    window_sec: Optional[int] = None,
    max_buckets: Optional[int] = None,
) -> None:
    """
    Single-process sliding-window rate limiter supporting multiple independent keys
    (e.g. per-IP and per-identifier) atomically with bounded bucket cleanup.
    Multi-worker production deployments must replace this with a shared store (e.g. Redis).
    """
    limit = max_attempts if max_attempts is not None else settings.AUTH_RATE_LIMIT_MAX
    window = window_sec if window_sec is not None else settings.AUTH_RATE_LIMIT_WINDOW_SEC
    bucket_cap = (
        max_buckets if max_buckets is not None else settings.AUTH_RATE_LIMIT_MAX_BUCKETS
    )
    if limit < 1 or window < 1 or bucket_cap < 1:
        raise ValueError("Rate limiter parameters must be >= 1")

    unique_keys = [key for key in dict.fromkeys(keys) if key]
    if not unique_keys:
        raise ValueError("At least one non-empty rate limit key is required")

    now = time.monotonic()
    cutoff = now - window

    with _LOCK:
        stale_keys = []
        for bucket_key, timestamps in _RATE_LIMIT_BUCKETS.items():
            while timestamps and timestamps[0] <= cutoff:
                timestamps.popleft()
            if not timestamps:
                stale_keys.append(bucket_key)
        for stale_key in stale_keys:
            _RATE_LIMIT_BUCKETS.pop(stale_key, None)

        # Check all keys before mutating any bucket so a blocked key does not poison others.
        for key in unique_keys:
            bucket = _RATE_LIMIT_BUCKETS.get(key)
            if bucket is not None and len(bucket) >= limit:
                raise HTTPException(
                    status_code=status.HTTP_429_TOO_MANY_REQUESTS,
                    detail="Too many authentication attempts. Please try again later.",
                )

        for key in unique_keys:
            bucket = _RATE_LIMIT_BUCKETS.get(key)
            if bucket is None:
                while len(_RATE_LIMIT_BUCKETS) >= bucket_cap:
                    _RATE_LIMIT_BUCKETS.popitem(last=False)
                bucket = deque()
                _RATE_LIMIT_BUCKETS[key] = bucket
            else:
                _RATE_LIMIT_BUCKETS.move_to_end(key)
            bucket.append(now)


def enforce_rate_limit(
    key: str,
    *,
    max_attempts: Optional[int] = None,
    window_sec: Optional[int] = None,
    max_buckets: Optional[int] = None,
) -> None:
    """Enforce the single-process sliding-window rate limit for a single key."""
    enforce_rate_limits(
        (key,),
        max_attempts=max_attempts,
        window_sec=window_sec,
        max_buckets=max_buckets,
    )


def reset_rate_limits() -> None:
    """Clear in-memory rate-limit buckets (intended for tests)."""
    with _LOCK:
        _RATE_LIMIT_BUCKETS.clear()


def is_demo_auth_allowed() -> bool:
    """Demo accounts require both APP_ENV=development and ALLOW_DEMO_AUTH=true."""
    return settings.APP_ENV == "development" and settings.ALLOW_DEMO_AUTH


def current_user(
    credentials: Optional[HTTPAuthorizationCredentials] = Depends(_bearer_scheme),
    session: Session = Depends(get_session),
) -> User:
    """Resolve the active authenticated user from a Bearer access JWT."""
    if credentials is None or credentials.scheme.lower() != "bearer":
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Authentication required",
            headers={"WWW-Authenticate": "Bearer"},
        )

    payload = decode_access_token(credentials.credentials, expected_type="access")
    user_id = payload.get("sub")
    user = session.get(User, user_id)
    if user is None or not user.active:
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Inactive or invalid user",
            headers={"WWW-Authenticate": "Bearer"},
        )
    if user.is_demo and not is_demo_auth_allowed():
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail="Demo authentication disabled",
            headers={"WWW-Authenticate": "Bearer"},
        )
    return user


def require_role(*allowed_roles: Union[UserRole, str]) -> Callable[..., User]:
    """FastAPI dependency factory enforcing that current_user has one of allowed_roles."""
    allowed = {
        r.value if isinstance(r, UserRole) else str(r) for r in allowed_roles
    }

    def _role_dependency(user: User = Depends(current_user)) -> User:
        user_role = user.role.value if isinstance(user.role, UserRole) else str(user.role)
        if user_role not in allowed:
            raise HTTPException(
                status_code=status.HTTP_403_FORBIDDEN,
                detail="Insufficient permissions",
            )
        return user

    return _role_dependency
