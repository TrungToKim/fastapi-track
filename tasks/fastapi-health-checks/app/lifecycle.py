"""The app's run state. You don't need to change this file.

`draining` becomes True when the process receives SIGTERM (the next task,
fastapi-graceful-shutdown, writes that handler). From then on readiness must answer 503.
"""

from dataclasses import dataclass


@dataclass
class Lifecycle:
    draining: bool = False
