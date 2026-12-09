"""Log in with an OpenID Connect provider. TODO 5 (see the README, milestone 5).

The router (app/routers/oidc.py) is written. It calls `start_login` and `finish_login`, and turns a
`LoginFailed` into a redirect to /login?error=<reason>. Any other exception would be a 500.
"""

import httpx
from sqlalchemy.ext.asyncio import AsyncSession

from app.core.config import Settings
from app.models import User


class LoginFailed(Exception):
    """The login didn't work. `reason` goes into /login?error=<reason>."""

    def __init__(self, reason: str) -> None:
        super().__init__(reason)
        self.reason = reason


def safe_return_to(value: str | None) -> str:
    """`value` when it is a path on this site, else "/"."""
    raise NotImplementedError("TODO 5")


async def start_login(session: AsyncSession, settings: Settings, return_to: str) -> tuple[str, str]:
    """Stores a new OIDCFlow. Returns (the flow id for the cookie, the authorization URL)."""
    raise NotImplementedError("TODO 5")


async def finish_login(
    session: AsyncSession,
    settings: Settings,
    http: httpx.AsyncClient,
    flow_id: str | None,
    params: dict[str, str],
) -> tuple[User, str]:
    """The callback: `flow_id` is the cookie (None when there is none), `params` the query string.

    Returns (the user, the path to send them to). Raises LoginFailed("failed" | "cancelled" |
    "email_not_verified" | "account_exists") for every way the login can fail.
    """
    raise NotImplementedError("TODO 5")
