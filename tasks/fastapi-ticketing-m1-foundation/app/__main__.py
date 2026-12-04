"""`python -m app`: check the configuration, then serve Ticketly with Uvicorn."""

import sys


def main() -> int:
    """TODO:
    1. Build `Settings()`. If pydantic raises ValidationError, print one line per bad setting to
       stderr, named as its environment variable (DATABASE_URL, JWT_SECRET, ...), with the
       message but never the value, and return a non-zero status. No traceback.
    2. Otherwise configure the JSON logging (app.core.logging.configure_logging) and run
       `uvicorn.run(create_app(settings), host=settings.host, port=settings.port, ...)` with
       Uvicorn's own logging config and access log off (the app logs each request itself).
    """
    raise NotImplementedError


if __name__ == "__main__":
    sys.exit(main())
