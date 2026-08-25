"""Create SQLAlchemy engines and short-lived sessions for v2 staging."""

from __future__ import annotations

from contextlib import contextmanager
from typing import Iterator

from sqlalchemy import create_engine, event
from sqlalchemy.orm import Session, sessionmaker

from app.pipeline_v2.orm import Base


class PipelineDatabase:
    """Own the staging engine while keeping transactions explicit in services."""

    def __init__(self, database_url: str) -> None:
        """Configure SQLite for local concurrency or another SQLAlchemy URL."""

        connect_args = {"check_same_thread": False, "timeout": 30} if database_url.startswith("sqlite") else {}
        self.engine = create_engine(database_url, future=True, connect_args=connect_args)
        if database_url.startswith("sqlite"):
            event.listen(self.engine, "connect", self._configure_sqlite)
        self.session_factory = sessionmaker(self.engine, expire_on_commit=False)

    @staticmethod
    def _configure_sqlite(dbapi_connection: object, _connection_record: object) -> None:
        """Enable foreign keys and WAL mode for the local worker/API process pair."""

        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.close()

    def initialise(self) -> None:
        """Create missing tables for local development; Alembic remains the deployment path."""

        Base.metadata.create_all(self.engine)

    @contextmanager
    def session(self) -> Iterator[Session]:
        """Commit a unit of work or roll it back on failure."""

        session = self.session_factory()
        try:
            yield session
            session.commit()
        except Exception:
            session.rollback()
            raise
        finally:
            session.close()

    def close(self) -> None:
        """Dispose pooled staging connections."""

        self.engine.dispose()
