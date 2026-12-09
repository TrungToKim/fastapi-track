"""Request and response bodies. You don't need to change this file."""

from typing import Annotated, Literal

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, StringConstraints

Email = Annotated[
    str, StringConstraints(strip_whitespace=True, to_lower=True, min_length=3, max_length=254)
]
Title = Annotated[str, StringConstraints(strip_whitespace=True, min_length=1, max_length=200)]


class SignupIn(BaseModel):
    email: Email
    password: str = Field(min_length=8, max_length=128)
    role: Literal["buyer", "organiser"]


class UserOut(BaseModel):
    id: int
    email: str
    role: str


class MeOut(UserOut):
    scopes: list[str]


class AccessTokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    scope: str


class EventIn(BaseModel):
    title: Title
    starts_at: AwareDatetime
    capacity: int = Field(gt=0, le=10_000)
    price_cents: int = Field(ge=0, le=10_000_000)


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organiser_id: int
    title: str
    starts_at: AwareDatetime
    capacity: int
    price_cents: int
    seats_left: int


class EventPage(BaseModel):
    items: list[EventOut]
    total: int
    limit: int
    offset: int


class BookingIn(BaseModel):
    quantity: int = Field(ge=1, le=10)


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: int
    user_id: int
    quantity: int
