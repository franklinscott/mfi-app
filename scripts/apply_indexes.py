"""Apply the performance-index script to the configured MFI database.

Usage:
    set MFI_ENV_FILE=companies/blissone/.env
    .venv/Scripts/python.exe scripts/apply_indexes.py --dry-run
    .venv/Scripts/python.exe scripts/apply_indexes.py

Index creation can take a while on a large database; run it outside peak
hours. The script is idempotent (existing indexes are skipped).
"""
import argparse
import pathlib
import sys

ROOT = pathlib.Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))

from config import Config  # noqa: E402

SQL_FILE = ROOT / 'scripts' / 'add_performance_indexes.sql'


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--dry-run', action='store_true', help='print the SQL only')
    args = parser.parse_args()

    sql = SQL_FILE.read_text(encoding='utf-8')
    print(f"Target database: {Config.DB_DATABASE} on {Config.DB_SERVER}")
    if args.dry_run:
        print(sql)
        return 0

    import pyodbc
    conn = pyodbc.connect(Config.DB_CONNECTION_STRING, autocommit=True, timeout=0)
    try:
        conn.cursor().execute(sql)
    finally:
        conn.close()
    print("Performance indexes ensured.")
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
