"""Account administration from the command line.

    python -m docassist.admin create-user someone@example.com
    python -m docassist.admin reset-password someone@example.com
    python -m docassist.admin google
"""
from __future__ import annotations

import argparse
import getpass
import sys

from fastapi import HTTPException
from sqlalchemy import delete, select

from .auth import check_new_password, clean_email, hash_password
from .config import ROOT
from .db import LoginSession, User, create_tables, session_scope


def set_up_google() -> None:
    """Ask for the Google sign-in settings and write them to .env, keeping everything else."""
    print("You need two values from https://console.cloud.google.com/auth/clients (press Ctrl+C to stop).")
    print("The client ID is a long code ending in .apps.googleusercontent.com, not a name you choose.")
    while not (client_id := input("Client ID: ").strip()).endswith(".apps.googleusercontent.com"):
        print("That isn't a client ID. Copy the whole code ending in .apps.googleusercontent.com.")
    while not (secret := getpass.getpass("Client secret (hidden as you paste): ").strip()):
        print("The secret can't be blank.")
    values = {"GOOGLE_CLIENT_ID": client_id, "GOOGLE_CLIENT_SECRET": secret}
    path = ROOT / ".env"
    lines = path.read_text().splitlines() if path.exists() else []
    lines = [line for line in lines if line.split("=")[0].strip() not in values]
    path.write_text("\n".join([*lines, *(f"{k}={v}" for k, v in values.items())]) + "\n")
    path.chmod(0o600)
    print("Saved to .env. Restart the app to show the Google button.")


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("command", choices=["create-user", "reset-password", "google"])
    parser.add_argument("email", nargs="?")
    args = parser.parse_args()
    if args.command == "google":
        return set_up_google()
    if not args.email:
        parser.error("an email address is needed")
    create_tables()
    try:
        email = clean_email(args.email)
        password = getpass.getpass("New password: ")
        check_new_password(password, email)
    except HTTPException as exc:
        sys.exit(exc.detail)
    with session_scope() as db:
        user = db.scalar(select(User).where(User.email == email))
        if args.command == "create-user":
            if user:
                sys.exit("That account already exists.")
            db.add(User(email=email, password_hash=hash_password(password)))
        else:
            if not user:
                sys.exit("No account uses that email.")
            user.password_hash = hash_password(password)
            db.execute(delete(LoginSession).where(LoginSession.user_id == user.id))
    print("Done.")


if __name__ == "__main__":
    main()
