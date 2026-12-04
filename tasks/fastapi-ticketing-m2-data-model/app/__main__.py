"""`python -m app`: check the configuration, then serve Ticketly with Uvicorn.

A bad configuration stops here, before anything listens: one line per bad setting, named as its
environment variable, and exit status 2. The values themselves are never printed (one may be a
secret), and neither is a traceback.
"""

import sys

import uvicorn
from pydantic import ValidationError

from app.core.config import Settings
from app.core.logging import configure_logging
from app.main import create_app


def main() -> int:
    try:
        settings = Settings()  # type: ignore[call-arg]  # the required values come from the environment
    except ValidationError as e:
        print("Ticketly can't start: the configuration is invalid.", file=sys.stderr)
        for error in e.errors(include_input=False, include_url=False):
            name = "_".join(str(part) for part in error["loc"]).upper()
            print(f"  {name}: {error['msg']}", file=sys.stderr)
        return 2
    configure_logging(settings.log_level)
    # Uvicorn stops on SIGTERM: it stops accepting, lets running requests finish, runs the
    # lifespan's shutdown and returns.
    uvicorn.run(
        create_app(settings),
        host=settings.host,
        port=settings.port,
        log_config=None,  # keep the JSON logging configured above
        access_log=False,  # the app logs every request itself
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
