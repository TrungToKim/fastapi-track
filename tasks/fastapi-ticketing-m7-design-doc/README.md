# Task: fastapi-ticketing-m7-design-doc

Ticketly, milestone 7: the design document. Write `docs/DESIGN.md` for an engineer who joins the team next month: what
the data model is, how Ticketly never oversells, how retries stay safe, how it keeps attackers out, how it fails, and
what would change at ten times the traffic. A rubric checks it against your real app.

Needs Docker: yes (postgres)

Start PostgreSQL first: `docker compose up -d --wait` in the repo folder (port 5434). The rubric builds your schema with
your migrations and runs one hold through your app.

**Windows:** the app installs a SIGTERM handler with `loop.add_signal_handler`, which asyncio on native Windows doesn't
have, so its lifespan can't start there. Run this task under WSL, macOS or Linux, or in Docker.

## What you get

Milestone 6's reference solution (without its grader), and `docs/DESIGN.md` with the six headings. **Your file:**
`docs/DESIGN.md`.

## The rubric

- Six sections, as `##` headings: **Data model**, **Consistency and concurrency**, **Idempotency**, **Auth and
  security**, **Failure modes**, **What changes at scale**. Each has at least 100 words and no placeholder text (TODO,
  TBD, `<fill in>`, an empty bullet, a line ending in `...`).
- **Every table** your migrations create (except `alembic_version`) is named in the document, as its table name.
- The **concurrency section names the mechanism your app really uses** to hold seats. The rubric runs a hold and looks
  at the app's SQL: with `SELECT ... FOR UPDATE` (or `FOR NO KEY UPDATE`), the section must talk about the row lock
  (`FOR UPDATE`, "row lock", "locks the seat rows"); without one (`FOR SHARE` alone doesn't count), about the
  conditional write or the unique constraint that decides.
- It also names the **isolation level** your app's connections really run at (PostgreSQL's default is READ
  COMMITTED), and the section should say why that level is enough with the locks you take.

Write it in your own words. The lesson's self-check has a reference document to compare with afterwards.

## Check your work

```
docker compose up -d --wait
uv run task fastapi-ticketing-m7-design-doc
```
