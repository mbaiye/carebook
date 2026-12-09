"""Alembic environment. Migrations are plain SQL: what runs is exactly what you read."""
import os

from alembic import context
from sqlalchemy import create_engine


def url():
    raw = context.config.attributes.get("url") or os.environ["DATABASE_URL"]
    return raw.replace("postgresql://", "postgresql+psycopg://", 1)


def run():
    connection = context.config.attributes.get("connection")
    if connection is not None:
        context.configure(connection=connection)
        with context.begin_transaction():
            context.run_migrations()
        return
    engine = create_engine(url())
    with engine.connect() as conn:
        context.configure(connection=conn)
        with context.begin_transaction():
            context.run_migrations()


run()
