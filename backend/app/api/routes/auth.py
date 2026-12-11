import logging
from datetime import timedelta
from typing import Optional

from fastapi import APIRouter, Depends, HTTPException, Request, status
from pydantic import BaseModel
from sqlmodel import Session, select

from app.core.config import settings
from app.core.database import get_session
from app.core.security import (
    confirm_totp_enrollment,
    consume_mfa_challenge_token,
    create_access_token,
    create_mfa_challenge_token,
    current_user,
    enforce_rate_limit,
    enforce_rate_limits,
    generate_totp_secret,
    hash_password,
    is_demo_auth_allowed,
    verify_password,
    verify_totp_code,
)
from app.models.database import User, UserRole

router = APIRouter(prefix="/auth", tags=["Auth"])
logger = logging.getLogger("kaaval.auth")

GENERIC_AUTH_ERROR = "Unable to sign in. Check your credentials or contact your administrator."
INACTIVE_ACCOUNT_ERROR = "Your account is inactive. Contact your administrator."


class LoginRequest(BaseModel):
    identifier: Optional[str] = None
    email: Optional[str] = None
    officer_id: Optional[str] = None
    password: str


class LoginResponse(BaseModel):
    access_token: Optional[str] = None
    token_type: str = "bearer"
    expires_in: int
    mfa_required: bool = False
    mfa_enrollment_required: bool = False
    challenge_token: Optional[str] = None


class MfaVerifyRequest(BaseModel):
    challenge_token: str
    otp: str
    identifier: Optional[str] = None


class RegisterRequest(BaseModel):
    email: str
    password: str


class TokenResponse(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int


class UserRead(BaseModel):
    id: str
    email: str
    officer_id: Optional[str] = None
    organisation: Optional[str] = None
    role: UserRole
    active: bool
    mfa_enabled: bool = False
    is_demo: bool = False


def _is_allowed_officer_email(email: str) -> bool:
    if "@" not in email:
        return False
    domain = email.rsplit("@", 1)[1].strip().lower()
    return any(
        domain == allowed or domain.endswith(f".{allowed}")
        for allowed in settings.ALLOWED_OFFICER_DOMAINS
    )


def _issue_token(user: User) -> TokenResponse:
    expires_minutes = settings.JWT_EXPIRE_MINUTES
    token = create_access_token(
        subject=user.id,
        role=user.role,
        expires_delta=timedelta(minutes=expires_minutes),
    )
    return TokenResponse(
        access_token=token,
        token_type="bearer",
        expires_in=expires_minutes * 60,
    )


def _find_user_by_identifier(session: Session, raw_identifier: str) -> Optional[User]:
    cleaned = raw_identifier.strip()
    if not cleaned:
        return None
    if "@" in cleaned:
        return session.exec(
            select(User).where(User.email == cleaned.lower())
        ).first()
    by_officer_id = session.exec(
        select(User).where(User.officer_id == cleaned.upper())
    ).first()
    if by_officer_id is not None:
        return by_officer_id
    return session.exec(select(User).where(User.email == cleaned.lower())).first()


def _client_key(request: Optional[Request]) -> str:
    # Rely on peer address; trusted reverse proxies should normalize client host via ASGI middleware.
    if request is not None and request.client and request.client.host:
        return request.client.host
    return "unknown"


@router.post("/login", response_model=LoginResponse)
def login(
    payload: LoginRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> LoginResponse:
    """Authenticate an officer by email or Officer ID + Argon2id password; issue JWT or MFA challenge."""
    raw_identifier = payload.identifier or payload.email or payload.officer_id or ""
    normalized_identifier = raw_identifier.strip().lower()[:64]
    id_kind = "email" if "@" in raw_identifier else "officer_id"
    rate_keys = [f"login:ip:{_client_key(request)}"]
    if normalized_identifier:
        rate_keys.append(f"login:id:{normalized_identifier}")
    enforce_rate_limits(rate_keys)
    user = _find_user_by_identifier(session, raw_identifier)

    if user is None:
        logger.warning("auth.login_failed reason=account_not_found id_kind=%s", id_kind)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=GENERIC_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not verify_password(payload.password, user.password_hash):
        logger.warning("auth.login_failed reason=invalid_password user_id=%s", user.id)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=GENERIC_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.is_demo and not is_demo_auth_allowed():
        logger.warning("auth.login_failed reason=demo_disabled user_id=%s", user.id)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=GENERIC_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.active:
        logger.warning("auth.login_failed reason=inactive_account user_id=%s", user.id)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=INACTIVE_ACCOUNT_ERROR,
        )

    # Administrators and accounts with pending/enabled MFA must complete TOTP before receiving an access token.
    if user.role == UserRole.ADMIN and not user.mfa_enabled:
        if not user.totp_secret:
            user.totp_secret = generate_totp_secret()
            session.add(user)
            session.commit()
            session.refresh(user)
        logger.info("auth.login_mfa_enrollment_required user_id=%s", user.id)
        challenge = create_mfa_challenge_token(user.id, enrollment_pending=True)
        return LoginResponse(
            access_token=None,
            token_type="bearer",
            expires_in=settings.MFA_CHALLENGE_EXPIRE_MINUTES * 60,
            mfa_required=True,
            mfa_enrollment_required=True,
            challenge_token=challenge,
        )

    if not user.mfa_enabled and user.totp_secret and user.is_demo:
        logger.info("auth.login_mfa_enrollment_required user_id=%s", user.id)
        challenge = create_mfa_challenge_token(user.id, enrollment_pending=True)
        return LoginResponse(
            access_token=None,
            token_type="bearer",
            expires_in=settings.MFA_CHALLENGE_EXPIRE_MINUTES * 60,
            mfa_required=True,
            mfa_enrollment_required=True,
            challenge_token=challenge,
        )

    if user.mfa_enabled:
        logger.info("auth.login_mfa_challenge user_id=%s", user.id)
        challenge = create_mfa_challenge_token(user.id, enrollment_pending=False)
        return LoginResponse(
            access_token=None,
            token_type="bearer",
            expires_in=settings.MFA_CHALLENGE_EXPIRE_MINUTES * 60,
            mfa_required=True,
            mfa_enrollment_required=False,
            challenge_token=challenge,
        )

    logger.info("auth.login_success user_id=%s mfa=false", user.id)
    issued = _issue_token(user)
    return LoginResponse(
        access_token=issued.access_token,
        token_type=issued.token_type,
        expires_in=issued.expires_in,
        mfa_required=False,
        mfa_enrollment_required=False,
        challenge_token=None,
    )


@router.post("/mfa/verify", response_model=TokenResponse)
def verify_mfa(
    payload: MfaVerifyRequest,
    request: Request,
    session: Session = Depends(get_session),
) -> TokenResponse:
    """Verify a one-time MFA challenge or pending-enrollment TOTP and issue an access token."""
    enforce_rate_limit(f"mfa:ip:{_client_key(request)}")

    try:
        claims = consume_mfa_challenge_token(payload.challenge_token)
    except HTTPException as exc:
        logger.warning("auth.mfa_failed reason=invalid_or_replayed_challenge")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=GENERIC_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        ) from exc

    user_id = claims.get("sub")
    if isinstance(user_id, str) and user_id:
        enforce_rate_limit(f"mfa:user:{user_id}")
    token_type = claims.get("typ")
    user = session.get(User, user_id) if user_id else None
    if user is None:
        logger.warning("auth.mfa_failed reason=user_not_found")
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=GENERIC_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if user.is_demo and not is_demo_auth_allowed():
        logger.warning("auth.mfa_failed reason=demo_disabled user_id=%s", user.id)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=GENERIC_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not user.active:
        logger.warning("auth.mfa_failed reason=inactive_account user_id=%s", user.id)
        raise HTTPException(
            status_code=status.HTTP_403_FORBIDDEN,
            detail=INACTIVE_ACCOUNT_ERROR,
        )

    if token_type == "mfa_enroll":
        if user.mfa_enabled or not user.totp_secret:
            logger.warning("auth.mfa_failed reason=invalid_enrollment_state user_id=%s", user.id)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=GENERIC_AUTH_ERROR,
                headers={"WWW-Authenticate": "Bearer"},
            )
        if not confirm_totp_enrollment(user, payload.otp):
            logger.warning("auth.mfa_failed reason=invalid_enrollment_totp user_id=%s", user.id)
            raise HTTPException(
                status_code=status.HTTP_401_UNAUTHORIZED,
                detail=GENERIC_AUTH_ERROR,
                headers={"WWW-Authenticate": "Bearer"},
            )
        session.add(user)
        session.commit()
        session.refresh(user)
        logger.info("auth.mfa_enrollment_confirmed user_id=%s", user.id)
        return _issue_token(user)

    if not user.mfa_enabled or not user.totp_secret:
        logger.warning("auth.mfa_failed reason=mfa_not_configured user_id=%s", user.id)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=GENERIC_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )

    if not verify_totp_code(user.totp_secret, payload.otp):
        logger.warning("auth.mfa_failed reason=invalid_totp user_id=%s", user.id)
        raise HTTPException(
            status_code=status.HTTP_401_UNAUTHORIZED,
            detail=GENERIC_AUTH_ERROR,
            headers={"WWW-Authenticate": "Bearer"},
        )

    logger.info("auth.mfa_success user_id=%s", user.id)
    return _issue_token(user)


@router.post("/logout")
def logout() -> dict[str, str]:
    """Acknowledge session termination."""
    return {"status": "logged_out"}


@router.post("/register", response_model=TokenResponse, status_code=status.HTTP_201_CREATED)
def register_officer(
    payload: RegisterRequest,
    session: Session = Depends(get_session),
) -> TokenResponse:
    """Register an officer account for allowed official domains."""
    email = payload.email.strip().lower()
    if not _is_allowed_officer_email(email):
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Registration requires an official approved email domain",
        )
    if len(payload.password) < 8:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail="Password must be at least 8 characters",
        )
    existing = session.exec(select(User).where(User.email == email)).first()
    if existing is not None:
        raise HTTPException(
            status_code=status.HTTP_409_CONFLICT,
            detail="An account already exists for this email",
        )

    user = User(
        email=email,
        password_hash=hash_password(payload.password),
        role=UserRole.INVESTIGATOR,
        active=True,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return _issue_token(user)


@router.get("/me", response_model=UserRead)
def read_me(user: User = Depends(current_user)) -> UserRead:
    """Return the currently authenticated user's profile and role."""
    return UserRead(
        id=user.id,
        email=user.email,
        officer_id=user.officer_id,
        organisation=user.organisation,
        role=user.role,
        active=user.active,
        mfa_enabled=user.mfa_enabled,
        is_demo=user.is_demo,
    )
