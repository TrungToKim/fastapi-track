"""API key check for the business routes. You don't need to change this file."""

import secrets
from typing import Annotated

from fastapi import Header, HTTPException, Request


async def require_api_key(
    request: Request, x_api_key: Annotated[str | None, Header()] = None
) -> None:
    expected = request.app.state.settings.api_key.get_secret_value()
    if x_api_key is None or not secrets.compare_digest(x_api_key, expected):
        raise HTTPException(status_code=401, detail="Missing or wrong X-API-Key")
