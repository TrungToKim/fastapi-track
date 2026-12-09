"""Example tests that use your fixtures. They run with `uv run task fastapi-test-db-fixtures`, next
to the grader. You can add your own; the grader runs its probes with your conftest.py only."""

from sqlalchemy import select

from app.core.security import create_access_token, hash_password
from app.models import User


async def test_signup_then_the_row_is_there(client, db_session) -> None:
    r = await client.post(
        "/auth/signup",
        json={"email": "ada@example.com", "password": "long-enough", "role": "buyer"},
    )
    assert r.status_code == 201, r.text
    user = await db_session.scalar(select(User).where(User.email == "ada@example.com"))
    assert user is not None and user.role == "buyer"


async def test_the_same_email_again_starts_from_an_empty_table(client) -> None:
    r = await client.post(
        "/auth/signup",
        json={"email": "ada@example.com", "password": "long-enough", "role": "buyer"},
    )
    assert r.status_code == 201, "the user from the previous test is still there"


async def test_a_user_from_the_session_can_create_an_event(client, db_session, app) -> None:
    user = User(email="olu@example.com", password_hash=hash_password("x" * 12), role="organiser")
    db_session.add(user)
    await db_session.flush()
    token = create_access_token(app.state.settings, user.id, ["events:write"])
    r = await client.post(
        "/events",
        json={
            "title": "Jazz",
            "starts_at": "2030-01-01T20:00:00Z",
            "capacity": 5,
            "price_cents": 0,
        },
        headers={"Authorization": f"Bearer {token}"},
    )
    assert r.status_code == 201, r.text
    assert r.json()["organiser_id"] == user.id
