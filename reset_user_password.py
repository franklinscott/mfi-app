"""Emergency password recovery for a user account on the application server.

Passwords are stored as one-way hashes, so an existing password cannot be
recovered. This script instead sets a temporary password, clears any lockout,
and forces the user to choose a new password at next login.

Examples:
    .venv/Scripts/python.exe reset_user_password.py --list
    .venv/Scripts/python.exe reset_user_password.py admin --generate
    .venv/Scripts/python.exe reset_user_password.py admin --env-file companies/blissone/.env.cloud
"""
import argparse
import getpass
import os
import secrets
import string
import sys

DEFAULT_PASSWORD = 'admin123'


def parse_args():
    parser = argparse.ArgumentParser(
        description="Reset an MFI user password and require a change at next login."
    )
    parser.add_argument("username", nargs="?", help="Username to recover")
    parser.add_argument(
        "--env-file",
        help="Company environment file, for example companies/blissone/.env.cloud",
    )
    parser.add_argument(
        "--list", action="store_true",
        help="List user accounts and exit without changing anything",
    )
    parser.add_argument(
        "--generate", action="store_true",
        help="Generate a random temporary password instead of prompting",
    )
    parser.add_argument(
        "--activate", action="store_true",
        help="Re-enable the account if it is deactivated",
    )
    parser.add_argument(
        "--yes", action="store_true",
        help="Skip the confirmation prompt",
    )
    args = parser.parse_args()
    if not args.list and not args.username:
        parser.error("a username is required unless --list is used")
    return args


def _generate_password(length=16):
    """Return a random password that satisfies the application policy."""
    alphabet = string.ascii_letters + string.digits
    while True:
        password = ''.join(secrets.choice(alphabet) for _ in range(length))
        if any(c.isupper() for c in password) and any(c.isdigit() for c in password):
            return password


def _print_users(rows, check_password_hash):
    print(f"{'USERNAME':<20} {'ROLE':<10} {'ACTIVE':<7} {'CHANGE':<7} FLAGS")
    for u in rows:
        flags = []
        if u.get('locked_until'):
            flags.append('LOCKED')
        if check_password_hash(u['password_hash'], DEFAULT_PASSWORD):
            flags.append('DEFAULT-PASSWORD')
        print(
            f"{u['username']:<20} {(u.get('role') or ''):<10} "
            f"{'yes' if u.get('is_active') else 'no':<7} "
            f"{'yes' if u.get('force_password_change') else 'no':<7} "
            f"{' '.join(flags)}"
        )


def main():
    args = parse_args()
    if args.env_file:
        os.environ["MFI_ENV_FILE"] = os.path.abspath(args.env_file)

    from config import Config
    from db import execute, rows, row
    from validators import validate_password_strength, ValidationError
    from werkzeug.security import generate_password_hash, check_password_hash

    print(f"Target database: {Config.DB_DATABASE} on {Config.DB_SERVER}")

    if args.list:
        users = rows(
            "SELECT id, username, role, is_active, force_password_change, "
            "locked_until, password_hash FROM users ORDER BY username"
        )
        if not users:
            print("No user accounts found.")
            return 1
        _print_users(users, check_password_hash)
        return 0

    user = row(
        "SELECT id, username, is_active FROM users WHERE username=?",
        (args.username,),
    )
    if not user:
        print(f"User '{args.username}' was not found in {Config.DB_DATABASE}.")
        return 1

    if args.generate:
        password = _generate_password()
    else:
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

    if not args.yes:
        print(
            f"Reset password for '{user['username']}' in database "
            f"'{Config.DB_DATABASE}'? The user must change it at next login."
        )
        if input("Type 'reset' to continue: ").strip().lower() != 'reset':
            print("Cancelled.")
            return 1

    set_active = ", is_active=1" if args.activate else ""
    execute(
        "UPDATE users SET password_hash=?, force_password_change=1, "
        "password_changed_at=NULL, failed_login_count=0, locked_until=NULL"
        + set_active +
        " WHERE id=?",
        (generate_password_hash(password), user['id']),
    )

    print(f"Password reset for '{user['username']}'. A change is required at next login.")
    if args.generate:
        print(f"Temporary password: {password}")
    if args.activate:
        print("Account is active.")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception as exc:
        print(f"Password reset failed: {exc}")
        sys.exit(1)
