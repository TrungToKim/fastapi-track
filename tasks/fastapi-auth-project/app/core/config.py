"""Settings of the Tickets API. You don't need to change this file.

Values come from environment variables or a `.env` file in the repo folder. The tests pass their own
`Settings(...)` and point the OIDC endpoints at a fake provider.
"""

from functools import lru_cache

from pydantic import SecretStr
from pydantic_settings import BaseSettings, SettingsConfigDict


class Settings(BaseSettings):
    model_config = SettingsConfigDict(env_file=".env", extra="ignore")

    database_url: str = "postgresql+asyncpg://devtrail:devtrail@127.0.0.1:5434/devtrail"
    db_echo: bool = False

    # Our own tokens. 32+ random bytes:
    # `python -c "import secrets; print(secrets.token_urlsafe(32))"`.
    jwt_secret: SecretStr
    jwt_issuer: str = "https://tickets.example"
    jwt_audience: str = "tickets-api"
    access_token_minutes: int = 15
    refresh_token_days: int = 14

    # The OpenID Connect provider behind "Log in with ...". The endpoints are in the provider's
    # discovery document: <issuer>/.well-known/openid-configuration.
    oidc_provider: str = "example"  # the name stored in oauth_identities.provider
    oidc_issuer: str = "https://id.example.test"
    oidc_authorization_endpoint: str = "https://id.example.test/authorize"
    oidc_token_endpoint: str = "https://id.example.test/token"
    oidc_jwks_uri: str = "https://id.example.test/jwks"
    oidc_client_id: str = "tickets-local"
    oidc_client_secret: SecretStr = SecretStr("")
    # Registered at the provider, exactly. Never built from the request's Host header.
    oidc_redirect_uri: str = "http://localhost:8000/auth/oidc/callback"
    oidc_flow_minutes: int = 10


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # jwt_secret comes from the environment
