import os

from fastapi import FastAPI, Header, HTTPException

# Config is read from os.environ all over the file, with defaults typed in by hand.
# TODO: move every setting into app/core/config.py and read it through the settings dependency.
app = FastAPI(title="Tickets API")

DATABASE_URL = os.environ.get("DATABASE_URL", "postgresql://admin:admin@localhost/tickets")
ADMIN_TOKEN = os.environ.get("ADMIN_TOKEN", "changeme")


@app.get("/info")
def info() -> dict[str, object]:
    return {
        "app_name": os.environ.get("APP_NAME", "Tickets API"),
        "environment": os.environ.get("ENVIRONMENT", "dev"),
        "debug": os.environ.get("DEBUG") == "True",
        "max_upload_bytes": int(os.environ.get("MAX_UPLOAD_BYTES", "2000000")),
        "database_url": DATABASE_URL,
    }


@app.get("/admin/ping")
def admin_ping(x_admin_token: str = Header()) -> dict[str, bool]:
    if x_admin_token != ADMIN_TOKEN:
        raise HTTPException(status_code=401, detail="Invalid admin token")
    return {"ok": True}
