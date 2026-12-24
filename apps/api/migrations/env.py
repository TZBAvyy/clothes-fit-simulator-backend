from alembic import context

from fitapi.db import Base, make_engine
from fitapi.settings import get_settings

engine = make_engine(context.config.attributes.get("database_url") or get_settings().database_url)
with engine.connect() as connection:
    # Batch mode, because SQLite cannot alter most columns in place.
    context.configure(connection=connection, target_metadata=Base.metadata, render_as_batch=True)
    with context.begin_transaction():
        context.run_migrations()
