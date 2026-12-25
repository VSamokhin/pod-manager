"""Brings the database to the schema this version of the app needs, using the Alembic scripts in app/migrations.

Runs on every start. All pending migrations share one transaction: they all apply, or the database stays as it was.
How to write a migration, and the rules for one, are in CONTRIBUTING.md.
"""

import logging
import sqlite3
from collections import Counter
from collections.abc import Iterator
from contextlib import closing, contextmanager
from pathlib import Path
from typing import Any

from alembic import command
from alembic.config import Config
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import NullPool, create_engine, event, inspect, make_url
from sqlalchemy.engine import Connection, Engine

from . import config

log = logging.getLogger("pod.migrate")


class DatabaseTooNewError(RuntimeError):
    """The database was upgraded by a version of the app that this one knows nothing about."""


def default_url() -> str:
    config.ensure_dirs()
    return f"sqlite:///{config.DB_PATH}"


def alembic_config() -> Config:
    cfg = Config()
    cfg.set_main_option("script_location", str(Path(__file__).parent / "migrations").replace("%", "%%"))
    return cfg


def _engine(url: str) -> Engine:
    """An engine for schema changes only.

    Python's sqlite3 leaves schema changes outside its automatic transactions, so BEGIN is sent by hand. Foreign keys
    are off, because changing a column can mean replacing its table, and dropping the old one would cascade into the
    rows that refer to it. SQLite ignores that switch inside a transaction, so it is set on connect.
    """
    engine = create_engine(url, poolclass=NullPool)

    @event.listens_for(engine, "connect")
    def _connect(dbapi_conn: Any, _record: Any) -> None:
        dbapi_conn.isolation_level = None
        dbapi_conn.execute("PRAGMA foreign_keys=OFF")

    @event.listens_for(engine, "begin")
    def _begin(conn: Connection) -> None:
        conn.exec_driver_sql("BEGIN IMMEDIATE")

    return engine


def _broken_references(conn: Connection) -> Counter[tuple[str, str]]:
    return Counter((row[0], row[2]) for row in conn.exec_driver_sql("PRAGMA foreign_key_check"))


@contextmanager
def transaction(url: str) -> Iterator[Connection]:
    """A connection for running migrations. Rolls everything back on an error or if rows lost what they refer to."""
    with _engine(url).begin() as conn:
        before = _broken_references(conn)
        yield conn
        if broken := _broken_references(conn) - before:
            raise RuntimeError(f"Migration would leave broken references (table, refers to): {dict(broken)}")


def _backup(path: Path, target: str) -> Path:
    """Copy the database to backups/before-<revision>.db next to it; a retry of the same upgrade replaces the copy."""
    copy = path.parent / "backups" / f"before-{target}.db"
    copy.parent.mkdir(exist_ok=True)
    partial = copy.with_suffix(".partial")
    partial.unlink(missing_ok=True)
    with closing(sqlite3.connect(path)) as source, closing(sqlite3.connect(partial)) as dest:
        source.backup(dest)
    partial.replace(copy)
    return copy


def upgrade(url: str) -> None:
    """Apply the pending migrations, after a backup if there is data to lose."""
    cfg = alembic_config()
    scripts = ScriptDirectory.from_config(cfg)
    head = scripts.get_current_head()
    if head is None:
        raise RuntimeError("No migrations found in app/migrations/versions")
    with _engine(url).connect() as conn:
        current = MigrationContext.configure(conn).get_current_revision()
        has_data = bool(inspect(conn).get_table_names())
    if current == head:
        return
    if current is not None and current not in {s.revision for s in scripts.walk_revisions()}:
        raise DatabaseTooNewError(
            f"The database is at revision {current}, which this version of the app ({config.APP_VERSION}) does not "
            "know: a newer version or another branch upgraded it. Run that version again, or restore a backup from "
            "the backups folder next to the database (see README, Updating)."
        )
    database = make_url(url).database
    if has_data and database:
        log.info("Database backed up to %s", _backup(Path(database), head))
    with transaction(url) as conn:
        cfg.attributes["connection"] = conn
        command.upgrade(cfg, "head")
    log.info("Database upgraded from %s to %s", current or "no revision", head)
