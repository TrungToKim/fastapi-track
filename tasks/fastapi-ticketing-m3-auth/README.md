# Task: fastapi-ticketing-m3-auth

Ticketly, milestone 3: who is calling. Sign-up with Argon2id, login with short-lived access tokens and rotating
refresh tokens in an HttpOnly cookie, a login rate limit with the right key, logins that take the same time for
every email, roles and ownership on every organiser route, and "Sign in with GitHub" with state and PKCE, the user
taken from GitHub's API, and linking only while signed in.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). GitHub is the fake in
`fake_github.py`, served in-process: no network. It checks what GitHub checks (the client secret, the code, the
redirect URI, the PKCE verifier) and answers `GET /user` and `GET /user/emails` for its access tokens. GitHub's OAuth
apps are OAuth 2.0, not OpenID Connect: there is no ID token and no nonce here (module 7 teaches those with an OpenID
Connect provider).

## What you get

Milestone 2's reference solution, plus:

- `app/core/config.py`: `REFRESH_TOKEN_DAYS` (14), `LOGIN_RATE_LIMIT` (5) per `LOGIN_RATE_WINDOW_SECONDS` (60),
  and the `OAUTH_*` provider settings (unset: the GitHub routes answer 503).
- `app/core/cookies.py`: the `refresh_token` cookie (HttpOnly, Secure, SameSite=Lax, Path=/auth) and the
  `__Host-oauth_flow` cookie (SameSite=Lax, Secure, Path=/, no Domain, 10 minutes). Read the docstring: Lax lets
  GitHub's redirect back carry both cookies, the `__Host-` prefix stops a sibling subdomain from planting its own flow
  in a victim's browser, and the callback uses the flow cookie to know which browser started the flow and the refresh
  cookie to know that the user who started a link is still signed in.
- `app/schemas/auth.py`, `app/routers/auth.py` and `app/routers/oauth.py`: the routes, written. They call your code.
- `app/main.py`: `create_app(settings, http_client=None)`; the tests pass an HTTP client wired to the fake provider.
- **Your files:** the auth tables in `app/models.py` and a migration (`0002`), the password and token helpers in
  `app/core/security.py`, `app/core/ratelimit.py`, and `app/services/users.py`, `tokens.py` and `oauth.py`.

Your module 7 work is most of this: `fastapi-refresh-tokens` and `fastapi-auth-project`. Copy from it freely.

## Routes

| Route | Answer |
|---|---|
| `POST /auth/signup` `{email, password, role}` | 201 `{id, email, role, emailVerified}`; 409 for a taken email; 400 for a password under 15 or over 256 characters |
| `POST /auth/login` `{email, password}` | 200 `{accessToken, tokenType: "Bearer", expiresIn: 900}` and the refresh cookie; 401; 429 with `Retry-After` |
| `POST /auth/refresh` (the cookie) | 200 like login, and a new refresh cookie; 401 |
| `POST /auth/logout` (the cookie) | 204, the family revoked, the cookie cleared |
| `GET /me` | 200 `{id, email, role, emailVerified, providers}` |
| `GET /auth/oauth/github/start?returnTo=/path` | 302 to the provider, to sign in |
| `GET /auth/oauth/github/start?link=true` | 302 to the provider, to link GitHub to the signed-in user; 401 when not signed in |
| `GET /auth/oauth/github/callback` | 303 to `returnTo` (with the refresh cookie) or `/settings?linked=github`; failures go to `/login?error=<reason>` (or `/settings?error=<reason>` for a link) |

## The auth tables

- `oauth_accounts`: `user_id` (references `users`, ON DELETE CASCADE), `provider` (`github`), `provider_user_id` (the
  provider's id for the person). UNIQUE (`provider`, `provider_user_id`) and UNIQUE (`user_id`, `provider`).
- `refresh_tokens`: the token's SHA-256 (unique), never the token; the family id; `expires_at`, `used_at`,
  `revoked_at`.
- One row per GitHub attempt between start and callback: the flow id's SHA-256, the state, the PKCE verifier,
  `return_to`, the user id of a link flow, and the expiry. Name and columns are yours.

## Build

1. **Passwords and sign-up** (`security.py`, `users.py`). Argon2id with `PasswordHash.recommended()`; run it with
   `run_in_threadpool` so other requests keep going. Emails are trimmed and lowercased. A taken email is 409, also for
   five sign-ups at the same moment: let the unique index decide. Choosing `role` at sign-up is a simplification
   for the course: a real organiser account is granted after a check.
2. **Login that gives nothing away.** One 401 for an unknown email, a wrong password and an account without a password,
   with exactly one Argon2 check each time: a dummy hash made by the same hasher (the test checks its cost). Every
   failed login then takes as long as a real one.
3. **Rate limit** (`ratelimit.py`). Count each login attempt under (normalised email, client address) before the
   password check; the sixth in the window is a 429 problem with `Retry-After`, even with the right password. Not
   per email alone (anyone could lock a victim out), not per address alone (one office network shares it), and the
   address is the connection's (`request.client.host`), never a header the client sets (`X-Forwarded-For`,
   `X-Real-IP`, `X-Client-IP`, `True-Client-IP`, `Forwarded`, ...: the test rotates all of them). Behind a
   proxy you trust, Uvicorn's `--proxy-headers` with `--forwarded-allow-ips` puts the real address there for you.
4. **Refresh tokens** (`tokens.py`). As in `fastapi-refresh-tokens`: `new_token()` (32 random bytes, never a JWT),
   only the SHA-256 stored, a login starts a family, every refresh rotates, a used token presented again revokes the
   family, logout revokes it, and eight refreshes with one token at the same moment have one winner (lock the row).
   Access tokens stay as milestone 2 made them; the role is read from the database on every request, so a demoted
   organiser loses the organiser routes at once.
5. **Roles and IDOR.** Every organiser route is 401 without a token and 403 for a buyer; another organiser's rows are
   404; a refused request changes nothing. The routes already use `Organiser`: the tests now check them with real
   logins.
6. **Sign in with GitHub** (`oauth.py`). `start` stores the flow and redirects to the authorization endpoint with
   `client_id`, the registered `redirect_uri`, `scope=user:email`, `state` and an S256 `code_challenge`. The callback
   (the router is written; `finish` is yours): take this browser's flow and delete it in the same statement; map a
   GitHub `error` (`cancelled` for `access_denied`); compare `state` in constant time before the code is used;
   exchange the code with the verifier and HTTP Basic client auth, asking for JSON. GitHub answers most token errors
   with a **200** and an `error` member: only a string `access_token` is success. Then ask GitHub's API who it is,
   with `Authorization: Bearer <token>`: `GET /user` for the numeric `id`, `GET /user/emails` for the addresses (only
   one with `primary` and `verified` both `true` counts; the profile's `email` proves nothing). A failed flow is a
   redirect with a short reason, never a 500.
   - **Sign-in:** find the person by (`github`, GitHub's id as text), never by email: a login name or an email can
     change, the id can't. A new person needs a verified primary email (`email-not-verified`); an existing account
     with that email is **never linked** here: the callback answers **409 `email-taken`** (a problem, not a
     redirect), and its owner signs in with the password, then links GitHub. Otherwise create a buyer with no
     password and a verified email, and the link, in one transaction.
   - **Linking only while signed in:** `start?link=true` needs a signed-in user. A browser navigation can't carry the
     access token, but it sends the refresh cookie (Path=/auth). Only a live refresh token counts: a used, revoked,
     expired or logged-out one is 401 `sign-in-to-link` (a thief with an old cookie must not link their GitHub to the
     victim). The router checks it again at the callback, before GitHub is asked anything: the token must still be
     live and belong to the user who started the link, else 401 `sign-in-to-link` and nothing is linked. The link
     ignores GitHub's email. A GitHub account that belongs to another user, or a second one for this user, is
     `already-linked`. Because the refresh cookie is Lax, another site can send a signed-in victim's browser to
     `start?link=true` and a link flow does start. That is harmless: the only GitHub account it can link is the
     one signed in to the victim's own browser, approved on GitHub's own page.
   - `returnTo` is a plain path on this site, else `/`. GitHub's access token, the code and the verifier are never
     stored, logged or sent to the browser.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-ticketing-m3-auth
uv run ruff check tasks/fastapi-ticketing-m3-auth
uv run mypy tasks/fastapi-ticketing-m3-auth/app
```

`uv run pytest tasks/fastapi-ticketing-m3-auth -k oauth` runs one group. The milestone 1 and 2 tests are here too.
You may carry on in your own code instead of this starter: copy your `app/` and `migrations/` here, keeping this
folder's tests, `conftest.py`, `fake_github.py` and the files listed under "What you get".
