"""Platform admin CLI. Usage:
python -m app.admin create-tenant --name "Asha Kurtis" --vpa asha@okicici --owner-email asha@example.com [--payee-name "Asha"]
python -m app.admin reset-password --email asha@example.com   (a seller forgot their password; signs them out everywhere)
The password is read from the ADMIN_OWNER_PASSWORD env var or prompted for, never taken as an argument.
"""

import argparse
import getpass
import os
import sys

from sqlalchemy import delete, select
from sqlalchemy.exc import IntegrityError

from app.db import SessionLocal
from app.models import Session, User
from app.security import hash_password
from app.tenancy import ValidationError, check_password, create_tenant


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.admin")
    sub = parser.add_subparsers(dest="cmd", required=True)
    ct = sub.add_parser("create-tenant")
    ct.add_argument("--name", required=True)
    ct.add_argument("--vpa", required=True)
    ct.add_argument("--owner-email", required=True)
    ct.add_argument("--payee-name", default="")
    rp = sub.add_parser("reset-password")
    rp.add_argument("--email", required=True)
    args = parser.parse_args(argv)

    password = os.environ.get("ADMIN_OWNER_PASSWORD") or getpass.getpass("New password: " if args.cmd == "reset-password" else "Owner password: ")
    if args.cmd == "reset-password":
        return reset_password(args.email, password)
    with SessionLocal() as db:
        try:
            tenant = create_tenant(db, name=args.name, vpa=args.vpa, payee_name=args.payee_name, owner_email=args.owner_email, owner_password=password)
        except ValidationError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        except IntegrityError:
            print("error: owner_email: already in use", file=sys.stderr)
            return 2
    print(f"created tenant {tenant.id} ({tenant.name})")
    return 0


def reset_password(email: str, password: str) -> int:
    with SessionLocal() as db:
        user = db.scalar(select(User).where(User.email == email.strip().lower()))
        if user is None:
            print("error: no user with that email", file=sys.stderr)
            return 2
        try:
            user.password_hash = hash_password(check_password(password))
        except ValidationError as e:
            print(f"error: {e}", file=sys.stderr)
            return 2
        db.execute(delete(Session).where(Session.user_id == user.id))
        db.commit()
    # The login throttle lives in the app's memory: after 10 failed tries the user still waits up to 15 minutes.
    print("password reset; all their sessions ended")
    return 0


if __name__ == "__main__":
    sys.exit(main())
