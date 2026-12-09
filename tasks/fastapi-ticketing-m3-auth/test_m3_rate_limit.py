"""Milestone 3: login is rate limited per (normalised email, client address).

Five attempts per minute (LOGIN_RATE_LIMIT, LOGIN_RATE_WINDOW_SECONDS); the sixth is 429.
"""

from conftest import PASSWORD, assert_problem, browser, login, signup

WRONG = "wrong password here"


async def _fail(client, email: str, times: int) -> None:
    for i in range(times):
        r = await login(client, email, WRONG)
        assert r.status_code == 401, f"attempt {i + 1} of {times}: {r.status_code} {r.text}"


async def test_the_sixth_attempt_is_429_even_with_the_right_password(api) -> None:
    async with browser(api) as c:
        await signup(c, "ana@example.com")
        await _fail(c, "ana@example.com", 5)
        r = await login(c, "ana@example.com", PASSWORD)
        assert_problem(r, 429)
        retry = r.headers.get("retry-after", "")
        assert retry.isdigit() and 1 <= int(retry) <= 60, (
            f"a 429 says when to try again: Retry-After in seconds, got {retry!r}"
        )


async def test_the_email_is_normalised_before_counting(api) -> None:
    async with browser(api) as c:
        await signup(c, "ana@example.com")
        for email in [
            "ana@example.com",
            "ANA@example.com",
            " ana@EXAMPLE.com ",
            "Ana@Example.Com",
            "ana@example.com",
        ]:
            r = await login(c, email, WRONG)
            assert r.status_code == 401, r.text
        assert_problem(await login(c, "ANA@EXAMPLE.COM", WRONG), 429)


def _forged(i: int) -> dict[str, str]:
    """Every header a client can use to claim another address, with a new address each time."""
    address = f"198.51.100.{i}"
    return {
        "X-Forwarded-For": address,
        "X-Real-IP": address,
        "X-Client-IP": address,
        "True-Client-IP": address,
        "CF-Connecting-IP": address,
        "X-Cluster-Client-IP": address,
        "Fastly-Client-IP": address,
        "Forwarded": f"for={address}",
    }


async def test_forged_address_headers_do_not_reset_the_count(api) -> None:
    async with browser(api) as c:
        await signup(c, "ana@example.com")
        for i in range(5):
            r = await c.post(
                "/auth/login",
                json={"email": "ana@example.com", "password": WRONG},
                headers=_forged(i),
            )
            assert r.status_code == 401, r.text
        r = await c.post(
            "/auth/login", json={"email": "ana@example.com", "password": WRONG}, headers=_forged(99)
        )
        assert_problem(r, 429)


async def test_the_limit_is_per_email_and_address(api) -> None:
    async with browser(api, "203.0.113.7") as attacker:
        await signup(attacker, "ana@example.com")
        await signup(attacker, "kim@example.com")
        await _fail(attacker, "ana@example.com", 5)
        assert_problem(await login(attacker, "ana@example.com", WRONG), 429)
        # The same address may still try another account...
        assert (await login(attacker, "kim@example.com", WRONG)).status_code == 401
    # ...and Ana, from her own address, can still log in: a limit per email alone would let anyone
    # lock her out.
    async with browser(api, "192.0.2.44") as ana:
        r = await login(ana, "ana@example.com", PASSWORD)
        assert r.status_code == 200, (
            f"the limit must be per (email, address), not per email only: {r.status_code} {r.text}"
        )
