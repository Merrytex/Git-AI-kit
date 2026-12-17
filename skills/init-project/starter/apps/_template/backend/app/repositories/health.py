from sqlalchemy import text

from app.core.database import Session, cache


async def postgres_ready() -> bool:
    async with Session() as session:
        # A reachable but unmigrated database must not pass readiness.
        return bool(await session.scalar(text(
            "SELECT EXISTS (SELECT 1 FROM alembic_version) "
            "AND current_schema() = current_database()"
        )))


async def redis_ready() -> bool:
    return await cache.ping()
