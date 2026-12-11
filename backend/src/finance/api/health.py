from typing import Literal

from fastapi import APIRouter
from pydantic import BaseModel

router = APIRouter(prefix="/api")


class Health(BaseModel):
    status: Literal["ok"]


@router.get("/health", operation_id="getHealth")
def get_health() -> Health:
    return Health(status="ok")


@router.get("/probe", operation_id="getProbe")
def get_probe() -> Health:
    return Health(status="ok")
