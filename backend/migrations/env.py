import asyncio

from alembic import context
from sqlalchemy.engine import Connection

from citizen_support.database.db import engine


def migrate(conn: Connection) -> None:
    context.configure(connection=conn, transactional_ddl=True)
    with context.begin_transaction():
        context.run_migrations()


async def run() -> None:
    async with engine.begin() as conn:
        await conn.exec_driver_sql("SELECT pg_advisory_xact_lock(42150)")
        await conn.run_sync(migrate)
    await engine.dispose()


asyncio.run(run())
