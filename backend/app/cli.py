"""Administrative, non-HTTP commands for WorkFlowX."""
import argparse
import getpass

from sqlalchemy import select, text

import app.models  # noqa: F401
from app.database.connection import SessionLocal, engine
from app.modules.identity.models import User
from app.modules.identity.service import normalize_email
from app.modules.identity.security import hash_password
from app.modules.platform_admin.models import PlatformAdministrator


def bootstrap_platform_admin() -> int:
    email = normalize_email(input("Platform administrator email: "))
    name = input("Display name: ").strip()
    password = getpass.getpass("Password: ")
    confirmation = getpass.getpass("Confirm password: ")
    if not name or len(password) < 12 or password != confirmation:
        print("Invalid input; name is required, password must be at least 12 characters, and entries must match.")
        return 2
    lock_connection = None
    if engine.dialect.name == "mysql":
        lock_connection = engine.connect()
        if lock_connection.execute(text("SELECT GET_LOCK('workflowx_platform_admin_bootstrap', 10)")).scalar() != 1:
            lock_connection.close()
            print("Could not obtain the platform administrator bootstrap lock.")
            return 5
    else:
        print("Platform administrator bootstrap requires the configured MySQL database.")
        return 5
    try:
        with SessionLocal() as db:
            try:
                with db.begin():
                    if db.scalar(select(PlatformAdministrator.id).limit(1)) is not None:
                        print("Platform administrator already exists; bootstrap is one-time only.")
                        return 3
                    if db.scalar(select(User.id).where(User.email == email)) is not None:
                        print("This account already exists. Bootstrap refuses account promotion.")
                        return 4
                    user = User(email=email, display_name=name, password_hash=hash_password(password), is_active=True)
                    db.add(user)
                    db.flush()
                    db.add(PlatformAdministrator(user_id=user.id, is_active=True))
                print("Initial platform administrator created.")
                return 0
            except Exception:
                db.rollback()
                raise
    finally:
        if lock_connection is not None:
            try:
                lock_connection.execute(text("SELECT RELEASE_LOCK('workflowx_platform_admin_bootstrap')"))
            finally:
                lock_connection.close()


def main() -> int:
    parser = argparse.ArgumentParser(prog="workflowx")
    parser.add_subparsers(dest="command", required=True).add_parser("platform-admin-bootstrap")
    args = parser.parse_args()
    if args.command == "platform-admin-bootstrap":
        return bootstrap_platform_admin()
    return 2


if __name__ == "__main__":
    raise SystemExit(main())
