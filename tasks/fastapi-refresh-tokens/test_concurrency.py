"""TODO 3: the database decides races. Two refreshes with one token can't both win."""

import asyncio

import asyncpg
from conftest import dsn, family_rows, login, refresh, sha256_hex, signup

ROUNDS = 3
AT_ONCE = 10


async def test_concurrent_refreshes_with_one_token_have_one_winner(client, db_url) -> None:
    await signup(client)
    for round_no in range(ROUNDS):
        token = (await login(client))["refresh_token"]
        results = await asyncio.gather(*(refresh(client, token) for _ in range(AT_ONCE)))
        codes = sorted(r.status_code for r in results)
        assert codes.count(200) == 1, (
            f"round {round_no + 1}: {AT_ONCE} refreshes with the same token at once gave {codes}. "
            "Exactly one may win: lock the row you are about to change (SELECT ... FOR UPDATE) or "
            "make the update conditional and check the row count."
        )
        assert codes.count(401) == AT_ONCE - 1, codes
        winner = next(r for r in results if r.status_code == 200).json()["refresh_token"]
        # The losers presented a token that was already used: that is a reuse.
        assert (await refresh(client, winner)).status_code == 401, (
            "the other requests reused a used token, so the family (with the winner's new token) "
            "must be revoked"
        )
        rows = await family_rows(db_url, token)
        assert len(rows) == 2, f"exactly one new token may be stored, found {len(rows) - 1}"


async def test_different_families_refresh_at_the_same_time(client) -> None:
    emails = [f"user{i}@example.com" for i in range(6)]
    for email in emails:
        await signup(client, email)
    tokens = [(await login(client, email))["refresh_token"] for email in emails]
    results = await asyncio.gather(*(refresh(client, t) for t in tokens))
    assert [r.status_code for r in results] == [200] * len(tokens), [r.text for r in results]


async def test_a_refresh_waits_for_a_locked_token_then_sees_the_reuse(client, db_url) -> None:
    """Another transaction holds the token's row lock and uses the token. The refresh must wait
    for it, then see used_at and revoke the family: SKIP LOCKED or NOWAIT skip the reuse check."""
    await signup(client)
    token = (await login(client))["refresh_token"]
    conn = await asyncpg.connect(dsn(db_url))
    pending = None
    try:
        tx = conn.transaction()
        await tx.start()
        await conn.execute(
            "SELECT id FROM refresh_tokens WHERE token_hash = $1 FOR UPDATE", sha256_hex(token)
        )
        pending = asyncio.create_task(refresh(client, token))
        await asyncio.sleep(0.5)
        assert not pending.done(), (
            "the refresh finished while another transaction held the token's row lock: it must "
            "wait for the lock (a plain FOR UPDATE), not skip the row or fail at once"
        )
        await conn.execute(
            "UPDATE refresh_tokens SET used_at = now() WHERE token_hash = $1", sha256_hex(token)
        )
        await tx.commit()
        r = await asyncio.wait_for(pending, 10)
    finally:
        if pending is not None and not pending.done():
            pending.cancel()
        await conn.close()
    assert r.status_code == 401, r.text
    rows = await family_rows(db_url, token)
    assert all(row["revoked_at"] is not None for row in rows), (
        "the token was used by the time the lock was released: that is a reuse, revoke the family"
    )
