"""Which scopes a login gets. TODO 1 is here."""


def grant_scopes(role: str, requested: list[str]) -> list[str]:
    """TODO 1: the scopes the new token gets, sorted.

    - nothing requested: every scope the role allows (ROLE_SCOPES in app/core/scopes.py)
    - else the requested scopes that the role allows; others (another role's, unknown names) are
      left out
    - nothing left: raise AppError("invalid_scope", ...) (status 400)
    """
    raise NotImplementedError("TODO 1")
