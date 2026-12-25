"""The connection to Binance and its sync. This program stores requests; the sync worker acts."""

from datetime import datetime
from decimal import Decimal
from typing import Literal

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, Field, SecretStr

from app.api.deps import (
    ConfirmCode,
    CurrentDatabase,
    CurrentSession,
    CurrentSettings,
    Now,
    require_sign_in,
)
from app.engine import state
from app.portfolio import connection
from app.portfolio.connection import ConnectionProblem
from app.portfolio.models import KeyStatus, KeyType, RunStatus, Trigger
from app.portfolio.report import sync_report

public = APIRouter(prefix="/api")
private = APIRouter(prefix="/api", dependencies=[Depends(require_sign_in)])

type ConnectionStatus = Literal["not connected"] | KeyStatus


class Account(BaseModel):
    connected_at: datetime
    disconnected_at: datetime | None
    account_type: str | None
    maker_fee: Decimal | None
    taker_fee: Decimal | None


class Connection(BaseModel):
    status: ConnectionStatus
    # Why the key was refused, or why it does not work right now.
    reason: str | None = None
    key_type: KeyType | None = None
    # The half that you give to Binance. It is not a secret.
    public_key: str | None = None
    api_key_last4: str | None = None
    restricted_to_address: bool | None = None
    checked_at: datetime | None = None
    # Also after disconnecting, because the history stays.
    account: Account | None = None


class PublicKey(BaseModel):
    public_key: str


class Keys(BaseModel):
    api_key: SecretStr = Field(max_length=300)
    # Only for the older kind of key. Without it, the key belongs to the pair that was made here.
    secret: SecretStr | None = Field(default=None, max_length=300)
    code: SecretStr = Field(max_length=20)


class Code(BaseModel):
    code: SecretStr = Field(max_length=20)


class Run(BaseModel):
    trigger: Trigger
    status: RunStatus
    requested_at: datetime
    started_at: datetime | None
    finished_at: datetime | None
    error: str | None


class StreamProgress(BaseModel):
    name: str
    title: str
    note: str | None
    status: RunStatus
    steps_done: int
    steps_total: int | None
    records: int
    read_at: datetime | None
    error: str | None


class Listening(BaseModel):
    """Whether Binance tells the app at once when something in your account changes."""

    since: datetime
    # Why it does not. Then the app compares your balances every few seconds instead.
    problem: str | None


class Sync(BaseModel):
    program_is_running: bool
    listening: Listening | None
    run: Run | None
    next_at: datetime | None
    streams: list[StreamProgress]


@private.get("/binance")
def current_connection(settings: CurrentSettings, database: CurrentDatabase) -> Connection:
    with database.begin() as db:
        credential = connection.current_credential(db, settings.binance_account)
        account = connection.current_account(db, settings.binance_account)
        shown = (
            Account(
                connected_at=account.connected_at,
                disconnected_at=account.disconnected_at,
                account_type=account.account_type,
                maker_fee=account.maker_fee,
                taker_fee=account.taker_fee,
            )
            if account
            else None
        )
        if credential is None:
            return Connection(status="not connected", account=shown)
        permissions = credential.permissions or {}
        restricted = permissions.get("ipRestrict")
        return Connection.model_validate(
            {
                "status": credential.status,
                "reason": credential.status_reason,
                "key_type": credential.key_type,
                "public_key": credential.public_key if credential.status == "preparing" else None,
                "api_key_last4": credential.api_key_last4,
                "restricted_to_address": restricted if isinstance(restricted, bool) else None,
                "checked_at": credential.checked_at,
                "account": shown,
            }
        )


@private.post("/binance/key-pair")
def make_key_pair(
    signed_in: CurrentSession, settings: CurrentSettings, database: CurrentDatabase, now: Now
) -> PublicKey:
    try:
        with database.begin() as db:
            public_key = connection.new_key_pair(db, settings, now, actor=signed_in.username)
    except ConnectionProblem as problem:
        raise HTTPException(409, str(problem)) from None
    return PublicKey(public_key=public_key)


@private.post("/binance/connect", status_code=202)
def connect(
    keys: Keys,
    signed_in: CurrentSession,
    settings: CurrentSettings,
    database: CurrentDatabase,
    now: Now,
    confirm: ConfirmCode,
) -> None:
    """Stores the key sealed. The sync worker then checks it, which takes a few seconds."""
    try:
        # First, so that a copying mistake does not use up a code.
        entered = connection.check_format(keys.api_key, keys.secret)
        confirm(keys.code.get_secret_value())
        with database.begin() as db:
            connection.store_key(db, settings, now, *entered, actor=signed_in.username)
    except ConnectionProblem as problem:
        raise HTTPException(409, str(problem)) from None


@private.post("/binance/disconnect", status_code=204)
def disconnect(
    body: Code,
    signed_in: CurrentSession,
    settings: CurrentSettings,
    database: CurrentDatabase,
    now: Now,
    confirm: ConfirmCode,
) -> None:
    confirm(body.code.get_secret_value())
    with database.begin() as db:
        state.stop(db, now, signed_in.username, "You disconnected Binance.")
        connection.disconnect(db, settings.binance_account, now, actor=signed_in.username)


@private.get("/sync")
def current_sync(settings: CurrentSettings, database: CurrentDatabase, now: Now) -> Sync:
    with database.begin() as db:
        report = sync_report(db, settings.binance_account, now, settings.sync_every)
        run, listener = report.run, report.listener
        return Sync(
            program_is_running=report.program_is_running,
            listening=Listening(since=listener.started_at, problem=listener.problem)
            if listener
            else None,
            run=Run.model_validate(run, from_attributes=True) if run else None,
            next_at=report.next_at,
            streams=[
                StreamProgress.model_validate(
                    {
                        "name": item.stream.name,
                        "title": item.stream.title,
                        "note": item.stream.note,
                        "status": item.status,
                        "steps_done": item.steps_done,
                        "steps_total": item.steps_total,
                        "records": item.records,
                        "read_at": item.read_at,
                        "error": item.error,
                    }
                )
                for item in report.progress
            ],
        )


@private.post("/sync", status_code=202)
def sync_now(settings: CurrentSettings, database: CurrentDatabase, now: Now) -> None:
    """Does nothing when a sync is already waiting or running."""
    with database.begin() as db:
        credential = connection.current_credential(db, settings.binance_account)
        if credential is None or credential.account_id is None:
            raise HTTPException(409, "Binance is not connected.")
        connection.request_sync(db, now, credential.account_id, "manual")
