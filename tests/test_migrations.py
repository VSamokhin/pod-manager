"""Database migrations: fresh databases, databases from before Alembic, and what happens when one goes wrong."""

import sqlite3
from contextlib import closing
from pathlib import Path

import pytest
from alembic import command
from alembic.autogenerate import compare_metadata
from alembic.runtime.migration import MigrationContext
from alembic.script import ScriptDirectory
from sqlalchemy import create_engine, inspect

from app import config, db, migrate

SCHEMAS = Path(__file__).parent / "schemas"
SCRIPTS = ScriptDirectory.from_config(migrate.alembic_config())
HEAD = SCRIPTS.get_current_head()

DATA = """
INSERT INTO users VALUES (1, 'viktor', 'hash', 'admin', 1, '2026-11-27 10:00:00');
INSERT INTO drop_states VALUES (1, 'Future', '#888888', 10, 1);
INSERT INTO goods_types (id, name, description, active) VALUES (1, 'Mug', '', 1);
INSERT INTO templates (id, name, description, params_json, created_at)
    VALUES (17, 'My frame', '', '{"padding": 8}', '2026-11-27 10:00:00');
INSERT INTO images VALUES (5, 'Fox', 'fox.png', 'a.png', 'image/png', 'raster', 10, 20, 30, 1, 1, 'unknown',
    'animal', 'note', NULL, 17, 1, '2026-11-27 10:00:00');
INSERT INTO drops VALUES (3, 'Spring', '', 1, '2027-03-01', '2026-11-27 10:00:00');
INSERT INTO drop_images VALUES (9, 3, 5, 0, 'front');
INSERT INTO drop_image_goods VALUES (9, 1);
"""


def query(path, sql):
    with closing(sqlite3.connect(path)) as conn:
        return conn.execute(sql).fetchall()


def contents(path):
    tables = [t for (t,) in query(path, "SELECT name FROM sqlite_master WHERE type = 'table' ORDER BY name")]
    return {t: query(path, f'SELECT * FROM "{t}" ORDER BY 1') for t in tables}  # noqa: S608 - names from the database


def url(path):
    return f"sqlite:///{path}"


@pytest.fixture
def path(tmp_path):
    return tmp_path / "pod.db"


@pytest.fixture(params=["v0.0.1", "last_before_alembic"])
def old(request, path):
    with closing(sqlite3.connect(path)) as conn:
        conn.executescript((SCHEMAS / f"{request.param}.sql").read_text() + DATA)
    return path


@pytest.fixture
def next_migration(tmp_path, monkeypatch):
    """Adds one more migration after the current ones, with the given body."""
    original = migrate.alembic_config

    def add(body):
        folder = tmp_path / "extra"
        folder.mkdir(exist_ok=True)
        (folder / "next.py").write_text(
            f"import sqlalchemy as sa\nfrom alembic import op\n\nfrom app.db import NAMING_CONVENTION\n\n"
            f"revision = 'next'\ndown_revision = {HEAD!r}\n\n\ndef upgrade():\n{body}"
        )

        def with_extra():
            cfg = original()
            cfg.set_main_option("path_separator", "newline")
            cfg.set_main_option("version_locations", f"{SCRIPTS.versions}\n{folder}")
            return cfg

        monkeypatch.setattr(migrate, "alembic_config", with_extra)

    return add


def test_history_is_one_line():
    assert len(SCRIPTS.get_heads()) == 1, "two migrations follow the same one: point the newer one at the other"


def test_migrations_build_exactly_the_models(path, tmp_path):
    """Fails when a model changed without a migration: run `alembic revision --autogenerate -m "..."`."""
    migrate.upgrade(url(path))
    engine = create_engine(url(path))
    with engine.connect() as conn:
        context = MigrationContext.configure(conn, opts={"compare_server_default": True})
        assert compare_metadata(context, db.Base.metadata) == []
    engine.dispose()

    # Alembic doesn't compare these, and silently loses them when it replaces a table.
    models = tmp_path / "models.db"
    engine = create_engine(url(models))
    db.Base.metadata.create_all(engine)
    engine.dispose()

    def details(database):
        tables = query(database, "SELECT name, upper(sql) FROM sqlite_master WHERE type = 'table'")
        return {
            name: [sql.count(word) for word in ("AUTOINCREMENT", "COLLATE", "CHECK (")]
            for name, sql in tables
            if name != "alembic_version"
        }

    assert details(path) == details(models)


def test_old_database_is_upgraded_and_keeps_its_data(old):
    before = contents(old)
    migrate.upgrade(url(old))
    after = contents(old)
    assert after["alembic_version"] == [(HEAD,)]
    assert set(db.Base.metadata.tables) <= set(after)
    for table in ("users", "drop_states", "images", "drops", "drop_images", "drop_image_goods"):
        assert after[table] == before[table], table
    assert query(old, "SELECT id, name, params_json FROM templates") == [(17, "My frame", '{"padding": 8}')]
    assert query(old, "PRAGMA foreign_key_check") == []
    # Every column the app uses is there, whatever version the database came from.
    engine = create_engine(url(old))
    for name, table in db.Base.metadata.tables.items():
        assert {c.name for c in table.columns} <= {c["name"] for c in inspect(engine).get_columns(name)}, name
    engine.dispose()


def test_backup_is_made_only_when_there_is_something_to_upgrade(old, tmp_path):
    before = contents(old)
    migrate.upgrade(url(old))
    [backup] = (tmp_path / "backups").iterdir()
    assert backup.name == f"before-{HEAD}.db"
    assert contents(backup) == before
    backup.unlink()
    migrate.upgrade(url(old))  # already up to date
    assert not list((tmp_path / "backups").iterdir())


def test_new_database_needs_no_backup(path, tmp_path):
    migrate.upgrade(url(path))
    assert not (tmp_path / "backups").exists()


def test_failed_migration_changes_nothing(old, next_migration):
    before = contents(old)
    next_migration(
        "    op.add_column('drops', sa.Column('season', sa.String(10)))\n"
        "    op.execute(\"UPDATE images SET title = 'gone'\")\n"
        "    op.execute('SELECT * FROM no_such_table')\n"
    )
    with pytest.raises(Exception, match="no_such_table"):
        migrate.upgrade(url(old))
    assert contents(old) == before


def test_migration_may_not_leave_broken_references(old, next_migration):
    before = contents(old)
    next_migration("    op.execute('DELETE FROM images')\n")
    with pytest.raises(RuntimeError, match="broken references"):
        migrate.upgrade(url(old))
    assert contents(old) == before


def test_replacing_a_table_keeps_the_rows_that_refer_to_it(old, next_migration):
    """Also shows how to drop a constraint that has no name in databases from before Alembic."""
    next_migration(
        "    with op.batch_alter_table('drops', naming_convention=NAMING_CONVENTION) as batch:\n"
        "        batch.alter_column('name', type_=sa.String(300), existing_nullable=False)\n"
        "        batch.drop_constraint('fk_drops_state_id_drop_states', type_='foreignkey')\n"
    )
    migrate.upgrade(url(old))
    assert query(old, "SELECT id, drop_id, image_id, notes FROM drop_images") == [(9, 3, 5, "front")]
    assert query(old, "SELECT * FROM drop_image_goods") == [(9, 1)]
    assert query(old, "PRAGMA foreign_key_list(drops)") == []


def test_database_from_a_newer_version_is_refused(old, tmp_path):
    migrate.upgrade(url(old))
    with closing(sqlite3.connect(old)) as conn, conn:
        conn.execute("UPDATE alembic_version SET version_num = 'from_the_future'")
    before = contents(old)
    with pytest.raises(migrate.DatabaseTooNewError, match="from_the_future"):
        migrate.upgrade(url(old))
    assert contents(old) == before


def test_missing_scripts_are_an_error(path, tmp_path, monkeypatch):
    cfg = migrate.alembic_config()
    cfg.set_main_option("version_locations", str(tmp_path))
    monkeypatch.setattr(migrate, "alembic_config", lambda: cfg)
    with pytest.raises(RuntimeError, match="No migrations found"):
        migrate.upgrade(url(path))


def test_alembic_command_uses_the_app_database(tmp_path, monkeypatch):
    monkeypatch.setattr(config, "DB_PATH", tmp_path / "pod.db")
    command.upgrade(migrate.alembic_config(), "head")
    assert query(tmp_path / "pod.db", "SELECT * FROM alembic_version") == [(HEAD,)]
    command.check(migrate.alembic_config())
    with pytest.raises(SystemExit, match="not supported"):
        command.upgrade(migrate.alembic_config(), "head", sql=True)
