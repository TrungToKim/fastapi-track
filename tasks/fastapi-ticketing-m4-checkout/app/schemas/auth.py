import re
import uuid
from typing import Literal

from pydantic import Field, field_validator

from app.schemas.base import CamelModel

EMAIL_PATTERN = r"^[^@\s]+@[^@\s]+\.[^@\s]+$"


def normalise_email(value: str) -> str:
    return value.strip().lower()


class SignupIn(CamelModel):
    email: str = Field(max_length=254)
    # 15+ characters, as NIST SP 800-63B asks of single-factor passwords; no other rules.
    password: str = Field(min_length=15, max_length=256)
    # A simplification for the course: a real app grants the organiser role after a check.
    role: Literal["buyer", "organiser"] = "buyer"

    @field_validator("email")
    @classmethod
    def _email(cls, value: str) -> str:
        value = normalise_email(value)
        if not re.fullmatch(EMAIL_PATTERN, value):
            raise ValueError("not an email address")
        return value


class LoginIn(CamelModel):
    email: str = Field(max_length=254)
    password: str = Field(max_length=256)


class UserOut(CamelModel):
    id: uuid.UUID
    email: str
    role: str
    email_verified: bool


class MeOut(UserOut):
    providers: list[str]


class TokenOut(CamelModel):
    access_token: str
    token_type: Literal["Bearer"] = "Bearer"
    expires_in: int
