"""Milestone 5: the ID token is verified completely before anyone is signed in."""

import time

import pytest
from conftest import CLIENT_ID, assert_failed, fetch, oidc_login, refresh_cookie


def change(**updates):
    def apply(claims: dict) -> dict:
        claims = {**claims, **updates}
        return {k: v for k, v in claims.items() if v is not None}

    return apply


NOW = int(time.time())
BAD_CLAIMS = {
    "from another issuer": change(iss="https://evil.example"),
    "for another client": change(aud="someone-else"),
    "for several clients, azp another one": change(aud=[CLIENT_ID, "other"], azp="other"),
    "for several clients, no azp": change(aud=[CLIENT_ID, "other"]),
    "expired": change(iat=NOW - 7200, exp=NOW - 3600),
    "issued in the future": change(iat=NOW + 3600, exp=NOW + 7200),
    "without exp": change(exp=None),
    "without iat": change(iat=None),
    "without sub": change(sub=None),
    "with another login's nonce": change(nonce="n" * 43),
    "without nonce": change(nonce=None),
}
BAD_SIGNATURES = ["attacker-key", "unknown-kid", "none", "hs256-public-pem", "hs256-client-secret"]


@pytest.mark.parametrize("why", BAD_CLAIMS)
async def test_bad_claims_are_refused(client, provider, db_url, why: str) -> None:
    provider.id_token_claims = BAD_CLAIMS[why]
    r = await oidc_login(client, provider)
    assert_failed(r)
    assert refresh_cookie(client) is None
    assert await fetch(db_url, "SELECT id FROM users") == [], f"an ID token {why} made an account"


@pytest.mark.parametrize("how", BAD_SIGNATURES)
async def test_bad_signatures_are_refused(client, provider, db_url, how: str) -> None:
    provider.sign_with = how
    assert_failed(await oidc_login(client, provider))
    assert await fetch(db_url, "SELECT id FROM users") == [], f"a token signed {how!r} was accepted"


async def test_several_audiences_with_azp_this_client_is_accepted(client, provider) -> None:
    provider.id_token_claims = change(aud=[CLIENT_ID, "other"], azp=CLIENT_ID)
    r = await oidc_login(client, provider)
    assert r.status_code == 303 and r.headers["location"] == "/", r.headers.get("location")


async def test_a_new_signing_key_is_picked_up(client, provider) -> None:
    assert (await oidc_login(client, provider, sub="a")).headers["location"] == "/"
    provider.rotate_keys()
    r = await oidc_login(client, provider, sub="b", email="b@example.com")
    assert r.headers["location"] == "/", (
        "the provider signs with a new key (new kid): fetch its JWKS again when the kid is unknown"
    )
