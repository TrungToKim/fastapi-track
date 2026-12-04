from datetime import datetime
from typing import Annotated, Literal

from pydantic import AfterValidator, AwareDatetime, BaseModel, ConfigDict, Field

Email = Annotated[
    str,
    Field(max_length=254, pattern=r"^\s*[^@\s]+@[^@\s]+\.[^@\s]+\s*$"),
    AfterValidator(lambda v: v.strip().lower()),
]


class SignupIn(BaseModel):
    email: Email
    password: str = Field(min_length=12, max_length=128)
    role: Literal["buyer", "organiser"] = "buyer"


class UserOut(BaseModel):
    id: int
    email: str
    role: str


class MeOut(UserOut):
    scopes: list[str]  # the scopes of the token used for this request


class TokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    scope: str  # the granted scopes, separated by spaces


class EventIn(BaseModel):
    title: str = Field(min_length=1, max_length=200)
    starts_at: AwareDatetime
    seats_total: int = Field(gt=0, le=100_000)


class EventOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    organiser_id: int
    title: str
    starts_at: datetime
    seats_total: int


class BookingIn(BaseModel):
    quantity: int = Field(gt=0, le=10)


class BookingOut(BaseModel):
    model_config = ConfigDict(from_attributes=True)

    id: int
    event_id: int
    quantity: int


class SalesOut(BaseModel):
    event_id: int
    bookings: int
    seats_sold: int
