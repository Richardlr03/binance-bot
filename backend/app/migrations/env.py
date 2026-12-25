"""Alembic's entry point. `bot init-db` passes a connection; the alembic command makes its own."""

from alembic import context
from sqlalchemy import Connection

import app.engine.models
import app.portfolio.models  # noqa: F401 - both add their tables to the metadata below
from app.core.db import make_engine
from app.core.models import Base
from app.core.settings import load_settings
from app.core.stamp import refuse_other_environment


def migrate(connection: Connection) -> None:
    context.configure(connection=connection, target_metadata=Base.metadata)
    with context.begin_transaction():
        context.run_migrations()


given = context.config.attributes.get("connection")
if given is not None:
    migrate(given)
else:
    settings = load_settings()
    with make_engine(settings).begin() as own:
        refuse_other_environment(own, settings.environment)
        migrate(own)
