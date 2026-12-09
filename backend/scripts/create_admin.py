import argparse
import getpass
import sys
from pathlib import Path

from sqlmodel import Session, select

BACKEND_DIR = Path(__file__).resolve().parents[1]
if str(BACKEND_DIR) not in sys.path:
    sys.path.insert(0, str(BACKEND_DIR))

from app.core.database import engine
from app.core.security import hash_password
from app.models.database import User, UserRole


def create_admin_user(session: Session, email: str, password: str) -> User:
    """Create an active admin user, raising ValueError if the email already exists."""
    normalized_email = email.strip().lower()
    if not normalized_email or not password:
        raise ValueError("Email and password must be non-empty")

    existing = session.exec(select(User).where(User.email == normalized_email)).first()
    if existing is not None:
        raise ValueError(f"User already exists for email: {normalized_email}")

    user = User(
        email=normalized_email,
        password_hash=hash_password(password),
        role=UserRole.ADMIN,
        active=True,
    )
    session.add(user)
    session.commit()
    session.refresh(user)
    return user


def main() -> int:
    parser = argparse.ArgumentParser(description="Create an admin user for Kaaval AI.")
    parser.add_argument("--email", required=True, help="Admin email address")
    parser.add_argument(
        "--password",
        default=None,
        help="Admin password (prompted interactively if omitted)",
    )
    args = parser.parse_args()

    password = args.password if args.password is not None else getpass.getpass("Admin password: ")
    with Session(engine) as session:
        try:
            user = create_admin_user(session, args.email, password)
        except ValueError as exc:
            print(f"Error: {exc}", file=sys.stderr)
            return 1

    print(f"Created admin user {user.email} (id={user.id})")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
