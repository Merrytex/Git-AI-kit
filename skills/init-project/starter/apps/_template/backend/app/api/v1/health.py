import os
from typing import Literal

from fastapi import APIRouter, HTTPException
from pydantic import BaseModel

from app.services.health import check_dependencies

router = APIRouter()


class Health(BaseModel):
    project: str
    postgres: Literal["ok"] = "ok"
    redis: Literal["ok"] = "ok"


class HealthResponse(BaseModel):
    code: Literal[0] = 0
    message: Literal["success"] = "success"
    data: Health


@router.get("/health")
async def health() -> HealthResponse:
    if not await check_dependencies():
        raise HTTPException(status_code=503, detail="依赖服务未就绪")
    return HealthResponse(data=Health(project=os.environ["PROJECT_NAME"]))
