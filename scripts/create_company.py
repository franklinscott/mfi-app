"""Create a new company database from the master MFI template."""
from __future__ import annotations

import argparse
import re
import secrets
import sys
from pathlib import Path

import pyodbc
from werkzeug.security import generate_password_hash

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
import setup_db


ROOT = Path(__file__).resolve().parents[1]


def _slug(value: str) -> str:
    s = re.sub(r"[^A-Za-z0-9]+", "_", value.strip()).strip("_").upper()
    return s or "COMPANY"


def _master_conn(driver: str, server: str) -> pyodbc.Connection:
    conn = pyodbc.connect(
        f"Driver={{{driver}}};Server={server};Database=master;"
        "Trusted_Connection=yes;TrustServerCertificate=yes;Encrypt=no;",
        autocommit=True,
        timeout=30,
    )
    return conn


def _company_conn(driver: str, server: str, database: str) -> pyodbc.Connection:
    return pyodbc.connect(
        f"Driver={{{driver}}};Server={server};Database={database};"
        "Trusted_Connection=yes;TrustServerCertificate=yes;Encrypt=no;",
        autocommit=True,
        timeout=30,
    )


def _write_company_env(company_dir: Path, database: str, driver: str, server: str,
                       app_name: str, port: int) -> Path:
    env_path = company_dir / ".env"
    secret = secrets.token_hex(32)
    env_path.write_text(
        "\n".join([
            f"APP_NAME={app_name}",
            f"DB_SERVER={server}",
            f"DB_DATABASE={database}",
            f"DB_DRIVER={driver}",
            f"FLASK_SECRET_KEY={secret}",
            "FLASK_ENV=development",
            "FLASK_DEBUG=False",
            "SESSION_COOKIE_SECURE=False",
            "SESSION_COOKIE_HTTPONLY=True",
            "SESSION_COOKIE_SAMESITE=Lax",
            "LOG_LEVEL=INFO",
            f"LOG_FILE=logs/{database.lower()}.log",
            "APP_HOST=0.0.0.0",
            f"APP_PORT={port}",
            "APP_HTTPS=False",
            "USE_WAITRESS=True",
            "MAX_CONTENT_LENGTH=16777216",
            "",
        ]),
        encoding="utf-8",
    )
    return env_path


def _write_start_script(company_dir: Path, env_path: Path, company_code: str, port: int) -> Path:
    bat_path = company_dir / f"start_{company_code.lower()}.bat"
    rel_env = env_path.relative_to(ROOT)
    bat_path.write_text(
        "\n".join([
            "@echo off",
            "cd /d \"%~dp0\\..\\..\"",
            f"set MFI_ENV_FILE={rel_env}",
            "set USE_WAITRESS=True",
            f"echo Starting {company_code} on http://127.0.0.1:{port}",
            "if not exist \".venv\\Scripts\\python.exe\" (",
            "  echo Virtual environment not found. Run setup/install first.",
            "  pause",
            "  exit /b 1",
            ")",
            "\".venv\\Scripts\\python.exe\" run.py",
            "pause",
            "",
        ]),
        encoding="utf-8",
    )
    return bat_path


def main() -> int:
    parser = argparse.ArgumentParser(description="Create a new isolated company database.")
    parser.add_argument("--name", required=True, help="Company display name")
    parser.add_argument("--code", help="Short code, e.g. ABC")
    parser.add_argument("--database", help="Database name. Default: MFI_<CODE>")
    parser.add_argument("--server", default=".", help="SQL Server name")
    parser.add_argument("--driver", default="ODBC Driver 17 for SQL Server", help="ODBC driver")
    parser.add_argument("--admin-user", default="admin")
    parser.add_argument("--admin-password", default="admin123")
    parser.add_argument("--port", type=int, default=5000)
    parser.add_argument("--address", default="")
    parser.add_argument("--phone", default="")
    parser.add_argument("--email", default="")
    parser.add_argument("--license-no", default="")
    parser.add_argument("--drop-existing", action="store_true", help="Drop existing database with same name")
    args = parser.parse_args()

    company_code = _slug(args.code or args.name)
    database = args.database or f"MFI_{company_code}"
    company_dir = ROOT / "companies" / company_code.lower()
    company_dir.mkdir(parents=True, exist_ok=True)

    with _master_conn(args.driver, args.server) as conn:
        cur = conn.cursor()
        cur.execute("SELECT name FROM sys.databases WHERE name=?", database)
        exists = cur.fetchone() is not None
        if exists and not args.drop_existing:
            raise SystemExit(f"Database {database} already exists. Use --drop-existing only if you intend to recreate it.")
        if exists:
            cur.execute(f"ALTER DATABASE [{database}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE")
            cur.execute(f"DROP DATABASE [{database}]")
        cur.execute(f"CREATE DATABASE [{database}]")

    with _company_conn(args.driver, args.server, database) as conn:
        cur = conn.cursor()
        for stmt in setup_db.DDL.strip().split(";\n\n"):
            stmt = stmt.strip()
            if stmt:
                cur.execute(stmt)
        # Tenant tables default company_id=1, so the company row must exist
        # before the seed rows that reference it.
        cur.execute(
            "INSERT INTO companies(company_code,company_name,database_name) VALUES(?,?,?)",
            (company_code, args.name, database)
        )
        for sql, seed_rows in setup_db.SEED:
            for params in seed_rows:
                cur.execute(sql, params)
        cur.execute("""
            INSERT INTO company_settings
              (company_name,short_name,license_no,address,phone,email,report_footer)
            VALUES(?,?,?,?,?,?,?)
        """, (args.name, company_code, args.license_no or None, args.address or None,
              args.phone or None, args.email or None, f"Generated for {args.name}"))
        cur.execute(
            """
            INSERT INTO users(username,password_hash,full_name,role,force_password_change)
            VALUES(?,?,?,?,1)
            """,
            (args.admin_user, generate_password_hash(args.admin_password), "Administrator", "admin")
        )

    env_path = _write_company_env(company_dir, database, args.driver, args.server, args.name, args.port)
    bat_path = _write_start_script(company_dir, env_path, company_code, args.port)

    print(f"Company created: {args.name}")
    print(f"Database: {database}")
    print(f"Env file: {env_path}")
    print(f"Start script: {bat_path}")
    print(f"Initial login: {args.admin_user} / {args.admin_password}")
    print("The admin user must change this password on first login.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
