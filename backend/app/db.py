"""Async database engine/session with SQLite pragmas tuned for concurrent access."""
from __future__ import annotations

from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from .models import Base


def build_engine(db_path: str) -> AsyncEngine:
    engine = create_async_engine(
        f"sqlite+aiosqlite:///{db_path}",
        connect_args={"timeout": 30},
        pool_pre_ping=True,
    )

    @event.listens_for(engine.sync_engine, "connect")
    def _set_sqlite_pragma(dbapi_connection, _connection_record):  # noqa: ANN001
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA journal_mode=WAL")
        cursor.execute("PRAGMA synchronous=NORMAL")
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.execute("PRAGMA busy_timeout=10000")
        cursor.close()

    return engine


def build_sessionmaker(engine: AsyncEngine) -> async_sessionmaker[AsyncSession]:
    return async_sessionmaker(engine, expire_on_commit=False)


async def init_db(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        # Lightweight migrations for databases that were created by an older
        # version: SQLite cannot add a column with create_all().
        rows = await conn.execute(text("PRAGMA table_info(file_parts)"))
        columns = {row[1] for row in rows}
        if columns and "chat_id" not in columns:
            await conn.execute(
                text("ALTER TABLE file_parts ADD COLUMN chat_id BIGINT NOT NULL DEFAULT 0")
            )
        rows = await conn.execute(text("PRAGMA table_info(users)"))
        columns = {row[1] for row in rows}
        if columns and "telegram_chat_id" not in columns:
            await conn.execute(text("ALTER TABLE users ADD COLUMN telegram_chat_id BIGINT"))
