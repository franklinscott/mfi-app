"""
Database connection and helper functions with proper error handling.
"""
import pyodbc
import logging
import time
import re
from contextlib import contextmanager
from config import Config

logger = logging.getLogger(__name__)


class DatabaseError(Exception):
    """Custom exception for database operations."""
    pass


TENANT_TABLES = {
    'users', 'company_settings', 'program_officers', 'groups', 'members', 'programs',
    'loan_accounts', 'loan_schedule', 'loan_transactions', 'savings_accounts',
    'savings_transactions', 'group_fund_transactions', 'collection_batches',
    'collection_batch_lines', 'journal_entries', 'journal_lines', 'fee_transactions',
    'working_days', 'holidays', 'business_entities', 'cheque_register',
    'cash_consolidations', 'approval_requests', 'accounting_periods', 'import_batches',
    'audit_log', 'member_documents', 'message_queue'
}


def current_company_id(default=1):
    try:
        from flask import g, session
        if getattr(g, 'company_id', None):
            return int(g.company_id)
        return int(session.get('company_id') or default)
    except Exception:
        return default


def _tenant_stamp_insert(sql, params=()):
    """Add company_id to INSERT statements for tenant tables when omitted."""
    m = re.match(r'(?is)^(\s*INSERT\s+INTO\s+)([\[\]A-Za-z0-9_\.]+)(\s*\()([^)]*)(\)\s*VALUES\s*\()(.+)$', str(sql).strip())
    if not m:
        return sql, params
    table = m.group(2).replace('[', '').replace(']', '').split('.')[-1].lower()
    cols = [c.strip().replace('[', '').replace(']', '').lower() for c in m.group(4).split(',')]
    if table not in TENANT_TABLES or 'company_id' in cols:
        return sql, params
    stamped_sql = f"{m.group(1)}{m.group(2)}{m.group(3)}company_id,{m.group(4)}{m.group(5)}?,{m.group(6)}"
    stamped_params = (current_company_id(),) + tuple(params or ())
    return stamped_sql, stamped_params


def _open_connection():
    """Open a raw pyodbc connection with retry on transient timeouts."""
    last_exc = None
    for attempt in range(3):
        try:
            return pyodbc.connect(Config.DB_CONNECTION_STRING, timeout=30)
        except pyodbc.DatabaseError as e:
            last_exc = e
            if '258' in str(e) or 'timeout' in str(e).lower():
                logger.warning(f"DB connection attempt {attempt+1} timed out, retrying...")
                time.sleep(1)
            else:
                break
        except Exception as e:
            last_exc = e
            break
    logger.error(f"Database connection failed after retries: {str(last_exc)}")
    raise DatabaseError(f"Unable to connect to database: {str(last_exc)}")


def get_db():
    """Return a per-request cached connection (one connection per HTTP request).
    Falls back to a fresh connection when called outside a request context
    (e.g. schema migrations at startup)."""
    try:
        from flask import g
        if not hasattr(g, 'db') or g.db is None:
            g.db = _open_connection()
        return g.db
    except RuntimeError:
        # Outside application context — return a standalone connection
        return _open_connection()


def rows(sql, params=()):
    """Execute SELECT and return list of dicts (uses per-request connection)."""
    try:
        c = get_db()
        cur = c.cursor()
        cur.execute(sql, params)
        cols = [d[0] for d in cur.description] if cur.description else []
        return [dict(zip(cols, r)) for r in cur.fetchall()]
    except pyodbc.DatabaseError as e:
        logger.error(f"Database query failed: {str(e)}, SQL: {sql[:100]}")
        raise DatabaseError(f"Query failed: {str(e)}")


def row(sql, params=()):
    """Execute SELECT and return first row as dict or None."""
    result = rows(sql, params)
    return result[0] if result else None


def scalar(sql, params=()):
    """Execute SELECT and return single scalar value."""
    try:
        c = get_db()
        cur = c.cursor()
        cur.execute(sql, params)
        r = cur.fetchone()
        return r[0] if r else None
    except pyodbc.DatabaseError as e:
        logger.error(f"Scalar query failed: {str(e)}")
        raise DatabaseError(f"Query failed: {str(e)}")


def execute(sql, params=()):
    """Execute INSERT/UPDATE/DELETE and return row count."""
    try:
        c = get_db()
        cur = c.cursor()
        cur.execute(sql, params)
        c.commit()
        return cur.rowcount
    except pyodbc.DatabaseError as e:
        logger.error(f"Execute failed: {str(e)}, SQL: {sql[:100]}")
        raise DatabaseError(f"Execute failed: {str(e)}")
    except Exception as e:
        logger.error(f"Unexpected error in execute: {str(e)}")
        raise


def insert(sql, params=()):
    """Execute INSERT and return new ID."""
    try:
        c = get_db()
        sql, params = _tenant_stamp_insert(sql, params)
        cur = c.cursor()
        cur.execute(sql, params)
        cur.execute("SELECT ISNULL(CAST(SCOPE_IDENTITY() AS INT), ISNULL(CAST(@@IDENTITY AS INT), 0))")
        r = cur.fetchone()
        new_id = r[0] if r else None
        c.commit()
        return new_id
    except pyodbc.DatabaseError as e:
        logger.error(f"Insert failed: {str(e)}")
        raise DatabaseError(f"Insert failed: {str(e)}")


@contextmanager
def db_transaction():
    """Context manager for multi-statement transactions with rollback on error.
    Uses the per-request connection; commits/rolls back without closing it."""
    conn = get_db()
    try:
        yield conn
        conn.commit()
        logger.debug("Transaction committed successfully")
    except Exception as e:
        try:
            conn.rollback()
            logger.debug(f"Transaction rolled back due to: {str(e)}")
        except Exception as rb_error:
            logger.error(f"Rollback failed: {str(rb_error)}")
        logger.error(f"Transaction error: {str(e)}")
        raise DatabaseError(f"Transaction failed: {str(e)}")


def _insert_c(conn, sql, params=()):
    """Insert using existing connection (for use within transactions)."""
    try:
        sql, params = _tenant_stamp_insert(sql, params)
        cur = conn.cursor()
        cur.execute(sql, params)
        cur.execute("SELECT ISNULL(CAST(SCOPE_IDENTITY() AS INT), ISNULL(CAST(@@IDENTITY AS INT), 0))")
        return cur.fetchone()[0]
    except pyodbc.DatabaseError as e:
        logger.error(f"_insert_c failed: {str(e)}")
        raise


def _execute_c(conn, sql, params=()):
    """Execute using existing connection (for use within transactions)."""
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        return cur.rowcount
    except pyodbc.DatabaseError as e:
        logger.error(f"_execute_c failed: {str(e)}")
        raise


def _is_parameterized_safe(sql):
    """
    Basic check to ensure query uses parameterized approach.
    Look for ? placeholders instead of string concatenation.
    Returns True if query appears safe, False if suspicious.
    """
    sql_upper = sql.upper()
    # Allow CASE, WHEN, THEN, IS, etc. in legitimate SQL
    keywords_with_colons = ['IDENTITY', 'NULL', 'CAST', 'GETDATE', 'COUNT', 'SUM', 'MAX', 'MIN']
    
    # Simple heuristic: flag queries that have bare strings (like 'value' not as a param)
    # This is imperfect but catches obvious concatenation issues
    if "' + " in sql or "\" + " in sql:
        return False
    
    return True
