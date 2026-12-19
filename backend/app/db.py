from sqlalchemy import create_engine, event
from sqlalchemy.orm import sessionmaker

from app.config import settings

sqlite = settings.database_url.startswith("sqlite")
engine = create_engine(
    settings.database_url,
    pool_pre_ping=True,
    hide_parameters=True,
    connect_args={"check_same_thread": False, "timeout": 30}
    if sqlite
    else {"prepare_threshold": None, "connect_timeout": 15},
    **(
        {}
        if sqlite
        else {"pool_size": 3, "max_overflow": 2, "pool_recycle": 240, "pool_use_lifo": True}
    ),
)
if sqlite:

    @event.listens_for(engine, "connect")
    def pragmas(connection, _):
        connection.execute("PRAGMA foreign_keys=ON")
        connection.execute("PRAGMA journal_mode=WAL")


SessionLocal = sessionmaker(bind=engine, expire_on_commit=False)


def get_db():
    with SessionLocal() as db:
        yield db
