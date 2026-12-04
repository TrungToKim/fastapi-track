"""TODO 3 and 4: a reused token revokes its family; logout revokes the family."""

from conftest import error_code, family_rows, fetch, login, refresh, signup


async def rotate_twice(client) -> tuple[str, str, str]:
    t1 = (await login(client))["refresh_token"]
    t2 = (await refresh(client, t1)).json()["refresh_token"]
    t3 = (await refresh(client, t2)).json()["refresh_token"]
    return t1, t2, t3


async def test_an_old_token_used_again_is_refused(client) -> None:
    await signup(client)
    t1, _, _ = await rotate_twice(client)
    r = await refresh(client, t1)
    assert r.status_code == 401 and error_code(r) == "invalid_refresh_token", (
        f"a token that was already exchanged must never work again: {r.status_code} {r.text}"
    )


async def test_reuse_revokes_the_whole_family(client, db_url) -> None:
    await signup(client)
    t1, _, t3 = await rotate_twice(client)
    assert (await refresh(client, t1)).status_code == 401  # the thief (or the owner) replays t1
    r = await refresh(client, t3)
    assert r.status_code == 401, (
        "after a reuse, the newest token of the family must stop working too: we can't tell who "
        f"the thief is (got {r.status_code})"
    )
    rows = await family_rows(db_url, t1)
    assert all(row["revoked_at"] is not None for row in rows), (
        "every token of the family must have revoked_at set (and it must be committed: raising "
        "inside `async with session.begin()` rolls the revocation back)"
    )


async def test_reuse_of_the_previous_token_also_counts(client, db_url) -> None:
    await signup(client)
    _, t2, t3 = await rotate_twice(client)
    assert (await refresh(client, t2)).status_code == 401
    assert (await refresh(client, t3)).status_code == 401


async def test_reuse_leaves_other_devices_alone(client) -> None:
    await signup(client)
    phone = (await login(client))["refresh_token"]
    t1, _, _ = await rotate_twice(client)
    await refresh(client, t1)  # reuse in the laptop's family
    r = await refresh(client, phone)
    assert r.status_code == 200, "another login's family must keep working"


async def test_logout_revokes_the_family(client, db_url) -> None:
    await signup(client)
    t1, _, t3 = await rotate_twice(client)
    r = await client.post("/auth/logout", json={"refresh_token": t3})
    assert r.status_code == 204, r.text
    r = await refresh(client, t3)
    assert r.status_code == 401 and error_code(r) == "invalid_refresh_token", r.text
    rows = await family_rows(db_url, t1)
    assert all(row["revoked_at"] is not None for row in rows), "logout must revoke the whole family"


async def test_logout_keeps_other_devices_logged_in(client) -> None:
    await signup(client)
    phone = (await login(client))["refresh_token"]
    laptop = (await login(client))["refresh_token"]
    assert (await client.post("/auth/logout", json={"refresh_token": laptop})).status_code == 204
    assert (await refresh(client, phone)).status_code == 200


async def test_logout_with_an_unknown_token_is_204_and_changes_nothing(client, db_url) -> None:
    await signup(client)
    token = (await login(client))["refresh_token"]
    r = await client.post("/auth/logout", json={"refresh_token": "y" * 43})
    assert r.status_code == 204, r.text
    assert await fetch(db_url, "SELECT id FROM refresh_tokens WHERE revoked_at IS NOT NULL") == []
    assert (await refresh(client, token)).status_code == 200


async def test_a_revoked_token_does_not_start_a_new_revocation(client, db_url) -> None:
    await signup(client)
    token = (await login(client))["refresh_token"]
    await client.post("/auth/logout", json={"refresh_token": token})
    [before] = await fetch(db_url, "SELECT revoked_at FROM refresh_tokens")
    assert (await refresh(client, token)).status_code == 401
    assert (await refresh(client, token)).status_code == 401
    [after] = await fetch(db_url, "SELECT revoked_at FROM refresh_tokens")
    assert after["revoked_at"] == before["revoked_at"]
    assert len(await fetch(db_url, "SELECT id FROM refresh_tokens")) == 1
