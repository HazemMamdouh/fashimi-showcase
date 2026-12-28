"""Connection pool, transactions and the migration runner."""

import logging
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

from psycopg import Connection, adapters
from psycopg.rows import DictRow, dict_row
from psycopg.types.numeric import FloatLoader
from psycopg_pool import ConnectionPool

from .config import get_settings

log = logging.getLogger(__name__)
MIGRATIONS = Path(__file__).parent / "migrations"
MIGRATION_LOCK = 7_301_993  # any constant: serialises migrating processes

Conn = Connection[DictRow]
_pool: ConnectionPool[Conn] | None = None

# Body sizes and scores need no exact decimals, and JSON should carry numbers instead of strings.
adapters.register_loader("numeric", FloatLoader)


def pool() -> ConnectionPool[Conn]:
    global _pool
    if _pool is None:
        _pool = ConnectionPool(
            get_settings().database_url,
            min_size=1,
            max_size=12,
            timeout=10,
            kwargs={"row_factory": dict_row, "options": "-c statement_timeout=15000 -c timezone=UTC"},
            open=True,
        )
    return _pool


def close_pool() -> None:
    global _pool
    if _pool is not None:
        _pool.close()
        _pool = None


@contextmanager
def transaction() -> Iterator[Conn]:
    """One pooled connection, one transaction: commits on success, rolls back on any error."""
    with pool().connection() as conn:
        yield conn


def move_row(conn: Conn, source: str, target: str, where: str, params: tuple[object, ...]) -> int | None:
    """Moves one row between a table and its archive in a single statement: it is never in both, and never
    in neither. Shared columns are matched by name, so the two tables may differ. Returns the row's id."""
    names = [
        r["column_name"]
        for r in conn.execute(
            "SELECT column_name FROM information_schema.columns WHERE table_schema = current_schema() "
            "AND table_name = %s INTERSECT SELECT column_name FROM information_schema.columns "
            "WHERE table_schema = current_schema() AND table_name = %s",
            (source, target),
        )
    ]
    listing, key = ", ".join(names), "id" if "id" in names else "try_on_id"
    row = conn.execute(
        f"WITH moved AS (DELETE FROM {source} WHERE {where} RETURNING *) "
        f"INSERT INTO {target} ({listing}) SELECT {listing} FROM moved RETURNING {key} AS id",
        params,
    ).fetchone()
    return row["id"] if row else None


def migrate(dsn: str | None = None) -> list[str]:
    """Applies pending migrations in order, each in its own transaction. Safe to run from many processes."""
    applied = []
    with Connection.connect(dsn or get_settings().database_url, autocommit=True) as conn:
        conn.execute("SELECT pg_advisory_lock(%s)", (MIGRATION_LOCK,))
        conn.execute(
            "CREATE TABLE IF NOT EXISTS schema_migrations "
            "(name text PRIMARY KEY, applied_at timestamptz NOT NULL DEFAULT now())"
        )
        done = {row[0] for row in conn.execute("SELECT name FROM schema_migrations")}
        for path in sorted(MIGRATIONS.glob("*.sql")):
            if path.name in done:
                continue
            with conn.transaction():
                conn.execute(path.read_text(encoding="utf-8"))
                conn.execute("INSERT INTO schema_migrations (name) VALUES (%s)", (path.name,))
            log.info("applied %s", path.name)
            applied.append(path.name)
    return applied
