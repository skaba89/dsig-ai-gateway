from __future__ import annotations

import os
from logging.config import fileConfig
from pathlib import Path

from alembic import context
from sqlalchemy import create_engine, pool

config = context.config
if config.config_file_name:
    fileConfig(config.config_file_name)


def migration_url() -> str:
    path = os.getenv("MIGRATION_DATABASE_URL_FILE")
    url = Path(path).read_text().strip() if path else os.getenv("MIGRATION_DATABASE_URL", "")
    if not url:
        raise SystemExit("MIGRATION_DATABASE_URL(_FILE) requis (role proprietaire)")
    return url


def run_migrations_online() -> None:
    engine = create_engine(migration_url(), poolclass=pool.NullPool)
    with engine.connect() as connection:
        # Une seule migration a la fois, meme si deux deploiements se croisent.
        connection.exec_driver_sql("SELECT pg_advisory_lock(842001)")
        context.configure(connection=connection, target_metadata=None, transaction_per_migration=True)
        with context.begin_transaction():
            context.run_migrations()
        connection.exec_driver_sql("SELECT pg_advisory_unlock(842001)")
        connection.commit()


if context.is_offline_mode():
    raise SystemExit("mode offline non supporte : executer contre une base")
run_migrations_online()
