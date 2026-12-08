"""Alembic runs this to apply migrations to the app's database (see __init__.py)."""
from alembic import context

from app import models  # noqa: F401  (puts every table on Base.metadata)
from app.database import Base, engine


def run(connection):
    context.configure(
        connection=connection,
        target_metadata=Base.metadata,
        # SQLite can't change or drop columns in place: "batch" mode copies
        # the table instead, so migrations can do it anyway.
        render_as_batch=True,
    )
    with context.begin_transaction():
        context.run_migrations()


# The app passes its own connection (upgrade_database); the alembic
# command line doesn't, so connect to the app's database here.
connection = context.config.attributes.get("connection")
if connection is not None:
    run(connection)
else:
    with engine.connect() as connection:
        run(connection)
