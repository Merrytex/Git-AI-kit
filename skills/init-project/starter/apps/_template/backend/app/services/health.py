import asyncio
import logging

from app.repositories.health import postgres_ready, redis_ready


async def check_dependencies() -> bool:
    async def probe(name, check):
        try:
            if await asyncio.wait_for(check(), timeout=4):
                return True
            logging.warning("%s not ready", name)
        except Exception as exc:
            logging.warning("%s unavailable: %s", name, type(exc).__name__)
        return False

    return all(await asyncio.gather(
        probe("postgres", postgres_ready), probe("redis", redis_ready)
    ))
