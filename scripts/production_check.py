"""Production readiness checks for the MicroFinance app."""
from __future__ import annotations

import importlib
import sys
from pathlib import Path

import pyodbc
from werkzeug.security import check_password_hash

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import Config


REQUIRED_TABLES = [
    "users", "members", "groups", "loan_accounts", "loan_schedule",
    "loan_transactions", "savings_accounts", "savings_transactions",
    "journal_entries", "journal_lines", "audit_log", "working_days",
    "collection_batches", "cash_consolidations"
]


def check(name: str, ok: bool, detail: str = "") -> bool:
    status = "OK" if ok else "FAIL"
    print(f"{status:4} {name}{' - ' + detail if detail else ''}")
    return ok


def main() -> int:
    failures = 0

    weak_secret = (
        not Config.FLASK_SECRET_KEY or
        Config.FLASK_SECRET_KEY in {"dev-secret-key-change-in-production", "your-secret-key-here-change-in-production"} or
        len(Config.FLASK_SECRET_KEY) < 32
    )
    failures += not check("secret key", not weak_secret, "set a long random FLASK_SECRET_KEY")
    failures += not check("debug disabled", not Config.DEBUG, "FLASK_DEBUG must be False")
    failures += not check("server host", Config.APP_HOST in {"0.0.0.0", "127.0.0.1"}, f"APP_HOST={Config.APP_HOST}")
    failures += not check("upload limit", Config.MAX_CONTENT_LENGTH >= 8 * 1024 * 1024, f"{Config.MAX_CONTENT_LENGTH} bytes")

    backup_dir = Path("backups")
    backup_dir.mkdir(exist_ok=True)
    test_file = backup_dir / ".write_test"
    try:
        test_file.write_text("ok", encoding="utf-8")
        test_file.unlink()
        backup_ok = True
    except OSError as e:
        backup_ok = False
        backup_error = str(e)
    else:
        backup_error = ""
    failures += not check("backup folder writable", backup_ok, backup_error)

    try:
        conn = pyodbc.connect(Config.DB_CONNECTION_STRING, timeout=10)
        cur = conn.cursor()
        cur.execute("SELECT DB_NAME()")
        db_name = cur.fetchone()[0]
        failures += not check("database connection", db_name == Config.DB_DATABASE, db_name)
        for table in REQUIRED_TABLES:
            cur.execute("SELECT COUNT(*) FROM sys.tables WHERE name=?", table)
            failures += not check(f"table {table}", cur.fetchone()[0] == 1)
        cur.execute("SELECT COUNT(*) FROM users WHERE is_active=1")
        failures += not check("active users", cur.fetchone()[0] > 0)
        cur.execute("SELECT username, password_hash FROM users WHERE is_active=1")
        default_users = [r[0] for r in cur.fetchall() if check_password_hash(r[1], "admin123")]
        failures += not check("no default admin123 passwords", not default_users,
                              ", ".join(default_users))
        try:
            cur.execute("SELECT username FROM users WHERE is_active=1 AND force_password_change=1")
            forced = [r[0] for r in cur.fetchall()]
            failures += not check("no pending forced password changes", not forced,
                                  ", ".join(forced))
        except Exception:
            failures += not check("password-change columns", False, "run app once to apply migrations")
        cur.execute("SELECT COUNT(*) FROM gl_accounts WHERE is_active=1")
        failures += not check("chart of accounts", cur.fetchone()[0] >= 6)
        conn.close()
    except Exception as e:
        failures += 1
        check("database connection", False, str(e))

    try:
        app_mod = importlib.import_module("app")
        client = app_mod.app.test_client()
        rv = client.get("/healthz")
        failures += not check("health endpoint", rv.status_code in (200, 503), f"HTTP {rv.status_code}")
        rv = client.get("/service-worker.js")
        failures += not check("service worker", rv.status_code == 200, f"HTTP {rv.status_code}")
    except Exception as e:
        failures += 1
        check("app import", False, str(e))

    if failures:
        print(f"\nProduction check failed: {failures} issue(s)")
        return 1
    print("\nProduction check passed")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
