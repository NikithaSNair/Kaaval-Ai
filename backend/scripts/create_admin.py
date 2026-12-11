import argparse
import getpass
import re
import sys
from pathlib import Path
from typing import Optional

from sqlmodel import Session, select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import engine
from app.core.security import build_totp_uri, generate_totp_secret, hash_password
from app.models.database import User, UserRole

_EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]{2,}$")
MIN_ADMIN_PASSWORD_LEN = 12


def create_admin_user(
    session: Session,
    email: str,
    password: str,
    *,
    officer_id: Optional[str] = None,
    organisation: Optional[str] = None,
) -> User:
    """
    Bootstrap the initial administrator account.
    Refuses if any administrator already exists, and keeps mfa_enabled=False until
    the administrator verifies their first TOTP code (pending enrollment).
    """
    normalized_email = email.strip().lower()
    if not _EMAIL_RE.match(normalized_email):
        raise ValueError("A valid administrator email address is required")
    if not password or len(password) < MIN_ADMIN_PASSWORD_LEN:
        raise ValueError(
            f"Administrator password must be at least {MIN_ADMIN_PASSWORD_LEN} characters"
        )

    existing_admin = session.exec(
        select(User).where(User.role == UserRole.ADMIN)
    ).first()
    if existing_admin is not None:
        raise ValueError(
            "An administrator account already exists; bootstrap refuses to overwrite or add another administrator."
        )

    existing_email = session.exec(
        select(User).where(User.email == normalized_email)
    ).first()
    if existing_email is not None:
        raise ValueError(f"User already exists for email: {normalized_email}")

    normalized_officer_id = officer_id.strip().upper() if officer_id else None
    if normalized_officer_id:
        existing_oid = session.exec(
            select(User).where(User.officer_id == normalized_officer_id)
        ).first()
        if existing_oid is not None:
            raise ValueError(f"Officer ID already exists: {normalized_officer_id}")

    totp_secret = generate_totp_secret()
    user = User(
        email=normalized_email,
        officer_id=normalized_officer_id,
        organisation=organisation.strip() if organisation else None,
        password_hash=hash_password(password),
        role=UserRole.ADMIN,
        totp_secret=totp_secret,
        mfa_enabled=False,
        is_demo=False,
        active=True,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def main() -> int:
    parser = argparse.ArgumentParser(
        description="Bootstrap the first administrator account for Kaaval AI."
    )
    parser.add_argument("--email", required=True, help="Administrator email address")
    parser.add_argument("--officer-id", default=None, help="Optional Officer ID")
    parser.add_argument("--organisation", default=None, help="Optional unit/organisation")
    parser.add_argument(
        "--show-provisioning",
        action="store_true",
        help="Explicitly display authenticator provisioning URI after creation",
    )
    args = parser.parse_args()

    password = getpass.getpass("Administrator password: ")
    confirm_password = getpass.getpass("Confirm administrator password: ")
    if password != confirm_password:
        print("Error: Administrator passwords do not match.", file=sys.stderr)
        return 1

    with Session(engine) as session:
        try:
            user = create_admin_user(
                session,
                args.email,
                password,
                officer_id=args.officer_id,
                organisation=args.organisation,
            )
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    print(f"Bootstrapped initial administrator {user.email} (id={user.id})")
    print(f"MFA status: pending first TOTP verification (mfa_enabled={user.mfa_enabled})")
    if args.show_provisioning and user.totp_secret:
        uri = build_totp_uri(user.totp_secret, user.email)
        print(f"Provisioning URI: {uri}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
