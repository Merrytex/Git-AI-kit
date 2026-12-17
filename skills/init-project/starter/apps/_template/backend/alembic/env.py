import asyncio
import os

from alembic import context

from app.core.database import engine
from app.models import Base


def migrate(connection):
    expected = "app_" + os.environ["PROJECT_NAME"].replace("-", "_")
    with connection.begin():
        db, schema = connection.exec_driver_sql(
            "SELECT current_database(), current_schema()"
        ).one()
        if (db, schema) != (expected, expected):
            raise RuntimeError("项目数据库或 schema 不匹配，已停止迁移")
        context.configure(connection=connection, target_metadata=Base.metadata)
        context.run_migrations()


async def run():
    try:
        async with engine.connect() as connection:
            await connection.run_sync(migrate)
    finally:
        await engine.dispose()


asyncio.run(run())
