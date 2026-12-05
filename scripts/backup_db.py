"""Create a SQL Server backup for the configured MFI database."""
from __future__ import annotations

import argparse
import re
import sys
from datetime import datetime, timedelta
from pathlib import Path

import pyodbc

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import Config


def _clean_db_name(name: str) -> str:
    """Validate database identifier to prevent SQL injection."""
    if not re.match(r'^[A-Za-z0-9_]+$', name):
        raise ValueError(f"Invalid database name '{name}'. Only alphanumeric characters and underscores are allowed.")
    return name


def _prune_old_backups(out_dir: Path, db_name: str, retention_days: int) -> int:
    """Remove backup files older than retention_days."""
    if retention_days <= 0:
        return 0
    cutoff = datetime.now() - timedelta(days=retention_days)
    pruned = 0
    for f in out_dir.glob(f"{db_name}_*.bak"):
        if f.is_file():
            try:
                mtime = datetime.fromtimestamp(f.stat().st_mtime)
                if mtime < cutoff:
                    f.unlink()
                    pruned += 1
            except Exception as e:
                print(f"Warning: Could not remove old backup {f.name}: {e}")
    return pruned


def main() -> int:
    parser = argparse.ArgumentParser(description="Back up the configured MFI SQL Server database.")
    parser.add_argument("--out-dir", default="backups", help="Directory where .bak files are written.")
    parser.add_argument("--verify", action="store_true", help="Run RESTORE VERIFYONLY to validate backup integrity.")
    parser.add_argument("--retention-days", type=int, default=0, help="Days to keep backups (0 = retain all).")
    args = parser.parse_args()

    db_name = _clean_db_name(Config.DB_DATABASE)
    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = out_dir / f"{db_name}_{ts}.bak"
    safe_backup_path = str(backup_path).replace("'", "''")

    conn = pyodbc.connect(Config.DB_CONNECTION_STRING, timeout=30)
    conn.autocommit = True
    cur = conn.cursor()

    # Attempt backup with CHECKSUM and COMPRESSION for speed, smaller size, and page validation
    try:
        cur.execute(
            f"BACKUP DATABASE [{db_name}] "
            f"TO DISK = N'{safe_backup_path}' WITH FORMAT, INIT, CHECKSUM, COMPRESSION, "
            f"NAME = N'{db_name} Full Backup'"
        )
    except pyodbc.Error as e:
        # If server version does not support COMPRESSION, fallback without COMPRESSION
        if "COMPRESSION" in str(e).upper():
            print("Note: Backup compression not supported on this SQL Server edition; falling back to standard backup.")
            cur.execute(
                f"BACKUP DATABASE [{db_name}] "
                f"TO DISK = N'{safe_backup_path}' WITH FORMAT, INIT, CHECKSUM, "
                f"NAME = N'{db_name} Full Backup'"
            )
        else:
            raise

    # BACKUP sends progress messages; drain them so the statement runs to
    # completion. Exiting with the statement still in flight aborts the
    # backup server-side and deletes the partial file.
    while cur.nextset():
        pass

    if not backup_path.exists() or backup_path.stat().st_size == 0:
        raise SystemExit(f"Backup reported success but no file exists at {backup_path}")
    print(f"Backup created successfully: {backup_path}")

    # Optional verification
    if args.verify:
        print("Verifying backup integrity...")
        cur.execute(f"RESTORE VERIFYONLY FROM DISK = N'{safe_backup_path}' WITH CHECKSUM")
        while cur.nextset():
            pass
        print("Backup verified successfully.")

    # Retention cleanup
    if args.retention_days > 0:
        pruned_count = _prune_old_backups(out_dir, db_name, args.retention_days)
        if pruned_count:
            print(f"Pruned {pruned_count} backup(s) older than {args.retention_days} day(s).")

    return 0


if __name__ == "__main__":
    raise SystemExit(main())
