"""Emergency password recovery for a user account on the application server."""
import argparse
import getpass
import os
import sys


def parse_args():
    parser = argparse.ArgumentParser(
        description="Reset an MFI user password and require a change at next login."
    )
    parser.add_argument("username", help="Username to recover")
    parser.add_argument(
        "--env-file",
        help="Company environment file, for example companies/blissone/.env.cloud",
    )
    return parser.parse_args()


def main():
    args = parse_args()
    if args.env_file:
        os.environ["MFI_ENV_FILE"] = os.path.abspath(args.env_file)

    from app import execute, row
    from validators import validate_password_strength, ValidationError
    from werkzeug.security import generate_password_hash

    user = row("SELECT id, username FROM users WHERE username=?", (args.username,))
    if not user:
        print(f"User '{args.username}' was not found.")
        return 1

    password = getpass.getpass("Temporary password: ")
    confirmation = getpass.getpass("Confirm temporary password: ")
    if password != confirmation:
        print("Passwords do not match.")
        return 1

    try:
        validate_password_strength(password)
    except ValidationError as exc:
        print(exc.message)
        return 1

    execute("""
        UPDATE users
        SET password_hash=?, force_password_change=1, password_changed_at=NULL
        WHERE id=?
    """, (generate_password_hash(password), user["id"]))
    print(f"Password reset for '{user['username']}'. A change is required at next login.")
    return 0


if __name__ == "__main__":
    sys.exit(main())
