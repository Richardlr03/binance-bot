"""Which kind of app this is and what it is connected to."""

from typing import Literal

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.deps import CurrentSettings, require_sign_in
from app.core.settings import Environment

public = APIRouter(prefix="/api")
private = APIRouter(prefix="/api", dependencies=[Depends(require_sign_in)])


class AppStatus(BaseModel):
    environment: Environment
    # Connecting to Binance arrives in Phase 2, which adds the other states.
    binance: Literal["not connected"]


@public.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@private.get("/status")
def status(settings: CurrentSettings) -> AppStatus:
    return AppStatus(environment=settings.environment, binance="not connected")
