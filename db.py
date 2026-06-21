"""
Database connection and helper functions with proper error handling.
"""
import pyodbc
import logging
import time
from contextlib import contextmanager
from config import Config

logger = logging.getLogger(__name__)


class DatabaseError(Exception):
    """Custom exception for database operations."""
    pass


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
