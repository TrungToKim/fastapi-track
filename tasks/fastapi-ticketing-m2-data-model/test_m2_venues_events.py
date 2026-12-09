"""Milestone 2: venues and events, camelCase JSON, ownership and draft visibility."""

from conftest import (
    PROBLEM_BASE,
    access_token,
    assert_problem,
    bearer,
    buyer,
    create_user,
    days_ahead,
    fetch,
    make_event,
    make_venue,
    organiser,
)


async def test_an_organiser_creates_and_reads_a_venue(client, db_url: str) -> None:
    olu_id = await create_user(db_url, "olu@example.com", "organiser")
    olu = bearer(access_token(olu_id))
    r = await client.post("/venues", json={"name": "Blue Hall", "city": "Pune"}, headers=olu)
    assert r.status_code == 201, r.text
    venue = r.json()
    assert venue == {"id": venue["id"], "organiserId": olu_id, "name": "Blue Hall", "city": "Pune"}
    assert isinstance(venue["id"], str), "ids are strings"
    r = await client.get(f"/venues/{venue['id']}")
    assert r.status_code == 200 and r.json() == venue, r.text


async def test_venue_errors(client, db_url: str) -> None:
    olu = await organiser(db_url)
    body = assert_problem(
        await client.post("/venues", json={"name": " ", "city": "Pune"}, headers=olu), 400
    )
    assert body.get("errors"), body
    r = await client.post("/venues", json={"name": "Hall", "city": "Pune"})
    assert_problem(r, 401)
    assert r.headers.get("www-authenticate", "").startswith("Bearer"), r.headers
    r = await client.post(
        "/venues", json={"name": "Hall", "city": "Pune"}, headers=await buyer(db_url)
    )
    assert_problem(r, 403)
    gone = await make_venue(client, olu)
    await fetch(db_url, "DELETE FROM venues WHERE id::text = $1", gone["id"])
    body = assert_problem(await client.get(f"/venues/{gone['id']}"), 404)
    assert body["type"] == PROBLEM_BASE + "not-found", body
    for malformed in ["not-an-id", "1", "x" * 40]:
        body = assert_problem(await client.get(f"/venues/{malformed}"), 404)
        assert body["type"] == PROBLEM_BASE + "not-found", (
            f"ids are opaque: a malformed one is an id that doesn't exist (404), got {body}"
        )
    assert (await fetch(db_url, "SELECT count(*) AS n FROM venues"))[0]["n"] == 0


async def test_an_organiser_creates_a_draft_event(client, db_url: str) -> None:
    olu = await organiser(db_url)
    venue = await make_venue(client, olu)
    starts = days_ahead(40)
    r = await client.post(
        "/events",
        json={"venueId": venue["id"], "title": "Rock Night", "startsAt": starts},
        headers=olu,
    )
    assert r.status_code == 201, r.text
    event = r.json()
    assert "starts_at" not in event and "venue_id" not in event, (
        f"JSON field names are camelCase: use an alias generator (to_camel). Got {sorted(event)}"
    )
    assert event["status"] == "draft" and event["title"] == "Rock Night", event
    assert event["startsAt"].replace("+00:00", "Z")[:19] == starts[:19], event
    assert event["venue"] == {"id": venue["id"], "name": "Blue Hall", "city": "Pune"}, event
    assert isinstance(event["id"], str)


async def test_event_input_is_validated(client, db_url: str) -> None:
    olu = await organiser(db_url)
    venue = await make_venue(client, olu)
    bad = [
        {"venueId": venue["id"], "title": "Gig", "startsAt": "2030-01-01T20:00:00"},  # no zone
        {"venueId": venue["id"], "title": "", "startsAt": days_ahead(3)},
        {"venueId": venue["id"], "startsAt": days_ahead(3)},
    ]
    for body in bad:
        assert_problem(await client.post("/events", json=body, headers=olu), 400)
    assert (await fetch(db_url, "SELECT count(*) AS n FROM events"))[0]["n"] == 0


async def test_events_only_go_on_your_own_venues(client, db_url: str) -> None:
    olu = await organiser(db_url, "olu@example.com")
    kim = await organiser(db_url, "kim@example.com")
    venue = await make_venue(client, olu)
    gone = await make_venue(client, olu)
    await fetch(db_url, "DELETE FROM venues WHERE id::text = $1", gone["id"])
    for venue_id in [venue["id"], gone["id"]]:
        r = await client.post(
            "/events",
            json={"venueId": venue_id, "title": "Gig", "startsAt": days_ahead(3)},
            headers=kim,
        )
        assert_problem(r, 404)
    assert (await fetch(db_url, "SELECT count(*) AS n FROM events"))[0]["n"] == 0


async def test_a_draft_is_visible_only_to_its_organiser(client, db_url: str) -> None:
    olu = await organiser(db_url, "olu@example.com")
    kim = await organiser(db_url, "kim@example.com")
    bea = await buyer(db_url)
    draft = await make_event(client, olu)
    r = await client.get(f"/events/{draft['id']}", headers=olu)
    assert r.status_code == 200 and r.json()["status"] == "draft", r.text
    for headers in [{}, kim, bea]:
        assert_problem(await client.get(f"/events/{draft['id']}", headers=headers), 404)
    r = await client.post(f"/events/{draft['id']}/publish", headers=olu)
    assert r.status_code == 200 and r.json()["status"] == "published", r.text
    for headers in [{}, kim, bea, olu]:
        r = await client.get(f"/events/{draft['id']}", headers=headers)
        assert r.status_code == 200 and r.json()["status"] == "published", r.text


async def test_only_the_organiser_changes_a_draft(client, db_url: str) -> None:
    olu = await organiser(db_url, "olu@example.com")
    kim = await organiser(db_url, "kim@example.com")
    draft = await make_event(client, olu, title="Old title")
    url = f"/events/{draft['id']}"
    assert_problem(await client.patch(url, json={"title": "Hijacked"}, headers=kim), 404)
    assert_problem(await client.patch(url, json={"title": None}, headers=olu), 400)
    other_venue = await make_venue(client, olu)
    body = assert_problem(
        await client.patch(url, json={"venueId": other_venue["id"]}, headers=olu), 400
    )
    assert body["type"] == PROBLEM_BASE + "validation", body
    [row] = await fetch(
        db_url, "SELECT venue_id::text AS v FROM events WHERE id::text = $1", draft["id"]
    )
    assert row["v"] == draft["venue"]["id"], "PATCH accepts title and startsAt only"
    new_start = days_ahead(50)
    r = await client.patch(url, json={"title": "New title", "startsAt": new_start}, headers=olu)
    assert r.status_code == 200, r.text
    assert r.json()["title"] == "New title", r.text
    [row] = await fetch(db_url, "SELECT title FROM events WHERE id::text = $1", draft["id"])
    assert row["title"] == "New title"
    r = await client.patch(url, json={"startsAt": days_ahead(51)}, headers=olu)
    assert r.status_code == 200 and r.json()["title"] == "New title", (
        "unsent fields stay as they are"
    )
    await client.post(f"{url}/publish", headers=olu)
    assert_problem(await client.patch(url, json={"title": "Too late"}, headers=olu), 409)


async def test_publish_needs_a_future_start(client, db_url: str) -> None:
    olu = await organiser(db_url, "olu@example.com")
    kim = await organiser(db_url, "kim@example.com")
    past = await make_event(client, olu, starts_at=days_ahead(-1))
    assert_problem(await client.post(f"/events/{past['id']}/publish", headers=olu), 422)
    event = await make_event(client, olu)
    url = f"/events/{event['id']}"
    assert_problem(await client.post(f"{url}/publish", headers=kim), 404)
    assert (await client.post(f"{url}/publish", headers=olu)).status_code == 200
    assert_problem(await client.post(f"{url}/publish", headers=olu), 409)


async def test_cancel(client, db_url: str) -> None:
    olu = await organiser(db_url, "olu@example.com")
    kim = await organiser(db_url, "kim@example.com")
    event = await make_event(client, olu, publish=True)
    url = f"/events/{event['id']}"
    assert_problem(await client.post(f"{url}/cancel", headers=kim), 404)
    r = await client.post(f"{url}/cancel", headers=olu)
    assert r.status_code == 200 and r.json()["status"] == "cancelled", r.text
    assert_problem(await client.post(f"{url}/cancel", headers=olu), 409)
    r = await client.get(url)
    assert r.status_code == 200 and r.json()["status"] == "cancelled", r.text
    [row] = await fetch(db_url, "SELECT status FROM events WHERE id::text = $1", event["id"])
    assert row["status"] == "cancelled"
