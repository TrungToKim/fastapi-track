# Task: fastapi-oauth-scopes

Protect every route of the Tickets API with **OAuth2 scopes**. A login asks for scopes, gets at most what the user's
role allows, and each route says which scopes it needs with `Security(...)`. FastAPI's `SecurityScopes` tells the
dependency what the current route needs, and the dependency answers 401 or 403 the way RFC 6750 says.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). The tests create their own
database (`devtrail_test_<random>`), build the tables from the models, and drop the database at the end.

## What you get

- `app/core/scopes.py`: the five scopes and which role may hold which (`ROLE_SCOPES`).
- `app/core/security.py`: password hashing and the access tokens. The granted scopes go into the token's `scope`
  claim, separated by spaces.
- `app/services/`: sign-up, login, events, bookings and sales, with the ownership checks ("only your own event").
- `app/routers/auth.py`: `POST /auth/signup`, `POST /auth/token` and `GET /users/me`. Done.
- `app/services/auth.py`, `app/deps.py` and `app/routers/events.py`: **your work** (TODO 1-3).

## The routes and the scopes they need

| Route | Needs exactly | Who may |
|---|---|---|
| `GET /events` | `events:read` | both roles |
| `GET /events/{event_id}` | `events:read` | both roles |
| `POST /events` | `events:write` | organiser |
| `DELETE /events/{event_id}` | `events:write` | organiser (own events) |
| `GET /events/{event_id}/sales` | `events:read` **and** `reports:read` | organiser (own events) |
| `POST /events/{event_id}/bookings` | `bookings:write` | buyer |
| `GET /me/bookings` | `bookings:read` | buyer |
| `GET /users/me` | no scope, but a valid token | both roles |

`POST /auth/signup` and `POST /auth/token` are the only routes without a token. Sign-up lets the caller choose the
`role` to keep the task small; in a real app an organiser account is granted by an admin or a verification step.

## What to write

1. **`grant_scopes(role, requested)`** in `app/services/auth.py`, used by the login.
   - Nothing requested: every scope of the role.
   - Otherwise only the requested scopes that the role allows. Another role's scopes and unknown names are dropped.
   - Nothing left: `AppError("invalid_scope", ...)` (400).
2. **`get_current_user`** in `app/deps.py`. It runs for every protected route and gets that route's scopes in
   `security_scopes.scopes`.
   - No token, a token `decode_access_token` refuses, or a user that no longer exists: `AuthError` (401) with a
     `WWW-Authenticate: Bearer ...` header. A bad token is always 401, never 403.
   - The token's scopes count only as far as the user's **current** role allows: a token that says
     `events:write` for a user who is a buyer today gets nothing from it. Then every needed scope must be there.
     If one is missing: `ForbiddenError("insufficient_scope", ...)` (403) with the header
     `WWW-Authenticate: Bearer error="insufficient_scope", scope="<every scope this route needs>"`.
     `security_scopes.scope_str` is that list, joined with spaces.
   - Return a `Principal(user, scopes)`.
3. **Every route in `app/routers/events.py`** needs the scopes in the table. The routes that use the user already
   have `Security(get_current_user)`, but with no scopes yet. Two routes have no check at all. A route that doesn't
   need the user can still be protected: `dependencies=[Security(get_current_user, scopes=[...])]`.
   Each `Security(get_current_user, scopes=[...])` is a separate check with its own list. A `Security` in a
   router's `dependencies` and one on the route are two calls, each seeing only its own scopes. Scopes add up
   only along a chain: a dependency declared with `Security(..., scopes=["a"])` that itself depends on
   `Security(get_current_user, scopes=["b"])` makes `get_current_user` see `["a", "b"]`. The 403 challenge must
   list every scope the route needs, so put a route's scopes in one check (the sales route needs both of its
   scopes in one list).

## The rules the tests check

- Login grants at most the role's scopes; asking for fewer gets fewer.
- Every route without a token: 401. With a bad token: 401.
- Every route, for each scope it needs: a token without that scope gets 403 `insufficient_scope`, and the
  challenge lists all the scopes the route needs. A token with exactly those scopes works.
- A token can't go beyond the role: a buyer's token that claims every scope can't create events, and a demoted
  organiser's old token loses the organiser routes at once.
- Forged, unsigned (`alg: none`), expired, wrong-audience and wrong-issuer tokens, and tokens without `exp` or `aud`:
  401. A deleted user's token: 401.
- Scopes don't replace ownership: another organiser with every scope still gets 403 `not_owner`.
- The test's route table covers every route of the app (from the OpenAPI schema), so no route is missed.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-oauth-scopes
uv run ruff check tasks/fastapi-oauth-scopes
```

Try it in `/docs` (with JWT_SECRET in `.env`:
`uv run uvicorn --factory app.main:create_app --app-dir tasks/fastapi-oauth-scopes`). The Authorize dialog lists
the scopes, and you can tick a few of them.
