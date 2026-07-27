r"""Reset imported/operational data so the company can be re-imported cleanly.

Preview only:
    .\.venv\Scripts\python.exe reset_imported_data.py

Apply reset:
    .\.venv\Scripts\python.exe reset_imported_data.py --apply --confirm WIPE_IMPORTED_DATA

If SQL backup permission blocks the reset:
    .\.venv\Scripts\python.exe reset_imported_data.py --apply --confirm WIPE_IMPORTED_DATA --no-backup

Preserves users, company profile/logo, programs, GL chart of accounts, banks/business
entities, static files, and app configuration. Clears imported/operational portfolio data.
"""
import argparse
import os
import sys
from pathlib import Path
from datetime import datetime
from db import _open_connection

CONFIRM_TEXT = 'WIPE_IMPORTED_DATA'

BASE_DELETE_TABLES = [
    'collection_batch_lines',
    'collection_batches',
    'cash_consolidations',
    'group_fund_transactions',
    'cheque_register',
    'fee_transactions',
    'loan_transactions',
    'loan_schedule',
    'savings_transactions',
    'savings_accounts',
    'member_documents',
    'message_queue',
    'member_status_history',
    'loan_accounts',
    'members',
    'groups',
    'working_days',
    'holidays',
    'journal_lines',
    'journal_entries',
]
OFFICER_TABLES = ['program_officers']
PRESERVED_TABLES = {
    'users', 'company_settings', 'programs', 'gl_accounts', 'business_entities',
    'audit_log'
}


LOW_MEMORY_TABLES = [
    'collection_batch_lines', 'collection_batches', 'cash_consolidations',
    'group_fund_transactions', 'cheque_register', 'fee_transactions',
    'loan_transactions', 'loan_schedule', 'savings_transactions',
    'savings_accounts', 'member_documents', 'message_queue',
    'member_status_history', 'loan_accounts', 'members', 'groups',
    'working_days', 'holidays', 'journal_lines', 'journal_entries'
]


def low_memory_reset(conn, include_officers=False):
    """Run a compact reset batch with minimal metadata reads."""
    tables = LOW_MEMORY_TABLES + (['program_officers'] if include_officers else [])
    disable = "\n".join(
        f"IF OBJECT_ID(N'dbo.{t}', N'U') IS NOT NULL ALTER TABLE dbo.{qident(t)} NOCHECK CONSTRAINT ALL;"
        for t in tables
    )
    deletes = "\n".join(
        f"IF OBJECT_ID(N'dbo.{t}', N'U') IS NOT NULL DELETE FROM dbo.{qident(t)};"
        for t in tables
    )
    reseeds = "\n".join(
        f"IF OBJECT_ID(N'dbo.{t}', N'U') IS NOT NULL AND OBJECTPROPERTY(OBJECT_ID(N'dbo.{t}'), 'TableHasIdentity') = 1 DBCC CHECKIDENT (N'dbo.{t}', RESEED, 0) WITH NO_INFOMSGS;"
        for t in reversed(tables)
    )
    enable = "\n".join(
        f"IF OBJECT_ID(N'dbo.{t}', N'U') IS NOT NULL ALTER TABLE dbo.{qident(t)} CHECK CONSTRAINT ALL;"
        for t in tables
    )
    officer_cleanup = "IF OBJECT_ID(N'dbo.users', N'U') IS NOT NULL UPDATE dbo.[users] SET officer_id=NULL;" if include_officers else ""
    batch = f"""
SET NOCOUNT ON;
{disable}
IF OBJECT_ID(N'dbo.journal_entries', N'U') IS NOT NULL
    UPDATE dbo.[journal_entries] SET reversed_by_entry_id=NULL, reversal_of_entry_id=NULL;
{officer_cleanup}
{deletes}
{reseeds}
{enable}
"""
    cur = conn.cursor()
    cur.execute(batch)


def qident(name):
    return '[' + str(name).replace(']', ']]') + ']'


def table_exists(cur, table):
    cur.execute('SELECT 1 FROM sys.tables WHERE name=?', table)
    return cur.fetchone() is not None


def count_table(cur, table):
    if not table_exists(cur, table):
        return None
    cur.execute(f'SELECT COUNT(*) FROM {qident(table)}')
    return int(cur.fetchone()[0])


def existing_tables(cur, tables):
    return [t for t in tables if table_exists(cur, t)]


def expand_child_tables(cur, tables, include_officers=False):
    """Add child tables that FK into tables we plan to clear, unless explicitly preserved."""
    selected = set(existing_tables(cur, tables))
    if include_officers and table_exists(cur, 'program_officers'):
        selected.add('program_officers')
    changed = True
    while changed:
        changed = False
        cur.execute('''
            SELECT child.name AS child_table, parent.name AS parent_table
            FROM sys.foreign_keys fk
            JOIN sys.tables child ON child.object_id=fk.parent_object_id
            JOIN sys.tables parent ON parent.object_id=fk.referenced_object_id
        ''')
        for child, parent in cur.fetchall():
            child = str(child)
            parent = str(parent)
            if parent in selected and child not in selected and child not in PRESERVED_TABLES:
                selected.add(child)
                changed = True
    # Keep intended operational order first, then append discovered child tables.
    ordered = []
    for t in BASE_DELETE_TABLES + (OFFICER_TABLES if include_officers else []):
        if t in selected and t not in ordered:
            ordered.append(t)
    for t in sorted(selected):
        if t not in ordered:
            ordered.insert(0, t)
    return ordered


def backup_database(backup_dir):
    os.makedirs(backup_dir, exist_ok=True)
    conn = _open_connection()
    conn.autocommit = True
    try:
        cur = conn.cursor()
        cur.execute('SELECT DB_NAME()')
        db_name = cur.fetchone()[0]
        ts = datetime.now().strftime('%Y%m%d_%H%M%S')
        backup_path = os.path.join(backup_dir, f'{db_name}_before_reset_{ts}.bak')
        safe_db = str(db_name).replace(']', ']]')
        safe_path = backup_path.replace("'", "''")
        cur.execute(f"BACKUP DATABASE [{safe_db}] TO DISK=N'{safe_path}' WITH INIT")
        return backup_path
    finally:
        conn.close()


def fk_constraints(cur, tables):
    """Return FKs where child or parent is in target tables."""
    if not tables:
        return []
    placeholders = ','.join('?' for _ in tables)
    params = list(tables) + list(tables)
    cur.execute(f'''
        SELECT child.name AS child_table, fk.name AS fk_name
        FROM sys.foreign_keys fk
        JOIN sys.tables child ON child.object_id=fk.parent_object_id
        JOIN sys.tables parent ON parent.object_id=fk.referenced_object_id
        WHERE child.name IN ({placeholders}) OR parent.name IN ({placeholders})
        ORDER BY child.name, fk.name
    ''', params)
    return [(str(r[0]), str(r[1])) for r in cur.fetchall()]


def set_constraints(cur, constraints, enabled):
    action = 'CHECK' if enabled else 'NOCHECK'
    for table, fk in constraints:
        cur.execute(f'ALTER TABLE {qident(table)} {action} CONSTRAINT {qident(fk)}')


def reseed_identity(cur, table):
    safe_literal = qident(table).replace("'", "''")
    cur.execute(f'''
        IF OBJECTPROPERTY(OBJECT_ID(N'{safe_literal}'), 'TableHasIdentity') = 1
            DBCC CHECKIDENT (N'{safe_literal}', RESEED, 0) WITH NO_INFOMSGS
    ''')


def print_counts(cur, tables):
    total = 0
    print('Operational data reset preview')
    print('=' * 42)
    for table in tables:
        cnt = count_table(cur, table)
        if cnt is None:
            print(f'{table:30} missing')
            continue
        total += cnt
        print(f'{table:30} {cnt:>10}')
    print('-' * 42)
    print(f'Total rows in scope: {total:,}')
    return total


def _prepare_company_env(company):
    if not company:
        return None
    env_path = Path('companies') / company / '.env'
    if not env_path.exists():
        raise SystemExit(f'Company env file not found: {env_path}')
    os.environ['MFI_ENV_FILE'] = str(env_path)
    # config.py reads MFI_ENV_FILE at import time, so reload config/db modules.
    import importlib
    import config as config_module
    import db as db_module
    importlib.reload(config_module)
    importlib.reload(db_module)
    globals()['_open_connection'] = db_module._open_connection
    return env_path


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--company', default='', help='Company folder name, e.g. blissone or lendme')
    parser.add_argument('--apply', action='store_true')
    parser.add_argument('--confirm', default='')
    parser.add_argument('--include-officers', action='store_true')
    parser.add_argument('--no-backup', action='store_true')
    parser.add_argument('--force', action='store_true', help='Continue if SQL backup fails')
    parser.add_argument('--low-memory', action='store_true', help='Skip preview/counts and use compact SQL reset batch')
    args = parser.parse_args()
    env_path = _prepare_company_env(args.company)
    if env_path:
        print(f'Using company env: {env_path}')

    conn = _open_connection()
    try:
        cur = conn.cursor()
        tables = expand_child_tables(cur, BASE_DELETE_TABLES, args.include_officers)
        print_counts(cur, tables)

        if not args.apply:
            print('\nPreview only. Nothing was deleted.')
            company_arg = f' --company {args.company}' if args.company else ''
            print(f'To apply: .\\.venv\\Scripts\\python.exe reset_imported_data.py{company_arg} --apply --confirm {CONFIRM_TEXT} --no-backup')
            return

        if args.confirm != CONFIRM_TEXT:
            raise SystemExit(f'Confirmation failed. Re-run with --confirm {CONFIRM_TEXT}')
    finally:
        conn.close()

    backup_path = None
    if not args.no_backup:
        try:
            backup_path = backup_database(os.path.join(os.getcwd(), 'backups'))
            print(f'Backup created: {backup_path}')
        except Exception as e:
            if not args.force:
                raise SystemExit(
                    f'Backup failed, so reset was stopped: {e}\n'
                    f'Run again with --no-backup only if you already have a backup.'
                )
            print(f'WARNING: backup failed but --force was used: {e}')

    conn = _open_connection()
    try:
        conn.autocommit = False
        if args.low_memory:
            print('Running compact low-memory reset batch...')
            low_memory_reset(conn, args.include_officers)
        else:
            cur = conn.cursor()
            tables = expand_child_tables(cur, BASE_DELETE_TABLES, args.include_officers)
            constraints = fk_constraints(cur, tables)

            print('Disabling foreign-key constraints...')
            set_constraints(cur, constraints, enabled=False)

            if table_exists(cur, 'journal_entries'):
                cur.execute('UPDATE journal_entries SET reversed_by_entry_id=NULL, reversal_of_entry_id=NULL')
            if args.include_officers and table_exists(cur, 'users'):
                cur.execute('UPDATE users SET officer_id=NULL')

            for table in tables:
                if table_exists(cur, table):
                    print(f'Deleting {table}...')
                    cur.execute(f'DELETE FROM {qident(table)}')

            for table in reversed(tables):
                if table_exists(cur, table):
                    reseed_identity(cur, table)

            print('Re-enabling foreign-key constraints...')
            set_constraints(cur, constraints, enabled=True)
        conn.commit()
    except Exception as e:
        conn.rollback()
        print(f'FAILED during reset: {e}', file=sys.stderr)
        raise
    finally:
        conn.close()

    print('Reset complete. Re-import in this order: Groups, Members, Loans, Loan Repayments, Security Deposits.')
    if backup_path:
        print(f'Backup kept at: {backup_path}')


if __name__ == '__main__':
    main()
