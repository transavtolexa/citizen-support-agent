from sqlalchemy.ext.asyncio import create_async_engine

from citizen_support.core.config import settings

engine = create_async_engine(
    settings.database_url,
    pool_size=8,
    max_overflow=6,
    pool_pre_ping=True,
    pool_timeout=5,
    hide_parameters=True,
    connect_args={"command_timeout": 30},
)
