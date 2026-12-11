import argparse
import secrets
import sys
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.config import settings
from app.core.database import engine
from app.core.security import (
    build_totp_uri,
    generate_totp_secret,
    hash_password,
    is_demo_auth_allowed,
)
from app.models.database import User, UserRole

DEMO_ORGANISATION = "Demo Cyber Investigation Unit"


def provision_demo_officer(
    session: Session,
    *,
    password: Optional[str] = None,
    totp_secret: Optional[str] = None,
    reset: bool = False,
) -> tuple[User, Optional[str], bool]:
    """
    Idempotently provision the development-only demo officer account.
    Requires APP_ENV=development and ALLOW_DEMO_AUTH=true.
    Newly provisioned or reset accounts remain mfa_enabled=False until first OTP verification.
    Does not overwrite an existing account's password, role, or TOTP secret unless reset=True.
    Returns (user, plaintext_password_if_created_or_reset, created_now).
    """
    if not is_demo_auth_allowed():
        raise RuntimeError(
            "Demo officer provisioning is strictly disabled outside development mode "
            "(requires APP_ENV=development and ALLOW_DEMO_AUTH=true)."
        )

    email = settings.DEMO_OFFICER_EMAIL
    officer_id = settings.DEMO_OFFICER_ID

    existing = session.exec(select(User).where(User.email == email)).first()
    if existing is None:
        existing = session.exec(
            select(User).where(User.officer_id == officer_id)
        ).first()

    if existing is not None and not reset:
        return existing, None, False

    resolved_password = password or settings.DEMO_OFFICER_PASSWORD or secrets.token_urlsafe(14)
    resolved_secret = (
        totp_secret
        or settings.DEMO_OFFICER_TOTP_SECRET
        or generate_totp_secret()
    )

    if existing is None:
        user = User(
            email=email,
            officer_id=officer_id,
            organisation=DEMO_ORGANISATION,
            password_hash=hash_password(resolved_password),
            role=UserRole.INVESTIGATOR,
            totp_secret=resolved_secret,
            mfa_enabled=False,
            is_demo=True,
            active=True,
        )
        session.add(user)
        created = True
    else:
        user = existing
        user.email = email
        user.officer_id = officer_id
        user.organisation = DEMO_ORGANISATION
        user.role = UserRole.INVESTIGATOR
        user.password_hash = hash_password(resolved_password)
        user.totp_secret = resolved_secret
        user.mfa_enabled = False
        user.is_demo = True
        user.active = True
        session.add(user)
        created = False

    session.commit()
    session.refresh(user)
    return user, resolved_password, created


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Provision development-only demo officer (pending MFA enrollment)."
    )
    parser.add_argument(
        "--password",
        default=None,
        help="Password override (used on initial creation or with --reset)",
    )
    parser.add_argument(
        "--reset",
        action="store_true",
        help="Explicitly reset existing demo officer password and TOTP secret",
    )
    parser.add_argument(
        "--show-provisioning",
        action="store_true",
        help="Restricted dev setup operation: output authenticator provisioning secret/URI",
    )
    args = parser.parse_args()

    if not is_demo_auth_allowed():
        print(
            "Error: Demo officer script is disabled outside development mode "
            "(set APP_ENV=development and ALLOW_DEMO_AUTH=true).",
            file=sys.stderr,
        )
        return 1

    with Session(engine) as session:
        if args.show_provisioning and not args.reset and args.password is None:
            user = session.exec(
                select(User).where(User.email == settings.DEMO_OFFICER_EMAIL)
            ).first()
            if user is None or not user.totp_secret:
                print(
                    "Error: Demo officer is not provisioned yet. Run without --show-provisioning first.",
                    file=sys.stderr,
                )
                return 1
            otpauth_uri = build_totp_uri(user.totp_secret, user.email)
            print("Development-only demo authenticator provisioning:")
            print(f"  Email:        {user.email}")
            print(f"  Officer ID:   {user.officer_id}")
            print(f"  MFA Enabled:  {user.mfa_enabled}")
            print(f"  TOTP Secret:  {user.totp_secret}")
            print(f"  TOTP URI:     {otpauth_uri}")
            return 0

        user, used_password, created = provision_demo_officer(
            session,
            password=args.password,
            reset=args.reset,
        )

        status_word = (
            "Created"
            if created
            else ("Reset" if args.reset else "Already provisioned (unchanged)")
        )
        print(f"{status_word} development-only demo officer:")
        print(f"  Email:        {user.email}")
        print(f"  Officer ID:   {user.officer_id}")
        print(f"  Role:         Investigating Officer ({user.role.value})")
        print(f"  Organisation: {user.organisation}")
        print(f"  MFA Enabled:  {user.mfa_enabled} (pending first TOTP verification)")
        if used_password is not None:
            print(f"  Password:     {used_password}")
        else:
            print("  Password:     (existing password preserved; pass --reset to rotate)")

        if args.show_provisioning and user.totp_secret:
            otpauth_uri = build_totp_uri(user.totp_secret, user.email)
            print(f"  TOTP Secret:  {user.totp_secret}")
            print(f"  TOTP URI:     {otpauth_uri}")
        else:
            print("  MFA Setup:    Run with --show-provisioning to display authenticator URI")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
