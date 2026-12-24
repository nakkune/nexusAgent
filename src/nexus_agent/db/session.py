from __future__ import annotations

from collections.abc import AsyncIterator
from pathlib import Path

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, async_sessionmaker, create_async_engine

from nexus_agent.db.models import Base


def _ensure_sqlite_columns(sync_conn) -> None:
    """기존 SQLite DB에 신규 Codex 컬럼이 없으면 안전하게 ALTER TABLE로 추가한다."""
    if sync_conn.dialect.name != "sqlite":
        return
    rows = sync_conn.execute(text("PRAGMA table_info(conversations)")).fetchall()
    if not rows:
        return
    existing = {row[1] for row in rows}
    if "approval_mode" not in existing:
        sync_conn.execute(text("ALTER TABLE conversations ADD COLUMN approval_mode VARCHAR(30) DEFAULT 'suggest'"))
    if "workspace_path" not in existing:
        sync_conn.execute(text("ALTER TABLE conversations ADD COLUMN workspace_path VARCHAR(500)"))


def create_engine_and_sessionmaker(database_url: str) -> tuple[AsyncEngine, async_sessionmaker[AsyncSession]]:
    if database_url.startswith("sqlite"):
        db_part = database_url.split("///", 1)[-1]
        if db_part and db_part != ":memory:":
            Path(db_part).parent.mkdir(parents=True, exist_ok=True)

    engine = create_async_engine(database_url, echo=False, future=True)
    session_factory = async_sessionmaker(engine, expire_on_commit=False, class_=AsyncSession)
    return engine, session_factory


async def init_db(engine: AsyncEngine) -> None:
    async with engine.begin() as conn:
        await conn.run_sync(Base.metadata.create_all)
        await conn.run_sync(_ensure_sqlite_columns)


async def get_session_iter(
    session_factory: async_sessionmaker[AsyncSession],
) -> AsyncIterator[AsyncSession]:
    async with session_factory() as session:
        yield session
