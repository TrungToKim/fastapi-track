# Task: fastapi-refresh-tokens

Give the Tickets API **rotating refresh tokens**. Logging in returns a short-lived JWT access token and a long-lived
refresh token. Each refresh swaps the refresh token for a new one; a token that comes back after it was swapped is a
**reuse**, and it revokes the whole family. Only a hash of each token is stored in PostgreSQL.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). The tests create their own
database (`devtrail_test_<random>`), build the tables from the models, and drop the database at the end.

## What you get

Everything except one file is written:

- `app/core/security.py`: Argon2id password hashing (pwdlib) and the HS256 access tokens, as in the lessons.
- `app/models/refresh_token.py`: the `refresh_tokens` table. Read its docstring: it explains every column.
- `app/routers/auth.py`: the routes below. They call your four functions.
- `app/services/refresh_tokens.py`: **your file**. Every function raises `NotImplementedError`.

| Route | Body | Answer |
|---|---|---|
| `POST /auth/signup` | JSON `{email, password}` | 201 `{id, email}` |
| `POST /auth/token` | form `username` (the email), `password` | 200 `{access_token, refresh_token, token_type, expires_in}` |
| `POST /auth/refresh` | JSON `{refresh_token}` | 200, a new pair; 401 `invalid_refresh_token` |
| `POST /auth/logout` | JSON `{refresh_token}` | 204 |
| `GET /users/me` | `Authorization: Bearer <access token>` | 200 `{id, email}` |

## What to write

1. **`new_refresh_token` and `hash_refresh_token`.** A token is at least 32 random bytes from `secrets`, as URL-safe
   text. The stored value is its SHA-256 as 64 lowercase hex characters. A fast hash is right for a random token;
   a password needs a slow one (the lesson explains why).
2. **`issue`**: one login is a new family (`uuid.uuid4()`) with one token that expires in
   `settings.refresh_token_days`. Store the row, return the token. The token itself is never stored, not even part
   of it.
3. **`rotate`**: find the row by hash.
   - Unknown, revoked or expired: raise `InvalidRefreshToken` and change nothing.
   - Already used (`used_at` set): this is a reuse. Set `revoked_at` on every token of its family that isn't revoked
     yet, **commit that**, then raise `InvalidRefreshToken`.
   - Otherwise set `used_at` and store a new token in the same family, with a fresh lifetime. Return
     `(user_id, new_token)`.
4. **`revoke_family`** (logout): set `revoked_at` on every token of the token's family. An unknown token changes
   nothing (the route answers 204 either way).

## The rules the tests check

- Every login gets a new random token and its own family; two logins are two devices.
- `token_hash` is the SHA-256 of the token; the token appears nowhere in the database.
- A refresh gives a new pair; the old token never works again; a chain of rotations stays one family.
- An expired, revoked or unknown token gets a 401 and nothing changes.
- A reused token revokes its whole family, including the newest token. Other families of the same user keep working.
- Logout revokes the family and leaves the user's other devices logged in.
- **Ten refreshes with the same token at the same moment: exactly one 200.** The other nine reused a token
  that was already used, so they revoke the family. Lock the row you are about to change
  (`.with_for_update()`), or make the update conditional (`UPDATE ... WHERE used_at IS NULL`) and check
  whether it changed a row.

Two traps:

- Raising inside `async with session.begin():` rolls the transaction back, and that includes the family's
  revocation. Remember that you saw a reuse, leave the block so the revocation is committed, and raise after it.
- A query before `session.begin()` in the same session already starts a transaction, and `begin()` then fails.
  Open the block first and do the reads inside it.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-refresh-tokens
uv run ruff check tasks/fastapi-refresh-tokens
```

`DB_ECHO=1` before the command prints the SQL your code sends (macOS and Linux).
