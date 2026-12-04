"""Opaque cursors for keyset pagination.

A cursor holds the sort key of the last item of a page, for example `[starts_at, id]`. Clients
pass it back unchanged; the next page starts strictly after that key. It is base64url JSON, so it
is not a secret, only opaque: a cursor the server can't read is a 400.
"""

import base64
import binascii
import json
from typing import Any

from app.core.errors import AppError


class BadCursor(AppError):
    status = 400
    slug = "bad-cursor"
    title = "Invalid cursor"


def encode_cursor(key: list[Any]) -> str:
    raw = json.dumps(key, separators=(",", ":"), default=str).encode()
    return base64.urlsafe_b64encode(raw).rstrip(b"=").decode()


def decode_cursor(cursor: str, length: int) -> list[Any]:
    """The key in a cursor made by encode_cursor, with `length` parts. Raises BadCursor."""
    try:
        raw = base64.urlsafe_b64decode(cursor + "=" * (-len(cursor) % 4))
        key = json.loads(raw)
    except (ValueError, binascii.Error):
        raise BadCursor("The cursor is not valid") from None
    if not isinstance(key, list) or len(key) != length:
        raise BadCursor("The cursor is not valid")
    return key
