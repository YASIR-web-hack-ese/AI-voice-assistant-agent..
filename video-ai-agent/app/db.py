"""Layer 5b: PostgreSQL persistent models and tool execution audit logger."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any

from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncEngine, create_async_engine
from sqlalchemy.orm import sessionmaker
from sqlmodel import Field, SQLModel
from sqlmodel.ext.asyncio.session import AsyncSession


def _utc_now() -> datetime:
    return datetime.now(timezone.utc)


class UserProfile(SQLModel, table=True):
    __tablename__ = "user_profiles"

    user_id: str = Field(primary_key=True, max_length=120)
    display_name: str = Field(default="Guest User", max_length=120)
    email: str | None = Field(default=None, max_length=255)
    preferred_talker: str = Field(default="nuplex", max_length=32)
    created_at: datetime = Field(default_factory=_utc_now)


class ConversationTurn(SQLModel, table=True):
    __tablename__ = "conversation_turns"

    id: int | None = Field(default=None, primary_key=True)
    session_id: str = Field(index=True, max_length=120)
    role: str = Field(max_length=32)
    content: str
    created_at: datetime = Field(default_factory=_utc_now)


class ToolAuditLog(SQLModel, table=True):
    __tablename__ = "tool_audit_logs"

    id: int | None = Field(default=None, primary_key=True)
    session_id: str = Field(index=True, max_length=120)
    tool_name: str = Field(max_length=120)
    status: str = Field(max_length=40)
    latency_ms: float = Field(default=0.0)
    summary: str = Field(default="")
    created_at: datetime = Field(default_factory=_utc_now)


class Database:
    def __init__(self, database_url: str, *, engine: AsyncEngine | None = None) -> None:
        self._engine = engine or create_async_engine(database_url, pool_pre_ping=True)
        self._session_factory = sessionmaker(
            self._engine, class_=AsyncSession, expire_on_commit=False
        )

    async def init_models(self) -> None:
        async with self._engine.begin() as conn:
            await conn.run_sync(SQLModel.metadata.create_all)

    async def ping(self) -> bool:
        try:
            async with self._engine.connect() as conn:
                await conn.execute(text("SELECT 1"))
            return True
        except Exception:
            return False

    async def record_turn(self, session_id: str, role: str, content: str) -> None:
        async with self._session_factory() as session:
            session.add(ConversationTurn(session_id=session_id, role=role, content=content))
            await session.commit()

    async def record_tool_audit(
        self,
        *,
        session_id: str,
        tool_name: str,
        status: str,
        latency_ms: float,
        summary: str = "",
    ) -> dict[str, Any]:
        entry = ToolAuditLog(
            session_id=session_id,
            tool_name=tool_name,
            status=status,
            latency_ms=round(latency_ms, 2),
            summary=summary,
        )
        async with self._session_factory() as session:
            session.add(entry)
            await session.commit()
            await session.refresh(entry)
        return entry.model_dump()

    async def close(self) -> None:
        await self._engine.dispose()
