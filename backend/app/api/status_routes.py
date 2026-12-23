"""Which kind of app this is and what it is connected to."""

from fastapi import APIRouter, Depends
from pydantic import BaseModel

from app.api.binance_routes import ConnectionStatus
from app.api.deps import CurrentDatabase, CurrentSettings, require_sign_in
from app.core.settings import AccountKind, Environment
from app.portfolio.connection import current_credential

public = APIRouter(prefix="/api")
private = APIRouter(prefix="/api", dependencies=[Depends(require_sign_in)])


class AppStatus(BaseModel):
    environment: Environment
    binance_account: AccountKind
    binance: ConnectionStatus


@public.get("/health")
def health() -> dict[str, str]:
    return {"status": "ok"}


@private.get("/status")
def status(settings: CurrentSettings, database: CurrentDatabase) -> AppStatus:
    with database.begin() as db:
        credential = current_credential(db, settings.binance_account)
        return AppStatus.model_validate(
            {
                "environment": settings.environment,
                "binance_account": settings.binance_account,
                "binance": credential.status if credential else "not connected",
            }
        )
