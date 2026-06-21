"""Create a SQL Server backup for the configured MFI database."""
from __future__ import annotations

import argparse
import sys
from datetime import datetime
from pathlib import Path

import pyodbc

sys.path.insert(0, str(Path(__file__).resolve().parents[1]))
from config import Config


def main() -> int:
    parser = argparse.ArgumentParser(description="Back up the configured MFI SQL Server database.")
    parser.add_argument("--out-dir", default="backups", help="Directory where .bak files are written.")
    args = parser.parse_args()

    out_dir = Path(args.out_dir).resolve()
    out_dir.mkdir(parents=True, exist_ok=True)
    ts = datetime.now().strftime("%Y%m%d_%H%M%S")
    backup_path = out_dir / f"{Config.DB_DATABASE}_{ts}.bak"

    conn = pyodbc.connect(Config.DB_CONNECTION_STRING, timeout=30)
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute(
        f"BACKUP DATABASE [{Config.DB_DATABASE}] "
        f"TO DISK = N'{str(backup_path)}' WITH FORMAT, INIT, "
        f"NAME = N'{Config.DB_DATABASE} Full Backup'"
    )
    print(f"Backup created: {backup_path}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
