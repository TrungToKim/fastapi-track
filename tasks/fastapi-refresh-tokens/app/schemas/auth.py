from typing import Annotated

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


class UserOut(BaseModel):
    id: int
    email: str


class RefreshIn(BaseModel):
    refresh_token: str = Field(min_length=1, max_length=200)


class TokenPair(BaseModel):
    access_token: str
    refresh_token: str
    token_type: str = "bearer"
    expires_in: int
