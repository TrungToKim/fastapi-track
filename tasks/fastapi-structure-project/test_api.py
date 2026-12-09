from conftest import assert_error, build_app, make_client_for, make_event
from httpx import AsyncClient

VENUE = {"name": "Blue Hall", "city": "Pune", "capacity": 500}


async def test_health(client: AsyncClient) -> None:
    r = await client.get("/health")
    assert r.status_code == 200 and r.json() == {"status": "ok"}


async def test_create_list_and_get_venue(client: AsyncClient) -> None:
    created = await client.post("/venues", json=VENUE)
    assert created.status_code == 201, created.text
    venue = created.json()
    assert venue == {"id": venue["id"], **VENUE}
    listed = await client.get("/venues")
    assert listed.json() == [venue]
    got = await client.get(f"/venues/{venue['id']}")
    assert got.status_code == 200 and got.json() == venue


async def test_create_list_and_get_event(client: AsyncClient) -> None:
    event_id = await make_event(client)
    got = await client.get(f"/events/{event_id}")
    assert got.status_code == 200, got.text
    body = got.json()
    assert body["title"] == "Rock Night" and body["tickets"] == 100
    assert body["starts_at"].startswith("2027-03-01T19:30")
    assert [e["id"] for e in (await client.get("/events")).json()] == [event_id]


async def test_each_app_has_its_own_data(client: AsyncClient, upload_dir) -> None:
    await client.post("/venues", json=VENUE)
    other = build_app(upload_dir=upload_dir)
    async with make_client_for(other) as c2:
        r = await c2.get("/venues")
    assert r.json() == [], "Keep the data per app (app.state), not in module-level dicts"


# --- the shared error body -----------------------------------------------------------------------


async def test_unknown_venue_is_404_with_error_body(client: AsyncClient) -> None:
    error = assert_error(await client.get("/venues/999"), 404, "not_found")
    assert error["message"] == "Venue 999 not found"
    assert error["details"] == []


async def test_unknown_event_is_404_with_error_body(client: AsyncClient) -> None:
    error = assert_error(await client.get("/events/999"), 404, "not_found")
    assert error["message"] == "Event 999 not found"


async def test_event_for_unknown_venue_is_404(client: AsyncClient) -> None:
    r = await client.post(
        "/events",
        json={"title": "X", "venue_id": 999, "starts_at": "2027-01-01T10:00:00", "tickets": 5},
    )
    error = assert_error(r, 404, "not_found")
    assert error["message"] == "Venue 999 not found"


async def test_too_many_tickets_is_409(client: AsyncClient) -> None:
    venue = (await client.post("/venues", json={**VENUE, "capacity": 8})).json()
    r = await client.post(
        "/events",
        json={"title": "X", "venue_id": venue["id"], "starts_at": "2027-01-01T10:00", "tickets": 9},
    )
    assert_error(r, 409, "capacity_exceeded")
    assert (await client.get("/events")).json() == [], "The event must not be saved"


async def test_validation_errors_use_the_error_body(client: AsyncClient) -> None:
    r = await client.post("/venues", json={"name": "", "city": "Pune", "capacity": 0})
    error = assert_error(r, 422, "validation_error")
    assert error["message"] == "Invalid request"
    assert error["details"], "details lists what is wrong"
    for item in error["details"]:
        assert set(item) == {"loc", "msg"}, f"Each detail is {{'loc', 'msg'}}, got {item}"
    locs = [item["loc"] for item in error["details"]]
    assert any(loc[-1] == "capacity" for loc in locs), locs
    assert any(loc[-1] == "name" for loc in locs), locs


async def test_unknown_path_and_wrong_method(client: AsyncClient) -> None:
    assert_error(await client.get("/nope"), 404, "not_found")
    r = await client.delete("/venues")
    assert_error(r, 405, "method_not_allowed")
    assert "allow" in r.headers, "Keep the Allow header of a 405"


async def test_unexpected_errors_hide_the_details(upload_dir) -> None:
    api = build_app(upload_dir=upload_dir)

    async def boom() -> None:
        raise RuntimeError("db password is hunter2")

    api.add_api_route("/boom", boom)
    async with make_client_for(api, raise_app_exceptions=False) as c:
        r = await c.get("/boom")
    error = assert_error(r, 500, "internal_error")
    assert error["message"] == "Internal server error"
    assert "hunter2" not in r.text, "Never send the exception text to the client"
