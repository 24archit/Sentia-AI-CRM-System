import asyncio

from alembic import context
from app import models  # noqa: F401
from app.config import get_settings
from app.db import Base, make_engine


def run(connection):
    context.configure(connection=connection, target_metadata=Base.metadata, render_as_batch=True,
                      compare_type=True)  # fmt: skip
    with context.begin_transaction():
        context.run_migrations()


async def online():
    engine = make_engine(get_settings().database_url)
    async with engine.connect() as connection:
        await connection.run_sync(run)
        await connection.commit()
    await engine.dispose()


asyncio.run(online())
