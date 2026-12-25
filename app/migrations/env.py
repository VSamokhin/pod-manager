"""Alembic's entry point, for the app's own upgrade on start and for the `alembic` command."""

from alembic import context
from sqlalchemy.engine import Connection

from app import migrate
from app.db import Base


def run(connection: Connection) -> None:
    # Batch mode: SQLite can't change most things about a column in place, so Alembic replaces the table.
    context.configure(connection=connection, target_metadata=Base.metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()


if context.is_offline_mode():
    raise SystemExit("--sql is not supported: migrations may read the database they change.")

given = context.config.attributes.get("connection")
if given is not None:
    run(given)
else:
    with migrate.transaction(migrate.default_url()) as own:
        run(own)
