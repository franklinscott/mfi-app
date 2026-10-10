"""Restore a backup into a temporary database and run basic integrity checks."""
from __future__ import annotations

import argparse
import sys
from pathlib import Path

import pyodbc

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import Config


def _master_connection() -> pyodbc.Connection:
    conn_str = Config.DB_CONNECTION_STRING.replace(
        f"Database={Config.DB_DATABASE};",
        "Database=master;"
    )
    conn = pyodbc.connect(conn_str, timeout=30)
    conn.autocommit = True
    return conn


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify an MFI backup by restoring it to a temporary DB.")
    parser.add_argument("backup_file", help="Path to .bak file")
    parser.add_argument("--verify-db", default="MFI_RESTORE_VERIFY", help="Temporary restore database name")
    args = parser.parse_args()

    bak = Path(args.backup_file).resolve()
    if not bak.exists():
        raise SystemExit(f"Backup file not found: {bak}")

    with _master_connection() as conn:
        cur = conn.cursor()
        cur.execute("RESTORE FILELISTONLY FROM DISK = ?", str(bak))
        files = cur.fetchall()
        logical_data = files[0][0]
        logical_log = files[1][0]

        data_file = bak.parent / f"{args.verify_db}.mdf"
        log_file = bak.parent / f"{args.verify_db}_log.ldf"

        cur.execute(f"""
            IF DB_ID('{args.verify_db}') IS NOT NULL
            BEGIN
              EXEC('ALTER DATABASE [{args.verify_db}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{args.verify_db}];');
            END
        """)
        while cur.nextset():
            pass
        cur.execute(f"""
            RESTORE DATABASE [{args.verify_db}]
            FROM DISK = N'{str(bak)}'
            WITH MOVE N'{logical_data}' TO N'{str(data_file)}',
                 MOVE N'{logical_log}' TO N'{str(log_file)}',
                 REPLACE, RECOVERY
        """)
        while cur.nextset():
            pass
        cur.execute(f"DBCC CHECKDB([{args.verify_db}]) WITH NO_INFOMSGS")
        while cur.nextset():
            pass
        cur.execute(f"SELECT COUNT(*) FROM [{args.verify_db}].sys.tables")
        table_count = cur.fetchone()[0]
        print(f"Restore verified: {args.verify_db} ({table_count} tables)")

        cur.execute(f"ALTER DATABASE [{args.verify_db}] SET SINGLE_USER WITH ROLLBACK IMMEDIATE; DROP DATABASE [{args.verify_db}];")
        while cur.nextset():
            pass
        print(f"Temporary database dropped: {args.verify_db}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
