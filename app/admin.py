"""Platform admin CLI. Usage:
python -m app.admin create-tenant --name "Asha Kurtis" --vpa asha@okicici --owner-email asha@example.com [--payee-name "Asha"]
The owner password is read from the ADMIN_OWNER_PASSWORD env var or prompted for, never taken as an argument.
"""

import argparse
import getpass
import os
import sys

from sqlalchemy.exc import IntegrityError

from app.db import SessionLocal
from app.tenancy import ValidationError, create_tenant


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(prog="python -m app.admin")
    sub = parser.add_subparsers(dest="cmd", required=True)
    ct = sub.add_parser("create-tenant")
    ct.add_argument("--name", required=True)
    ct.add_argument("--vpa", required=True)
    ct.add_argument("--owner-email", required=True)
    ct.add_argument("--payee-name", default="")
    args = parser.parse_args(argv)

    password = os.environ.get("ADMIN_OWNER_PASSWORD") or getpass.getpass("Owner password: ")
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


if __name__ == "__main__":
    sys.exit(main())
