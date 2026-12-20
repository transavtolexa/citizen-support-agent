"""Small adapters for bound SQL, leaving transaction lifetime with the caller."""

from typing import Any

from sqlalchemy import RowMapping, text
from sqlalchemy.ext.asyncio import AsyncConnection


async def run(db: AsyncConnection, sql: str, **args: Any) -> None:
    await db.execute(text(sql), args)


async def scalar(db: AsyncConnection, sql: str, **args: Any) -> Any:
    return (await db.execute(text(sql), args)).scalar()


async def one(db: AsyncConnection, sql: str, **args: Any) -> RowMapping | None:
    return (await db.execute(text(sql), args)).mappings().one_or_none()


async def rows(db: AsyncConnection, sql: str, **args: Any) -> list[RowMapping]:
    return list((await db.execute(text(sql), args)).mappings())
