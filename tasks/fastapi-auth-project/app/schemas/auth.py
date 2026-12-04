from typing import Annotated, Literal

from pydantic import AfterValidator, BaseModel, Field

# A light check (EmailStr would need the email-validator package). Stored trimmed and lowercased.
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
    scopes: list[str]  # what this request's token may do


class AccessTokenOut(BaseModel):
    access_token: str
    token_type: str = "bearer"
    expires_in: int
    scope: str  # the granted scopes, separated by spaces
