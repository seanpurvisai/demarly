"""Bearer authentication shared by the two loopback servers."""

from secrets import compare_digest

from fastapi import HTTPException


def check_bearer(authorization: str | None, key: str) -> None:
    scheme, _, token = (authorization or "").partition(" ")
    if scheme.lower() != "bearer" or not token or not compare_digest(token.encode(), key.encode()):
        raise HTTPException(401, "Invalid bearer key", headers={"WWW-Authenticate": "Bearer"})
