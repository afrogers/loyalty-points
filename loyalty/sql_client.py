import psycopg2
import psycopg2.extras
from typing import Any
from contextlib import contextmanager

from pydantic import BaseModel

from pydantic_settings import BaseSettings

DBConnection = psycopg2.extensions.connection


class Settings(BaseSettings):
    DATABASE_URL: str


class QueryResult(BaseModel):
    rows: list[dict[str, Any]]
    row_count: int


def connect() -> DBConnection:
    settings = Settings.model_validate({})
    conn = psycopg2.connect(settings.DATABASE_URL)
    conn.autocommit = True
    return conn


def execute(conn: DBConnection, sql: str, **params) -> QueryResult:
    """
    Execute a SQL statement and return results.

    Auto-commits unless called within a transaction context.

    Args:
        conn: DBConnection object
        sql: SQL statement to execute (use %(name)s for parameter placeholders)
        **params: Named parameters for parameterized queries

    Returns:
        QueryResult object containing rows and row count
    """
    with conn.cursor(cursor_factory=psycopg2.extras.RealDictCursor) as curs:
        curs.execute(sql, params or None)
        return QueryResult(
            rows=list(curs.fetchall() if curs.description else []),
            row_count=curs.rowcount
        )


@contextmanager
def transaction(conn: DBConnection):
    """
    Context manager for wrapping multiple execute calls in a single transaction.

    Commits on successful completion, rolls back on exception.

    Args:
        conn: DBConnection object

    Yields:
        The connection object

    Example:
        with transaction(conn):
            execute(conn, "INSERT INTO users (name) VALUES ('Alice')")
            execute(conn, "INSERT INTO users (name) VALUES ('Bob')")
    """
    if not conn.autocommit:
        raise RuntimeError("Connection is already in a transaction")
    conn.autocommit = False
    try:
        yield
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.autocommit = True
