"""Test helper for test_layout.py (you don't need to change or run this file).

It replaces os.environ with a recording copy BEFORE anything from `app` is imported, then imports
every app module, builds the app and calls its routes. It prints, as JSON, the app modules other
than app.core.config that read the environment, at import time or while the app ran.
"""

import asyncio
import importlib
import json
import os
import pkgutil
import sys
from collections.abc import Iterator, MutableMapping

# os.getenv and Mapping.get call the mapping on behalf of the real caller: skip their frames.
SKIP_FRAMES = ("os", "collections.abc", "_collections_abc")
PNG = b"\x89PNG\r\n\x1a\n" + bytes(range(256)) * 4


class WatchedEnviron(MutableMapping[str, str]):
    """Stands in for os.environ and remembers which app module read it."""

    def __init__(self, real: MutableMapping[str, str]) -> None:
        self.real = real
        self.readers: set[str] = set()

    def _note(self) -> None:
        frame = sys._getframe(2)
        while frame is not None and frame.f_globals.get("__name__") in SKIP_FRAMES:
            frame = frame.f_back
        module = frame.f_globals.get("__name__", "") if frame is not None else ""
        if module == "app" or module.startswith("app."):
            self.readers.add(module)

    def __getitem__(self, key: str) -> str:
        self._note()
        return self.real[key]

    def __contains__(self, key: object) -> bool:
        self._note()
        return key in self.real

    def __iter__(self) -> Iterator[str]:
        self._note()
        return iter(self.real)

    def __len__(self) -> int:
        return len(self.real)

    def __setitem__(self, key: str, value: str) -> None:
        self.real[key] = value

    def __delitem__(self, key: str) -> None:
        del self.real[key]

    def copy(self) -> dict[str, str]:
        self._note()
        return dict(self.real)

    def __repr__(self) -> str:
        return f"WatchedEnviron({len(self.real)} variables)"


async def call_routes() -> None:
    import httpx

    from app.main import create_app

    api = create_app()
    async with httpx.AsyncClient(transport=httpx.ASGITransport(app=api), base_url="http://t") as c:
        for path in ("/health", "/info", "/venues", "/events"):
            await c.get(path)
        venue = await c.post("/venues", json={"name": "Hall", "city": "Pune", "capacity": 10})
        event = await c.post(
            "/events",
            json={
                "title": "Show",
                "venue_id": venue.json()["id"],
                "starts_at": "2027-01-01T10:00:00",
                "tickets": 5,
            },
        )
        event_id = event.json()["id"]
        await c.get(f"/events/{event_id}")
        await c.post(f"/events/{event_id}/images", files={"file": ("p.png", PNG, "image/png")})


def main() -> None:
    watched = WatchedEnviron(os.environ)
    os.environ = watched  # type: ignore[assignment]  # noqa: B003 (we replace it on purpose)
    import app

    for info in pkgutil.walk_packages(app.__path__, "app."):
        importlib.import_module(info.name)
    asyncio.run(call_routes())
    print(json.dumps(sorted(m for m in watched.readers if m != "app.core.config")))


if __name__ == "__main__":
    main()
