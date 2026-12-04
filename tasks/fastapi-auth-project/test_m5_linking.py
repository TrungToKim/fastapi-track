"""Milestone 5: accounts are linked by a verified email only, never by an unverified one."""

import logging

from conftest import (
    CLIENT_SECRET,
    PASSWORD,
    assert_failed,
    bearer,
    database_text,
    fetch,
    oidc_login,
    password_login,
    refresh,
    refresh_cookie,
    signup,
)


async def test_a_verified_email_links_to_a_verified_account(client, provider, db_url) -> None:
    uid = await signup(client, "kim@example.com", "organiser")
    await fetch(db_url, "UPDATE users SET email_verified = true")  # kim verified her email earlier
    client.cookies.clear()
    r = await oidc_login(client, provider, sub="prov-42", email="Kim@Example.com")
    assert r.status_code == 303 and r.headers["location"] == "/", r.headers.get("location")
    me = await client.get(
        "/users/me", headers=bearer((await refresh(client)).json()["access_token"])
    )
    assert me.json()["id"] == uid and me.json()["role"] == "organiser", me.text
    [ident] = await fetch(db_url, "SELECT user_id, subject FROM oauth_identities")
    assert ident["user_id"] == uid and ident["subject"] == "prov-42"
    assert (await password_login(client, "kim@example.com")).status_code == 200, (
        "linking keeps the password"
    )


async def test_an_unverified_account_is_not_linked(client, provider, db_url) -> None:
    # Someone signed up with kim's address and never proved they own it (maybe an attacker).
    await signup(client, "kim@example.com")
    client.cookies.clear()
    r = await oidc_login(client, provider, sub="prov-42", email="kim@example.com")
    assert_failed(r, "account_exists")
    assert refresh_cookie(client) is None
    assert await fetch(db_url, "SELECT id FROM oauth_identities") == []
    assert len(await fetch(db_url, "SELECT id FROM users")) == 1


async def test_an_unverified_provider_email_links_nothing(client, provider, db_url) -> None:
    await signup(client, "kim@example.com")
    await fetch(db_url, "UPDATE users SET email_verified = true")
    client.cookies.clear()
    # False, missing, and the string "true" (only the JSON boolean true counts).
    for verified in (False, None, "true"):
        r = await oidc_login(client, provider, sub="prov-42", email_verified=verified)  # type: ignore[arg-type]
        assert_failed(r, "email_not_verified")
    assert await fetch(db_url, "SELECT id FROM oauth_identities") == []


async def test_a_new_person_without_a_verified_email_gets_no_account(
    client, provider, db_url
) -> None:
    assert_failed(await oidc_login(client, provider, email_verified=False), "email_not_verified")
    assert_failed(await oidc_login(client, provider, email=None), "email_not_verified")
    assert await fetch(db_url, "SELECT id FROM users") == []


async def test_a_linked_identity_signs_in_even_if_the_email_is_no_longer_verified(
    client, provider
) -> None:
    await oidc_login(client, provider, sub="prov-9")
    r = await oidc_login(client, provider, sub="prov-9", email_verified=False)
    assert r.headers["location"] == "/", "a returning person is found by sub alone"


async def test_no_secret_is_stored_logged_or_sent(client, provider, db_url, caplog) -> None:
    caplog.set_level(logging.DEBUG)
    r = await oidc_login(client, provider, return_to="/x")
    assert r.status_code == 303
    secrets_seen = [
        *provider.issued,  # the provider's access token and ID token
        provider.token_requests[0]["form"]["code"],
        provider.token_requests[0]["form"]["code_verifier"],
        CLIENT_SECRET,
        refresh_cookie(client) or "missing",
        PASSWORD,
    ]
    stored = await database_text(db_url)
    # Your app's log lines and its HTTP client's; not the test browser's requests (httpx logs the
    # URLs it calls, and the callback URL holds the code) or SQLAlchemy's echo.
    logs = "\n".join(
        rec.getMessage()
        for rec in caplog.records
        if not rec.name.startswith("sqlalchemy")
        and not (rec.name.startswith("httpx") and "tickets.test" in rec.getMessage())
    )
    body = r.text + str(dict(r.headers)).replace(refresh_cookie(client) or "-", "")
    for value in secrets_seen:
        assert value not in stored, f"{value[:12]}... is stored in the database"
        assert value not in logs, f"{value[:12]}... is in the logs"
    for value in secrets_seen[:-2]:
        assert value not in body, f"{value[:12]}... was sent to the browser"
