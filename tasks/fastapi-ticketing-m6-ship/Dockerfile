# TODO: this image works on a laptop, and that is all. Rewrite it (README, "The image").
FROM python:3.14
WORKDIR /app
COPY . .
RUN pip install uv && uv sync
ENV JWT_SECRET=please-change-me-to-something-long-enough
CMD uvicorn app.main:create_app --factory --reload
