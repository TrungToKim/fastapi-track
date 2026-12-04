"""The base of every request and response model: camelCase JSON, snake_case Python.

`alias_generator=to_camel` gives each field a camelCase alias (`starts_at` -> `startsAt`). Requests
are read by alias; FastAPI writes responses by alias too (response_model_by_alias is on by default).
"""

from pydantic import BaseModel, ConfigDict
from pydantic.alias_generators import to_camel


class CamelModel(BaseModel):
    model_config = ConfigDict(alias_generator=to_camel, populate_by_name=True, from_attributes=True)


class Page[T](CamelModel):
    """A page of a list: `{"items": [...], "nextCursor": "..." | null}`."""

    items: list[T]
    next_cursor: str | None
