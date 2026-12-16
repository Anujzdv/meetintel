from contextlib import contextmanager
from pathlib import Path
from uuid import uuid4

from sqlalchemy import create_engine, event
from sqlalchemy.orm import DeclarativeBase, sessionmaker


def uid():
    return str(uuid4())


class Base(DeclarativeBase):
    pass


class Database:
    def __init__(self, url):
        sqlite = url.startswith("sqlite")
        if url.startswith("sqlite:///") and ":memory:" not in url:
            Path(url.removeprefix("sqlite:///")).parent.mkdir(parents=True, exist_ok=True)
        options = (
            {"connect_args": {"check_same_thread": False, "timeout": 30}}
            if sqlite
            else {"pool_pre_ping": True, "pool_size": 5, "max_overflow": 10}
        )
        self.engine = create_engine(url, **options)
        if sqlite:

            @event.listens_for(self.engine, "connect")
            def configure(connection, _):
                cursor = connection.cursor()
                cursor.execute("PRAGMA foreign_keys=ON")
                cursor.execute("PRAGMA busy_timeout=30000")
                cursor.execute("PRAGMA journal_mode=WAL")
                cursor.close()

        self.sessions = sessionmaker(self.engine, expire_on_commit=False)

    def create(self):
        from meetintel import models  # noqa: F401

        Base.metadata.create_all(self.engine)

    @contextmanager
    def session(self):
        with self.sessions.begin() as session:
            yield session
