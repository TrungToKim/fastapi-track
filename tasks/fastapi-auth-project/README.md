# Task: fastapi-auth-project

The module 7 project. The Tickets API from `fastapi-tickets-db` gets real authentication: sign-up and password
login, short-lived access tokens with rotating refresh tokens, **organiser** and **buyer** scopes on every route,
and **"Log in with ..."** through an OpenID Connect provider (authorization code flow with PKCE, `state` and
`nonce`, and a fully verified ID token). The tests attack it the way a real attacker would: forged tokens, a
replayed refresh token, two refreshes at once, a login callback planted in someone else's browser, tampered ID
tokens, unverified emails and open redirects.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). The tests create their own
database (`devtrail_test_<random>`), build the tables from the models, and drop the database at the end. The OIDC
provider is a fake one in `fake_oidc.py`, served in-process with a real RSA key and JWKS: no network.

## What you get

- The Tickets API (venues, events, seats, bookings) on async SQLAlchemy, from `fastapi-tickets-db`. Events now have
  an `organiser_id` and booked seats a `booked_by_id`.
- `app/models/`: `users` (`password_hash` is NULL for accounts that only use the provider; `email_verified`),
  `refresh_tokens`, `oauth_identities` (one row per provider account, keyed by the provider's `sub`) and
  `oidc_flows` (one row per "Log in with ..." attempt). Don't change them.
- `app/core/scopes.py`: organisers may hold `venues:write`, `events:write` and `reports:read`; buyers `bookings:read` and
  `bookings:write`.
- `app/core/cookies.py`: the `refresh_token` and `oidc_flow` cookies, with their attributes. Read the docstring.
- `app/routers/auth.py` and `app/routers/oidc.py`: the auth routes, written. They call your services.
- **Your files:** `app/core/security.py`, `app/services/users.py`, `app/services/tokens.py`, `app/deps.py`,
  `app/services/oidc.py`, and the scopes in `app/routers/venues.py`, `events.py` and `bookings.py`.

Your drills are most of the work: `fastapi-refresh-tokens` and `fastapi-oauth-scopes`. You may copy your own code
from them.

## Routes

| Route | Needs | Answer |
|---|---|---|
| `POST /auth/signup` `{email, password, role}` | | 201 `{id, email, role}`; 409 `email_taken` |
| `POST /auth/token` (form: `username`, `password`, `scope`) | | 200 `{access_token, token_type, expires_in, scope}` and the refresh cookie |
| `POST /auth/refresh` (the refresh cookie) | | 200 like `/auth/token`, and a new refresh cookie |
| `POST /auth/logout` (the refresh cookie) | | 204, the family revoked, the cookie cleared |
| `GET /auth/oidc/start?return_to=/path` | | 302 to the provider |
| `GET /auth/oidc/callback` | | 303 to `return_to` with the refresh cookie, or to `/login?error=<reason>` |
| `GET /users/me` | a valid token | 200 `{id, email, role, scopes}` |
| `GET /venues`, `GET /events`, `GET /events/{event_id}` | | public |
| `POST /venues` | `venues:write` | 201 |
| `POST /events` | `events:write` | 201; the event's organiser is the caller |
| `GET /events/{event_id}/sales` | `events:write` **and** `reports:read` | 200 `{event_id, seats_sold, revenue_cents}`; 403 `not_owner` for another organiser's event |
| `POST /events/{event_id}/bookings` `{labels}` | `bookings:write` | 201; the seats are booked for the caller |
| `GET /me/bookings` | `bookings:read` | 200 `[{event_id, label}]` |

## Milestones

1. **Passwords and access tokens** (`app/core/security.py`). Hash with pwdlib's Argon2id
   (`PasswordHash.recommended()`). `verify_password(password, None)` still checks one dummy hash and returns False.
   Access tokens are HS256 JWTs with `sub` (the user id as a string), `scope` (space-separated), `iss`, `aud`,
   `iat` and `exp` (15 minutes, from the settings). Decoding pins the algorithm (`algorithms=["HS256"]`), checks
   the issuer and audience, and requires `exp`, `iat`, `sub`, `iss` and `aud`. Refresh tokens and the OIDC values
   are `new_token()` (32+ random bytes, URL-safe); `hash_token` is SHA-256 as 64 hex characters.
2. **Sign-up and login** (`app/services/users.py`). Sign-up stores the hash with `email_verified` False and turns
   the UNIQUE constraint into 409 `email_taken`, also when an account that only uses the provider has that email.
   Login gives one 401 `invalid_credentials` for an unknown email, a wrong password and an account without a
   password, with exactly one Argon2 check in every case. The dummy hash must be made with the same hasher (and so
   the same cost) as real passwords: a cheap dummy answers in microseconds and tells an attacker which emails have
   accounts. The test compares the cost settings of the hash it sees checked.
   Choosing `role` at sign-up is a simplification for the course: in a real app an organiser account is granted by an
   admin or a verification step, never picked by the caller.
3. **Rotating refresh tokens** (`app/services/tokens.py`). As in `fastapi-refresh-tokens`: a login starts a
   family, only the SHA-256 is stored, every refresh rotates, a reused token revokes its family, logout revokes the
   family, and two refreshes at the same moment can't both win. New here:
   - `grant_scopes`, as in `fastapi-oauth-scopes`.
   - The family remembers the login's scopes (`refresh_tokens.scope`). A refresh gives the same scopes, minus any the
     user's role no longer allows.
   - The refresh token travels in the `refresh_token` cookie (HttpOnly, Secure, SameSite=Strict, Path=/auth), so
     page scripts can't read it. `rotate` and `revoke` get `None` when there is no cookie.
   - The refresh token is only ever `new_token()`, never a JWT signed with the access-token key: the tests send it as a
     Bearer token to the API, before and after logout, and it must get 401.
4. **Scopes on every route** (`app/deps.py` and the routers), as in `fastapi-oauth-scopes`: 401 for a missing or bad
   token or a deleted user; 403 `insufficient_scope` with
   `WWW-Authenticate: Bearer error="insufficient_scope", scope="<the route's scopes>"`; the user's current role
   caps the token's scopes. The sales route needs **both** of its scopes: a check that accepts either one fails.
   **Transactions:** `get_current_user` gets the same session as the route (FastAPI gives one request one
   `get_session`). Its query starts a transaction, and the ticket services begin with `async with session.begin()`,
   which fails if a transaction is already open. So end your read before you return: `await session.commit()`.
5. **"Log in with ..."** (`app/services/oidc.py`).
   - `start_login`: make the flow id, `state`, `nonce` and PKCE verifier with `new_token()`. Store an `OIDCFlow`:
     the id's hash, the three values, the checked `return_to`, and an expiry of `oidc_flow_minutes`. Return the
     flow id (the router puts it in the `oidc_flow` cookie) and the authorization URL: `response_type=code`,
     `client_id`, `redirect_uri` (exactly `settings.oidc_redirect_uri`), `scope=openid email`, `state`, `nonce`,
     and `code_challenge` (BASE64URL(SHA-256(verifier)) without `=`) with `code_challenge_method=S256`.
   - `finish_login`, in this order:
     1. Take the flow of this browser's cookie, and **delete it in the same step** (a flow works once). No cookie,
        no row, or an expired one: `failed`.
     2. `error=access_denied` from the provider: `cancelled`; any other `error`: `failed`. Never put the provider's
        `error_description` anywhere.
     3. `state` must equal the flow's state, with a constant-time compare (`secrets.compare_digest` on bytes),
        **before** the code is used. This is what stops a callback URL made for the attacker's account from
        logging the victim in.
     4. Exchange the code at `oidc_token_endpoint`: `grant_type=authorization_code`, `code`, `redirect_uri`,
        `code_verifier`, the client id and secret with HTTP Basic (`auth=(id, secret)`). A network error, a status
        other than 200, a body that isn't JSON or has no string `id_token`: `failed`, never a 500.
     5. Verify the ID token: fetch `oidc_jwks_uri`, pick the key whose `kid` matches the token's header
        (`jwt.PyJWKSet.from_dict`), and `jwt.decode` with `algorithms=["RS256"]`, `audience=` the client id,
        `issuer=` the issuer, and `require` for `iss`, `sub`, `aud`, `exp`, `iat` and `nonce`. Then the `nonce`
        must equal the flow's (constant-time). With several audiences, `azp` must be this client; an `azp` that
        is present must be this client. Providers rotate keys: a kid you don't know means fetch the JWKS again,
        never "skip the check".
     6. Find the person by (`oidc_provider`, `sub`), never by email. If there is no identity yet:
        - the provider's `email_verified` must be the JSON value `true` (else `email_not_verified`);
        - a user with that email (lowercased) whose `email_verified` is true: link the identity to them;
        - a user with that email who never verified it: `account_exists`, and link nothing (it may be an attacker
          who registered the victim's address first);
        - no user: create one (role `buyer`, no password, `email_verified` true) and the identity, in one
          transaction.
     7. Return the user and the flow's `return_to`.
   - `safe_return_to`: a plain path on this site, else `/`. It starts with one `/`, not `//`; it has no `\`, no
     whitespace or control characters, no scheme and no host. `/events/3?tab=seats` stays as it is.
   - The provider's access token, the ID token, the code and the verifier are used and dropped: never stored after
     the flow, never logged, never sent to the browser.

This project has no email verification flow (a real app sends a link and sets `email_verified` when it is clicked);
the tests set the column with SQL. Rate limits on login and sign-up are left out on purpose.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-auth-project
uv run ruff check tasks/fastapi-auth-project
```

The tests are grouped by milestone (`test_m1_m2_...`, `test_m3_...`, ...): `uv run task fastapi-auth-project` runs
them all; pytest's `-k` picks a few, e.g. `uv run pytest tasks/fastapi-auth-project -k m3`.

## Try it with a real provider (optional, not graded)

Any OpenID Connect provider works (Google, Microsoft Entra ID, Auth0, Okta, Keycloak). GitHub's login is OAuth 2.0
without OpenID Connect (no ID token), so it doesn't fit this flow; the Express course shows that variant.

1. Register a web application at the provider with the redirect URI `http://localhost:8000/auth/oidc/callback`.
2. Open the provider's discovery document (`<issuer>/.well-known/openid-configuration`) and copy the
   `issuer`, `authorization_endpoint`, `token_endpoint` and `jwks_uri` into `.env` as `OIDC_ISSUER`,
   `OIDC_AUTHORIZATION_ENDPOINT`, `OIDC_TOKEN_ENDPOINT` and `OIDC_JWKS_URI`, with `OIDC_CLIENT_ID`,
   `OIDC_CLIENT_SECRET`, `OIDC_REDIRECT_URI` and `JWT_SECRET`. Never commit `.env`.
3. `uv run uvicorn --factory app.main:create_app --app-dir tasks/fastapi-auth-project` and open
   `http://localhost:8000/auth/oidc/start`.

The cookies are `Secure`; most browsers accept them on `http://localhost`. A deployed app runs behind HTTPS.
