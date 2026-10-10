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


# ────────────────────────────────────────────────────────────────────────────
# Request-level unit of work
#
# Every state-changing request (POST) runs as ONE database transaction:
# helpers stop committing individually, and the request commits once at the
# end — or rolls back entirely if anything failed (including errors a route
# caught and turned into a flash message). This keeps sub-ledgers and the GL
# in step: either the member balance AND its journal entry are saved, or
# neither is.
# ────────────────────────────────────────────────────────────────────────────

def _g():
    """flask.g when inside an app context, else None (scripts, migrations)."""
    try:
        from flask import g, has_app_context
    except ImportError:
        return None
    return g if has_app_context() else None


def in_unit_of_work():
    g = _g()
    return bool(g is not None and getattr(g, '_uow', False))


def begin_unit_of_work():
    g = _g()
    if g is None:
        return
    g._uow = True
    g._uow_failed = False
    g._uow_fail_reason = None


def mark_unit_of_work_failed(reason=''):
    """Force the current request to roll back, even if the route recovers."""
    g = _g()
    if g is not None and getattr(g, '_uow', False):
        if not g._uow_failed:
            g._uow_fail_reason = str(reason)[:300]
        g._uow_failed = True


def unit_of_work_failed():
    g = _g()
    return bool(g is not None and getattr(g, '_uow_failed', False))


def end_unit_of_work(commit=True):
    """Commit or roll back the request transaction. Returns True if committed."""
    g = _g()
    if g is None or not getattr(g, '_uow', False):
        return False
    g._uow = False
    conn = getattr(g, 'db', None)
    if conn is None:
        return False
    if commit and not g._uow_failed:
        try:
            conn.commit()
            return True
        except Exception as e:
            logger.error(f"Unit-of-work commit failed: {e}")
            try:
                conn.rollback()
            except Exception:
                pass
            raise DatabaseError(f"Commit failed: {e}")
    try:
        conn.rollback()
        logger.warning(f"Unit of work rolled back: {getattr(g, '_uow_fail_reason', None) or 'request failed'}")
    except Exception as e:
        logger.error(f"Unit-of-work rollback failed: {e}")
    return False


def _commit(conn):
    """Commit unless we are inside the request unit of work."""
    if not in_unit_of_work():
        conn.commit()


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
        n = cur.rowcount
        _commit(c)
        return n
    except pyodbc.DatabaseError as e:
        logger.error(f"Execute failed: {str(e)}, SQL: {sql[:100]}")
        mark_unit_of_work_failed(e)
        raise DatabaseError(f"Execute failed: {str(e)}")
    except Exception as e:
        logger.error(f"Unexpected error in execute: {str(e)}")
        mark_unit_of_work_failed(e)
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
        _commit(c)
        return new_id
    except pyodbc.DatabaseError as e:
        logger.error(f"Insert failed: {str(e)}")
        mark_unit_of_work_failed(e)
        raise DatabaseError(f"Insert failed: {str(e)}")


@contextmanager
def db_transaction():
    """Context manager for multi-statement transactions with rollback on error.

    Re-entrant: nested blocks join the outer transaction, and only the
    outermost block commits. Inside the request unit of work it never commits
    itself; a failure marks the whole request for rollback.
    """
    conn = get_db()
    g = _g()
    depth = getattr(g, '_tx_depth', 0) if g is not None else 0
    if g is not None:
        g._tx_depth = depth + 1
    try:
        yield conn
        if depth == 0 and not in_unit_of_work():
            conn.commit()
            logger.debug("Transaction committed successfully")
    except Exception as e:
        mark_unit_of_work_failed(e)
        if depth == 0:
            try:
                conn.rollback()
                logger.debug(f"Transaction rolled back due to: {str(e)}")
            except Exception as rb_error:
                logger.error(f"Rollback failed: {str(rb_error)}")
        logger.error(f"Transaction error: {str(e)}")
        # Business-rule errors (ValueError, e.g. overpayment) keep their own
        # type and message; everything else surfaces as DatabaseError.
        if isinstance(e, (DatabaseError, ValueError)) or depth > 0:
            raise
        raise DatabaseError(f"Transaction failed: {str(e)}")
    finally:
        if g is not None:
            g._tx_depth = depth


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
        mark_unit_of_work_failed(e)
        raise


def _execute_c(conn, sql, params=()):
    """Execute using existing connection (for use within transactions)."""
    try:
        cur = conn.cursor()
        cur.execute(sql, params)
        return cur.rowcount
    except pyodbc.DatabaseError as e:
        logger.error(f"_execute_c failed: {str(e)}")
        mark_unit_of_work_failed(e)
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
