# TODO 5: this image works on a laptop, and that is all. Rewrite it (README, "The image").
FROM python:3.14
WORKDIR /app
COPY . .
RUN pip install fastapi uvicorn "sqlalchemy[asyncio]" asyncpg alembic pydantic-settings
ENV DATABASE_URL=postgresql+asyncpg://tickets:tickets-secret@db:5432/tickets
CMD uvicorn app.main:app --host 0.0.0.0 --port 8000
