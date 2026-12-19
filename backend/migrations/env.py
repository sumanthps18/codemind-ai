from alembic import context
from sqlalchemy import create_engine, pool

from app.config import postgres_url, settings
from app.models import Base

if context.is_offline_mode():
    # Emit SQL for a reviewed Neon transaction without opening a connection.
    context.configure(dialect_name="postgresql", target_metadata=Base.metadata, literal_binds=True)
    with context.begin_transaction():
        context.run_migrations()
else:
    url = settings.direct_database_url or settings.database_url
    if not url.startswith("sqlite"):
        url = postgres_url(url, direct=True)
    engine = create_engine(url, poolclass=pool.NullPool, hide_parameters=True)
    with engine.connect() as conn:
        context.configure(connection=conn, target_metadata=Base.metadata, compare_type=True)
        with context.begin_transaction():
            context.run_migrations()
