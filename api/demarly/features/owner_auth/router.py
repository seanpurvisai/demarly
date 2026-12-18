"""Owner password endpoints and startup through API autodiscovery."""

from __future__ import annotations

import logging
from collections.abc import AsyncIterator
from contextlib import asynccontextmanager

from fastapi import APIRouter, FastAPI, Request, Response
from pydantic import BaseModel, Field, SecretStr
from starlette.concurrency import run_in_threadpool

from demarly.auth import ensure_local_owner
from demarly.config import Settings
from demarly.errors import NotFound
from demarly.password_auth import OwnerPasswordAuth, get_password_auth
from demarly.password_hash import MAX_PASSWORD_LENGTH, PasswordHash, hash_password

router = APIRouter(prefix="/auth", tags=["auth"])


class LoginBody(BaseModel):
    password: SecretStr = Field(min_length=1, max_length=MAX_PASSWORD_LENGTH)


async def _configured_hash(settings: Settings) -> PasswordHash:
    if settings.owner_password_hash is not None:
        return PasswordHash.parse(settings.owner_password_hash.get_secret_value())
    if settings.owner_password is not None:
        logging.getLogger(__name__).warning("Using plaintext OWNER_PASSWORD locally. Use OWNER_PASSWORD_HASH instead.")
        encoded = await run_in_threadpool(hash_password, settings.owner_password.get_secret_value())
        return PasswordHash.parse(encoded)
    raise ValueError("AUTH_MODE=password requires OWNER_PASSWORD_HASH or OWNER_PASSWORD.")


@asynccontextmanager
async def lifespan(app: FastAPI) -> AsyncIterator[None]:
    settings: Settings = app.state.settings
    if settings.auth_mode == "password":
        password = await _configured_hash(settings)
        owner = await ensure_local_owner(settings)
        app.state.owner_password_auth = OwnerPasswordAuth(owner, password, settings)
    yield


def _backend(request: Request) -> OwnerPasswordAuth:
    if request.app.state.settings.auth_mode != "password":
        raise NotFound("Password sign-in is disabled.")
    return get_password_auth(request)


@router.post("/login", status_code=204)
async def login(request: Request, body: LoginBody) -> Response:
    return await _backend(request).login(request, body.password.get_secret_value())


@router.post("/logout", status_code=204)
async def logout(request: Request) -> Response:
    return await _backend(request).logout(request)
