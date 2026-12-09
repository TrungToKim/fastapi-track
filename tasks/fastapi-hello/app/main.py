from fastapi import FastAPI

app = FastAPI(title="Orders API")


@app.get("/")
async def root() -> dict[str, str]:
    return {"message": "Welcome to the Orders API"}


# TODO: add GET /health. It answers {"status": "ok"} and is written with `async def`.
@app.get("/health")
async def mes():
    return {"status": "ok"}
