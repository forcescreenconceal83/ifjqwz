# 📡 Trading signals: https://194-242-56-10.sslip.io/m/gh
"""Create the first admin (or any) user.

Usage:
    python -m app.cli create-user --email admin@example.com --role admin
The password is read from the ADMIN_PASSWORD env var, or prompted for.
"""

from __future__ import annotations

import argparse
import getpass
import os
import sys

from app.core.errors import ConflictError
from app.database.session import get_sessionmaker
from app.models import UserRole
from app.services.audit import record_audit
from app.services.auth import create_user


def _create_user(args: argparse.Namespace) -> int:
    password = os.environ.get("ADMIN_PASSWORD")
    if not password:
        password = getpass.getpass("Password: ")
        if password != getpass.getpass("Confirm password: "):
            print("Passwords do not match", file=sys.stderr)
            return 1
    with get_sessionmaker()() as db:
        try:
            user = create_user(db, email=args.email, password=password,
                               role=UserRole(args.role), full_name=args.name)
        except ConflictError as exc:
            print(exc.message, file=sys.stderr)
            return 0 if args.if_missing else 1
        except ValueError as exc:
            print(f"Invalid password: {exc}", file=sys.stderr)
            return 1
        record_audit(db, action="user.created", user_id=None, entity_type="user",
                     entity_id=str(user.id), details={"via": "cli", "role": user.role})
        db.commit()
        print(f"Created {user.role} user {user.email} (id={user.id})")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(prog="app.cli")
    sub = parser.add_subparsers(dest="cmd", required=True)
    cu = sub.add_parser("create-user", help="Create a user")
    cu.add_argument("--email", required=True)
    cu.add_argument("--role", choices=[r.value for r in UserRole], default="viewer")
    cu.add_argument("--name", default=None)
    cu.add_argument("--if-missing", action="store_true",
                    help="Exit 0 if the user already exists (for scripts)")
    args = parser.parse_args()
    if args.cmd == "create-user":
        return _create_user(args)
    return 1


if __name__ == "__main__":
    raise SystemExit(main())
