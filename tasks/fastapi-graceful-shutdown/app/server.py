"""The production entry point: `python -m app.server`.

TODO 3: Uvicorn waits for in-flight requests forever by default, so one stuck request keeps the
process alive until the platform's SIGKILL. Pass
`timeout_graceful_shutdown=settings.shutdown_timeout` to `uvicorn.run`. (On the command line it is
`uvicorn app.main:app --timeout-graceful-shutdown 5`.)
Keep one process (no `workers=`): the container is the unit you scale.
"""

import uvicorn

from app.config import get_settings
from app.main import create_app


def main() -> None:
    settings = get_settings()
    uvicorn.run(create_app(settings), host=settings.host, port=settings.port)


if __name__ == "__main__":
    main()
