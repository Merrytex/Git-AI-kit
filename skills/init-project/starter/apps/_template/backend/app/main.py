from contextlib import asynccontextmanager

from fastapi import FastAPI
from fastapi.exceptions import RequestValidationError
from fastapi.responses import JSONResponse
from starlette.exceptions import HTTPException

from app.api.v1.health import router
from app.core.database import cache, engine


@asynccontextmanager
async def lifespan(app):
    try:
        yield
    finally:
        await cache.aclose()
        await engine.dispose()


app = FastAPI(lifespan=lifespan, openapi_url=None)
app.include_router(router, prefix="/api/v1")


def failure(status, message, headers=None):
    return JSONResponse(
        {"code": status, "message": message, "data": None},
        status_code=status,
        headers=headers,
    )


@app.exception_handler(HTTPException)
async def http_error(request, exc):
    return failure(exc.status_code, exc.detail, exc.headers)


@app.exception_handler(RequestValidationError)
async def invalid_input(request, exc):
    return failure(422, "请求参数不正确")


@app.exception_handler(Exception)
async def server_error(request, exc):
    return failure(500, "服务器内部错误")
